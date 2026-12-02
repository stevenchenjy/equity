"""Research-only comparison admission using cutoff-bound fields and original receipt checks."""

from copy import deepcopy

from experiments.phase_vi.execution.calendar_clock import regular, stamp
from experiments.phase_vi.execution.simulator import fingerprint, finite
from experiments.phase_vi_hardening.broker.readiness import (
    ACCOUNT,
    FAST,
    TERMS,
    Check,
    Request,
    assess,
    nonnegative,
    positive,
    yes,
)

ROUTES = (
    "ordinary",
    "margin",
    "leveraged_etf",
    "inverse_etf",
    "short",
    "defined_risk_option",
    "hedge",
    "no_trade",
)


def ordinary(request, reader):
    r = request
    if (
        not all(
            isinstance(x, str) and x.strip()
            for x in (r.decision_id, r.context, r.symbol, r.underlying)
        )
        or r.symbol != r.underlying
        or r.legs
        or not positive(r.quantity)
    ):
        raise ValueError(
            "cash share purchase requires a positive quantity and one identified security"
        )
    regular(r.at)
    c = Check(reader, r)
    for field in ("read_only_grant", "research_use_and_retention", "us_regular_usd"):
        c.get("account", field, TERMS, yes)
    cash = c.get("account", "available_cash_usd", ACCOUNT, nonnegative)
    buying_power = c.get("account", "available_buying_power_usd", ACCOUNT, nonnegative)
    c.get("account", "permission_ordinary", ACCOUNT, yes)
    c.get(r.symbol, "permitted_buy", ACCOUNT, yes)
    c.get(r.symbol, "trade_status", FAST, lambda v: v == "regular_open")
    step = c.get(r.symbol, "quantity_step", ACCOUNT, positive)
    if step is not None:
        c.require(
            abs(r.quantity / step - round(r.quantity / step)) < 1e-7,
            "share quantity increment",
        )
    if r.quantity != int(r.quantity):
        c.get(r.symbol, "fractional_eligible", ACCOUNT, yes)
    key = fingerprint([r.route, r.symbol, r.underlying, r.quantity, r.legs])
    c.get(key, "regular_limit_size_permitted", ACCOUNT, yes)
    fee = c.get(key, "fee_usd", ACCOUNT, nonnegative)
    ask = c.book(r.symbol, r.quantity, buy=True)
    if None not in (cash, buying_power, fee, ask):
        c.require(
            ask * r.quantity + fee <= min(cash, buying_power),
            "insufficient settled cash or buying power",
        )
    if c.fast_times:
        c.require(
            (max(c.fast_times) - min(c.fast_times)).total_seconds() <= 2,
            "fast input times differ by more than two seconds",
        )
    grade = (
        "unavailable"
        if c.errors
        else "verified_readonly_preflight"
        if c.authenticated
        else "modeled_feasible"
    )
    return {
        "decision_id": r.decision_id,
        "at": r.at,
        "route": r.route,
        "classification": grade,
        "verified_executable_preflight": grade == "verified_readonly_preflight",
        "filled": False,
        "blockers": c.errors,
        "used_receipts": sorted({o.receipt for o in c.observations}),
    }


class _PinnedReader:
    """Hold one observation version per field throughout the preflight and cost calculation."""

    def __init__(self, reader):
        self.reader = reader
        self.rows = {}

    def read(self, context, subject, field):
        key = (context, subject, field)
        if key not in self.rows:
            self.rows[key] = deepcopy(self.reader.read(*key))
        return deepcopy(self.rows[key])

    def authenticated_receipt(self, observation):
        return self.reader.authenticated_receipt(observation)


