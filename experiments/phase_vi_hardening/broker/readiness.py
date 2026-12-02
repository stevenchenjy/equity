"""Read-only checks for evidenced instrument readiness. No transport or order route."""

import math
import re
from copy import deepcopy
from dataclasses import dataclass, replace
from datetime import date
from typing import Protocol

from experiments.phase_vi.execution.calendar_clock import regular, stamp
from experiments.phase_vi.execution.simulator import (
    fingerprint,
    finite,
    instrument,
    validate_quote,
)

ROUTES = {
    "margin",
    "leveraged_etf",
    "inverse_etf",
    "short",
    "defined_risk_option",
    "hedge",
}
FAST = 5  # seconds: local research acceptance policies, independent of broker SLAs
ACCOUNT = 60
TERMS = 86400
SHA = re.compile(r"[a-f0-9]{64}")


@dataclass(frozen=True)
class Request:
    decision_id: str
    context: str  # opaque alias for one account, broker entity, market, currency and environment
    route: str
    symbol: str
    underlying: str
    quantity: float  # positive shares or number of equal-ratio option packages
    at: str
    legs: tuple = ()  # [(contract, +1/-1)] positive = buy


@dataclass(frozen=True)
class Observation:
    context: str
    subject: str
    field: str
    value: object
    asof: str
    available_at: str
    valid_until: str
    receipt: str  # original source artifact digest, not an account identifier
    origin: str
    status: str = "ok"


class ReadOnlyEvidence(Protocol):
    def read(self, context: str, subject: str, field: str) -> Observation | None: ...

    def authenticated_receipt(self, observation: Observation) -> bool:
        """Independently bind field/value/clocks/context to an authorized original receipt."""
        ...


class MockEvidence:
    """No network, private record, signing authority or execution method."""

    def __init__(self, observations):
        self._rows = {}
        for observation in observations:
            row = replace(deepcopy(observation), origin="fixture")
            key = (row.context, row.subject, row.field)
            if key in self._rows:
                raise ValueError("duplicate mock observation")
            self._rows[key] = row

    def read(self, context, subject, field):
        return deepcopy(self._rows.get((context, subject, field)))

    def authenticated_receipt(self, observation):
        return False


class Check:
    def __init__(self, reader, req):
        self.reader = reader
        self.req = req
        self.at = stamp(req.at)
        self.errors = []
        self.observations = []
        self.fast_times = []
        self.authenticated = True

    def require(self, condition, message):
        if not condition:
            self.errors.append(message)

    def get(self, subject, field, maximum_age, valid):
        key = f"{subject}/{field}"
        try:
            row = self.reader.read(self.req.context, subject, field)
        except (OSError, ValueError, TypeError, KeyError):
            self.errors.append(key + ": source unavailable")
            return None
        if not isinstance(row, Observation):
            self.errors.append(key + ": missing")
            return None
        try:
            source, received, expiry = map(
                stamp, (row.asof, row.available_at, row.valid_until)
            )
            if (row.context, row.subject, row.field) != (
                self.req.context,
                subject,
                field,
            ):
                raise ValueError("identity mismatch")
            if row.status != "ok":
                raise ValueError("source denied, incomplete or unavailable")
            if not SHA.fullmatch(row.receipt) or row.origin not in {
                "fixture",
                "authorized",
            }:
                raise ValueError("missing provenance")
            if (
                not source <= received <= self.at < expiry
                or (self.at - source).total_seconds() > maximum_age
            ):
                raise ValueError("stale, expired or outside information cutoff")
            if not valid(row.value):
                raise ValueError("invalid or restricted")
            if (
                row.origin == "authorized"
                and self.reader.authenticated_receipt(row) is not True
            ):
                raise ValueError("unverified broker receipt")
            self.authenticated &= row.origin == "authorized"
        except (
            ValueError,
            TypeError,
            AttributeError,
            OverflowError,
            KeyError,
            OSError,
        ) as exc:
            self.errors.append(f"{key}: {exc}")
            return None
        self.observations.append(row)
        if maximum_age == FAST:
            self.fast_times.append(source)
        return row.value

    def book(self, symbol, quantity, buy, option=False):
        self.get(symbol, "real_time_data_entitled", ACCOUNT, yes)
        self.get(
            symbol,
            "quote_basis",
            FAST,
            lambda x: (
                x == ("real_time_opra_nbbo" if option else "real_time_firm_us_book")
            ),
        )
        bid = self.get(symbol, "bid", FAST, positive)
        ask = self.get(symbol, "ask", FAST, positive)
        bid_size = self.get(symbol, "bid_size", FAST, positive)
        ask_size = self.get(symbol, "ask_size", FAST, positive)
        if None not in (bid, ask, bid_size, ask_size):
            self.require(bid <= ask, symbol + ": crossed quote")
            self.require(
                (ask_size if buy else bid_size) >= quantity,
                symbol + ": insufficient displayed side size",
            )
            return ask if buy else bid
        return None