def _economics(r, pinned):
    """Compute risk and funding from precisely the observations that passed the gate."""

    def value(subject, field):
        return pinned.rows[(r.context, subject, field)].value

    key = fingerprint([r.route, r.symbol, r.underlying, r.quantity, r.legs])
    fees = value(key, "fee_usd")
    cash = value("account", "available_cash_usd")
    if r.legs:
        first = r.legs[0][0]
        mult = value(first, "multiplier")
        spot = value(r.underlying, "underlying_mark")
        signed_delta = sum(side * value(s, "delta") for s, side in r.legs)
        if len(r.legs) == 2:
            premium = value(fingerprint(r.legs), "combo_ask_debit")
            width = abs(value(first, "strike") - value(r.legs[1][0], "strike"))
            max_profit = r.quantity * mult * (width - premium) - fees
        else:
            premium = value(first, "ask")
            max_profit = (
                r.quantity * mult * (value(first, "strike") - premium) - fees
                if value(first, "kind") == "put"
                else None
            )
        debit = r.quantity * mult * premium
        return {
            "entry_net_debit_including_fee": debit + fees,
            "entry_fee_usd": fees,
            "opening_delta_dollars": signed_delta * mult * spot * r.quantity,
            "derivative_expiry_max_loss_before_exit_and_delivery_costs": debit + fees,
            "derivative_expiry_max_profit_before_exit_and_delivery_costs": max_profit,
            "physical_delivery_terms": value(first, "settlement"),
            "includes_uncommitted_cash_and_other_holdings": False,
        }
    sign = -1 if r.route == "short" else 1
    price = value(r.symbol, "bid" if sign < 0 else "ask")
    size = price * r.quantity
    multiple = (
        value(r.symbol, "signed_multiple")
        if r.route in ("leveraged_etf", "inverse_etf", "hedge")
        else 1
    )
    out = {
        "entry_net_debit_including_fee": sign * size + fees,
        "entry_fee_usd": fees,
        "opening_delta_dollars": multiple * sign * size,
        "includes_uncommitted_cash_and_other_holdings": False,
    }
    if r.route == "margin":
        debit = max(0, size + fees - cash)
        out.update(
            incremental_cash_shortfall_usd=debit,
            estimated_first_day_financing=debit
            * value("account", "debit_apr")
            / value("account", "debit_day_count"),
        )
    if r.route == "short":
        out["estimated_first_day_stock_loan"] = (
            size
            * value(r.symbol, "stock_loan_apr")
            / value(r.symbol, "borrow_day_count")
        )
    return out


def gate(request: Request, reader):
    """Use the same quantity, decision identity, context and cutoff in each preflight."""
    if request.route == "no_trade":
        if request.quantity != 0 or request.legs:
            raise ValueError("no-trade has no units or legs")
        return {
            "decision_id": request.decision_id,
            "at": request.at,
            "route": request.route,
            "classification": "no_trade",
            "verified_executable_preflight": False,
            "filled": False,
            "blockers": [],
            "used_receipts": [],
            "entry_economics": None,
        }
    try:
        regular(request.at)
    except (ValueError, TypeError):
        return {
            "decision_id": request.decision_id,
            "at": request.at,
            "route": request.route,
            "classification": "unavailable",
            "verified_executable_preflight": False,
            "filled": False,
            "blockers": ["outside supported regular session or invalid clock"],
            "used_receipts": [],
            "entry_economics": None,
        }
    pinned = _PinnedReader(reader)
    report = (
        ordinary(request, pinned)
        if request.route == "ordinary"
        else assess(request, pinned)
    )
    report["entry_economics"] = (
        _economics(request, pinned)
        if report["classification"]
        in ("modeled_feasible", "verified_readonly_preflight")
        else None
    )
    return report


def venue_quote(book, *, symbol, at):
    """Translate a normalized venue book into a dated research mark for a plain share.

    The caller obtains the normalized book from the read-only broker adapter. A venue
    midpoint retains its source digest. This function supplies no entitlement or fee
    evidence and cannot promote any gate or create an order.
    """
    if book.get("symbol") != symbol or not book.get("venue"):
        raise ValueError("mismatched security or missing venue")
    raw = book.get("receipt_sha256")
    if (
        not isinstance(raw, str)
        or len(raw) != 64
        or any(c not in "0123456789abcdef" for c in raw)
    ):
        raise ValueError("missing original venue evidence digest")
    source, received, decision = map(stamp, (book["asof"], book["available_at"], at))
    if not source <= received <= decision or (decision - source).total_seconds() > FAST:
        raise ValueError("missing, future or stale venue clock")
    bid, ask, bsize, asize = (book[k] for k in ("bid", "ask", "bid_size", "ask_size"))
    if not all(finite(v) and v > 0 for v in (bid, ask, bsize, asize)) or bid > ask:
        raise ValueError("invalid venue prices or sizes")
    mark = (bid + ask) / 2
    return {
        "asof": source.isoformat(),
        "available_at": received.isoformat(),
        "mark": mark,
        "bid": bid,
        "ask": ask,
        "depth": min(bsize, asize),
        "spot": mark,
        "delta": 1,
        "source": raw,
        "venue": book["venue"],
        "evidence": "single venue; eligibility assessed separately",
    }