def positive(x):
    return finite(x) and x > 0


def nonnegative(x):
    return finite(x) and x >= 0


def yes(x):
    return x is True


def option_cost_and_delta(c, fees):
    r = c.req
    units = r.quantity
    expense = hedge_delta = None
    c.get(r.underlying, "real_time_data_entitled", ACCOUNT, yes)
    spot = c.get(r.underlying, "underlying_mark", FAST, positive)
    legs = []
    for symbol, sign in r.legs:
        c.get(symbol, "permitted_buy" if sign == 1 else "permitted_sell", ACCOUNT, yes)
        px = c.book(symbol, units, sign == 1, option=True)
        c.get(symbol, "trade_status", FAST, lambda s: s == "regular_open")
        terms = {}
        for field, test in (
            ("kind", lambda x: x in ("call", "put")),
            ("underlying", lambda x: x == r.underlying),
            ("strike", positive),
            ("expiry", lambda x: date.fromisoformat(x) > c.at.date()),
            ("multiplier", lambda x: type(x) is int and x > 0),
            ("settlement", lambda x: x in ("physical", "cash")),
            ("exercise_style", lambda x: x in ("american", "european")),
            ("deliverable", lambda x: isinstance(x, str) and bool(x.strip())),
        ):
            terms[field] = c.get(symbol, field, TERMS, test)
        greeks = {
            k: c.get(symbol, k, FAST, finite)
            for k in ("delta", "gamma", "theta", "vega")
        }
        c.get(symbol, "iv_decimal", FAST, positive)
        c.get(
            symbol,
            "greek_units",
            TERMS,
            lambda x: x == "delta/share; gamma/USD; theta/day; vega/vol-point",
        )
        if (
            px is not None
            and spot is not None
            and None not in (*terms.values(), *greeks.values())
        ):
            try:
                spec = instrument(symbol, terms)
                expected_delivery = (
                    r.underlying if spec["settlement"] == "physical" else "cash:USD"
                )
                c.require(
                    spec["deliverable"] == expected_delivery,
                    symbol + ": nonstandard or mismatched deliverable",
                )
                validate_quote(
                    symbol,
                    dict(
                        mark=px,
                        bid=px,
                        ask=px,
                        delta=greeks["delta"],
                        spot=spot,
                        source="already validated field receipts",
                        asof=r.at,
                        depth=units,
                        **{k: greeks[k] for k in ("gamma", "theta", "vega")},
                    ),
                    spec,
                    r.at,
                )
                legs.append((spec, px, greeks["delta"]))
            except ValueError as exc:
                c.errors.append(symbol + ": " + str(exc))
    if len(legs) == len(r.legs):
        first, price, delta = legs[0]
        mult = first["multiplier"]
        debit = price
        if len(legs) == 2:
            other = legs[1][0]
            c.require(
                all(
                    first[k] == other[k]
                    for k in (
                        "kind",
                        "underlying",
                        "expiry",
                        "settlement",
                        "exercise_style",
                        "multiplier",
                        "deliverable",
                    )
                ),
                "vertical: incompatible contract definitions",
            )
            width = (other["strike"] - first["strike"]) * (
                1 if first["kind"] == "call" else -1
            )
            c.require(
                width > 0,
                "vertical: short leg creates a credit or uncovered structure",
            )
            group = fingerprint(r.legs)
            c.get(group, "atomic_combo_permitted", ACCOUNT, yes)
            c.get(
                group,
                "combo_source",
                FAST,
                lambda v: v == "firm_atomic_complex_book",
            )
            debit = c.get(group, "combo_ask_debit", FAST, positive)
            c.get(group, "combo_ask_size", FAST, lambda n: positive(n) and n >= units)
            if debit is not None:
                c.require(
                    fees is not None
                    and debit * mult * units + fees < width * mult * units,
                    "vertical: debit and opening fees reach or exceed strike width",
                )
            delta -= legs[1][2]
        if debit is not None:
            expense = debit * mult * units
        hedge_delta = delta * mult * units * spot
        if r.route == "hedge":
            protected = c.get(r.underlying, "held_shares", ACCOUNT, nonnegative)
            c.require(
                len(legs) == 1
                and first["kind"] == "put"
                and first["settlement"] == "physical"
                and first["deliverable"] == r.underlying
                and protected is not None
                and units * mult <= protected,
                "protection: matching covered inventory required",
            )
    return expense, hedge_delta