def decision_gate(opportunity, requests, reader, *, current_version):
    """Join fresh read-only estimates to a frozen opportunity version. Never submits."""
    from experiments.phase_vi.engines.schema import RULE_HASH, validate

    op = validate(opportunity)
    if op["rule_sha256"] != RULE_HASH:
        raise ValueError("unexpected research rule hash")
    if set(requests) != set(ROUTES):
        raise ValueError("all eight route slots required; use None for missing inputs")
    nonempty = [r for r in requests.values() if r is not None]
    if len({(r.context, stamp(r.at)) for r in nonempty}) > 1:
        raise ValueError(
            "all routes require a common account context and observation clock"
        )
    impl = op["implementation"] or {}
    facts = op.get("observed_facts") or {}
    rows = []
    for name in ROUTES:
        request = requests[name]
        row = {
            "route": name,
            "decision_version": op["version_id"],
            "source_status": op["status"],
            "classification": "unavailable",
            "verified_executable_preflight": False,
            "filled": False,
            "blockers": [],
            "source_authorizes_simulated_route": False,
            "source_fit": "unassessed",
            "holding_period": op["holding_period"],
        }
        if name == "no_trade":
            row.update(classification="no_trade", source_fit="hold_existing_portfolio")
        elif request is None:
            row["blockers"] = ["missing identified instrument and request"]
        elif (
            request.route != name
            or request.decision_id != op["version_id"]
            or request.underlying
            != (
                facts.get("signal_symbol", "SPY")
                if op["engine"] == "D"
                else op["underlying"]
            )
        ):
            raise ValueError(
                "request does not reference the same version, route and economic underlying"
            )
        elif op["status"] != "PROPOSED" or current_version != op["version_id"]:
            row["blockers"] = ["source proposition absent or invalidated"]
        elif (
            stamp(request.at) < stamp(op["created_at"])
            or (impl.get("starts_at") and stamp(request.at) < stamp(impl["starts_at"]))
            or (
                impl.get("expires_at") and stamp(request.at) > stamp(impl["expires_at"])
            )
        ):
            row["blockers"] = ["outside source decision window"]
        elif impl.get("side") == "sell":
            row["blockers"] = [
                "source reduces held inventory; new exposure inapplicable"
            ]
        else:
            row.update(gate(request, reader))
            estimated = row.get("entry_economics")
            if estimated:
                delta = estimated["opening_delta_dollars"]
                wants_negative = op["direction"] in (
                    "bearish",
                    "bearish_hedge",
                    "hedge",
                    "reduce_beta",
                )
                row["source_fit"] = (
                    "same_direction"
                    if delta and ((delta < 0) == wants_negative)
                    else "opposite_direction_or_zero"
                )
                if op["engine"] == "B":
                    native_fits = (
                        name == "ordinary"
                        and request.symbol == impl["symbol"]
                        and request.quantity <= impl["max_quantity"]
                    )
                    if native_fits and impl.get("limit_price") is not None:
                        side_price = (
                            estimated["entry_net_debit_including_fee"]
                            - estimated["entry_fee_usd"]
                        ) / request.quantity
                        native_fits = side_price <= impl["limit_price"]
                    row["source_fit"] = (
                        "within_native_buy_terms"
                        if native_fits
                        else "outside_native_buy_terms"
                    )
            # Cash/security fields establish read-only preflight. The frozen book and original
            # B conditions independently govern allocation; no alternative is authorized here.
        rows.append(row)
    return rows