def share_cost_and_delta(c, fees):
    r = c.req
    units = r.quantity
    expense = hedge_delta = None
    symbol = r.symbol
    buy = r.route != "short"
    c.get(symbol, "trade_status", FAST, lambda s: s == "regular_open")
    c.get(symbol, "permitted_buy" if buy else "permitted_short", ACCOUNT, yes)
    increment = c.get(symbol, "quantity_step", ACCOUNT, positive)
    if increment is not None:
        c.require(
            math.isclose(
                units / increment, round(units / increment), rel_tol=0, abs_tol=1e-7
            ),
            symbol + ": quantity increment",
        )
    if units != int(units):
        c.get(symbol, "fractional_eligible", ACCOUNT, yes)
    px = c.book(symbol, units, buy)
    if px is not None:
        expense = px * units
    if r.route in {"leveraged_etf", "inverse_etf", "hedge"}:
        valid_index = lambda s: isinstance(s, str) and bool(s.strip())
        benchmark = c.get(symbol, "issuer_benchmark", TERMS, valid_index)
        proxy_benchmark = c.get(r.underlying, "issuer_benchmark", TERMS, valid_index)
        c.require(
            benchmark == proxy_benchmark,
            "fund and economic proxy have different reference indexes",
        )
        c.get(symbol, "reset_period", TERMS, lambda x: x == "daily")
        multiple = c.get(
            symbol,
            "signed_multiple",
            TERMS,
            lambda x: finite(x) and (x > 1 if r.route == "leveraged_etf" else x < 0),
        )
        if expense is not None and multiple is not None:
            hedge_delta = expense * multiple
    if r.route in {"short", "margin"}:
        initial = c.get(symbol, "initial_margin", ACCOUNT, positive)
        maintenance = c.get(symbol, "maintenance_margin", ACCOUNT, positive)
        if None not in (initial, maintenance):
            c.require(maintenance <= initial, "margin schedule inconsistent")
        excess = c.get(
            "account", "available_margin_collateral_usd", ACCOUNT, nonnegative
        )
        if None not in (initial, expense, excess, fees):
            c.require(
                expense * initial + fees <= excess,
                "insufficient initial collateral",
            )
        c.get(
            "account",
            "liquidation_terms",
            TERMS,
            lambda v: isinstance(v, str) and bool(v.strip()),
        )
        if r.route == "margin":
            c.get("account", "debit_apr", ACCOUNT, nonnegative)
            c.get("account", "debit_day_count", TERMS, lambda x: x in (360, 365))
        else:
            c.get(
                symbol,
                "confirmed_locate_units",
                FAST,
                lambda n: positive(n) and n >= units,
            )
            c.get(symbol, "stock_loan_apr", ACCOUNT, nonnegative)
            c.get(symbol, "borrow_day_count", TERMS, lambda x: x in (360, 365))
            c.get(symbol, "recall_status", FAST, lambda x: x == "clear")
            c.get(
                symbol,
                "recall_buyin_terms",
                TERMS,
                lambda v: isinstance(v, str) and bool(v.strip()),
            )
            c.get(
                symbol,
                "short_dividend_terms",
                TERMS,
                lambda v: isinstance(v, str) and bool(v.strip()),
            )
    return expense, hedge_delta


def assess(request: Request, reader: ReadOnlyEvidence):
    r = request
    c = Check(reader, r)
    regular(r.at)
    if (
        r.route not in ROUTES
        or not all(
            isinstance(x, str) and x.strip()
            for x in [r.context, r.decision_id, r.symbol, r.underlying]
        )
        or not positive(r.quantity)
    ):
        raise ValueError("invalid research request")
    has_options = bool(r.legs)
    if (r.route == "defined_risk_option" and not has_options) or (
        has_options and r.route not in {"defined_risk_option", "hedge"}
    ):
        raise ValueError("invalid route/leg combination")
    if has_options:
        if (
            r.symbol != r.underlying
            or len(r.legs) not in (1, 2)
            or r.quantity != int(r.quantity)
        ):
            raise ValueError(
                "positive integer option units and an identified underlying required"
            )
        if (
            any(not isinstance(s, str) or not s or type(n) != int for s, n in r.legs)
            or [n for s, n in r.legs] != [1, -1][: len(r.legs)]
            or len({s for s, n in r.legs}) != len(r.legs)
        ):
            raise ValueError(
                "only single-long or equal-ratio debit verticals are supported"
            )
    elif r.route in {"margin", "short"} and r.symbol != r.underlying:
        raise ValueError("a stock route requires its own underlying")
    for field in ("read_only_grant", "research_use_and_retention", "us_regular_usd"):
        c.get("account", field, TERMS, yes)
    c.get("account", "permission_" + r.route, ACCOUNT, yes)
    cash = c.get("account", "available_cash_usd", ACCOUNT, nonnegative)
    capacity = c.get("account", "available_buying_power_usd", ACCOUNT, nonnegative)
    # Per-order all-in USD estimate includes commissions, exchange and regulatory fees.
    order_ref = fingerprint([r.route, r.symbol, r.underlying, r.quantity, r.legs])
    fees = c.get(order_ref, "fee_usd", ACCOUNT, nonnegative)
    c.get(order_ref, "regular_limit_size_permitted", ACCOUNT, yes)
    if has_options:
        expense, hedge_delta = option_cost_and_delta(c, fees)
    else:
        expense, hedge_delta = share_cost_and_delta(c, fees)
    if r.route == "hedge":
        exposure = c.get(r.underlying, "portfolio_beta_exposure_usd", ACCOUNT, positive)
        if hedge_delta is not None and exposure is not None:
            c.require(
                -exposure <= hedge_delta < 0,
                "hedge fails to reduce measured signed exposure without reversal",
            )
    if expense is not None and fees is not None:
        limit = capacity if r.route in ("margin", "short") else cash
        if limit is not None:
            c.require(
                expense + fees <= limit, "insufficient cash or broker-side buying power"
            )
    if c.fast_times:
        c.require(
            (max(c.fast_times) - min(c.fast_times)).total_seconds() <= 2,
            "fast input times differ by more than two seconds",
        )
    if c.errors:
        grade = "unavailable"
    elif c.authenticated:
        grade = "verified_readonly_preflight"
    else:
        grade = "modeled_feasible"
    return {
        "decision_id": r.decision_id,
        "at": r.at,
        "route": r.route,
        "classification": grade,
        "verified_executable_preflight": grade == "verified_readonly_preflight",
        "filled": False,
        "blockers": list(dict.fromkeys(c.errors)),
        "used_receipts": sorted({o.receipt for o in c.observations}),
    }
