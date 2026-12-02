"""Common-scenario, nonbinding instrument comparison retaining every alternative."""

import math
from datetime import date
from functools import lru_cache

from experiments.multi_strategy.options_model.model import put, quote as option_quote
from .simulator import CFG, finite, transaction_fee, execution_price
from .calendar_clock import latest_completed, stamp, NY

SCENARIO = CFG["scenario"]
PRODUCTS = {
    "QQQ": {"leveraged_etf": "TQQQ", "inverse_etf": "SQQQ"},
    "SPY": {"inverse_etf": "SH"},
}
OPTIONS = {"long_call", "long_put", "call_spread", "put_spread", "protective_put"}


@lru_cache(maxsize=128)
def default_paths(horizon):
    """Each path is an underlying price index initially equal to one."""
    result = {}
    for name, p in zip(SCENARIO["paths"], SCENARIO["probabilities"], strict=True):
        end = {
            "up_10": 1.10,
            "down_10": 0.90,
            "gap_down_30": 0.70,
            "squeeze_50": 1.50,
        }.get(name, 1.0)
        values = [1.0]
        for j in range(1, horizon + 1):
            if name == "whipsaw":
                v = 1.10 if j % 2 and j < horizon else 1.0
            elif name in ("up_10", "down_10"):
                v = end ** (j / horizon)
            else:
                v = end
            values.append(v)
        result[name] = dict(
            spot_factors=values,
            probability=p,
            terminal_iv=0.55 if name == "vol_jump" else SCENARIO["annual_iv"],
        )
    return result


def euro(side, s, k, days, vol, rate):
    value, g = put(s, k, days, vol, rate, 0.0)
    d, gamma, v, theta, _ = g
    if side == "call":
        df = math.exp(-rate * days / 365)
        value += s - k * df
        d += 1
        theta -= rate * k * df / 365
    return [max(0, value), d, gamma, v, theta]


def package(method, base_spot, spot, days, vol, rate):
    legs = {
        "long_call": [("call", 1.0, 1)],
        "long_put": [("put", 1.0, 1)],
        "call_spread": [("call", 1.0, 1), ("call", 1.1, -1)],
        "put_spread": [("put", 1.0, 1), ("put", 0.9, -1)],
        "protective_put": [("put", 0.9, 1)],
    }[method]
    result = [0.0] * 5
    open_half = close_half = 0.0
    for side, k, sign in legs:
        v = euro(side, spot, base_spot * k, days, vol, rate)
        for j in range(5):
            result[j] += 100 * sign * v[j]
        bid, ask = option_quote(
            v[0], {"min_half_spread_points": 0.05, "half_spread_fraction": 0.01}
        )
        open_px = execution_price(ask if sign > 0 else bid, sign)
        close_px = execution_price(bid if sign > 0 else ask, -sign)
        open_half += 100 * sign * (open_px - v[0])
        close_half += 100 * sign * (v[0] - close_px)
    if method == "protective_put":
        result[0] += 100 * spot
        result[1] += 100
        open_half += 100 * (execution_price(spot * 1.0005, 1) - spot)
        close_half += 100 * (spot - execution_price(spot * 0.9995, -1))
    return result, open_half, close_half, len(legs)


def compare_opportunity(opportunity, *, capital, spot, capabilities=None, paths=None):
    if not finite(capital) or capital <= 0:
        raise ValueError("positive research capital required")
    caps = capabilities or {}
    base = opportunity.get("underlying")
    impl = opportunity.get("implementation") or {}
    direction = opportunity.get("direction", "neutral")
    horizon = (opportunity.get("holding_period") or {}).get("expected_sessions")
    supplied_horizon = type(horizon) is int and 1 <= horizon <= 2520
    horizon = horizon if supplied_horizon else SCENARIO["horizon_sessions"]
    cases = default_paths(horizon) if paths is None else paths
    if (
        not cases
        or any(
            len(v["spot_factors"]) != horizon + 1
            or v["spot_factors"][0] != 1
            or any(not finite(x) or x <= 0 for x in v["spot_factors"])
            or not finite(v["probability"])
            or v["probability"] < 0
            or not finite(v["terminal_iv"])
            or v["terminal_iv"] <= 0
            for v in cases.values()
        )
        or abs(sum(v["probability"] for v in cases.values()) - 1) > 1e-9
    ):
        raise ValueError("invalid common scenario panel")
    rates = caps.get("cash_rate", SCENARIO["annual_rate"])
    spread = caps.get("debit_spread", 0.03)
    caldays = max(1, round(horizon * 365 / 252))
    carry = rates * caldays / 365
    target = caps.get("target_weight", SCENARIO["target_delta_nav"])
    if not finite(target) or target < 0:
        raise ValueError("invalid target exposure")
    products = {**PRODUCTS.get(base, {}), **caps.get("product_map", {}).get(base, {})}
    quotes = caps.get("quotes", {})
    negative = direction in (
        "bearish",
        "hedge",
        "protective",
        "hedge_bearish",
        "bearish_hedge",
        "reduce_beta",
    ) or (opportunity.get("engine") == "D" and impl.get("side") != "sell")
    reduce = direction == "reduce_long" or impl.get("side") == "sell"
    eligible_source = opportunity.get("status", "PROPOSED") == "PROPOSED"
    out = []
    for method in SCENARIO["methods"]:
        opt = method in OPTIONS
        sym = (
            "USD"
            if method == "cash"
            else products.get(method)
            if method in ("leveraged_etf", "inverse_etf")
            else base
        )
        if reduce and method == "ordinary":
            sym = impl.get("symbol") or base
        row = dict(
            opportunity_id=opportunity.get("opportunity_id"),
            decision_id=opportunity.get("decision_id")
            or opportunity.get("version_id")
            or opportunity.get("opportunity_id"),
            method=method,
            symbol=sym,
            status="modeled_feasible",
            reason="supplied public book and research assumptions",
            expected_net_payoff_usd=None,
            stress_loss_usd=None,
            modeled_capital_required_usd=None,
            modeled_delta_nav=None,
            modeled_units=0.0,
            path_payoffs_usd={},
            holding_sessions=horizon,
            horizon_basis="opportunity" if supplied_horizon else "illustrative default",
            actual_broker_eligibility="unknown",
            price_evidence="illustrative option model"
            if opt
            else "observed mark with modeled execution costs",
            max_loss_usd=None,
            max_loss_type="unlimited" if method == "short" else "modeled bound",
            source_hash=quotes.get(sym, {}).get("source") if sym else None,
        )
        if method == "cash":
            row.update(
                status="no_trade",
                reason="retain interest-bearing modeled cash",
                modeled_units=0.0,
                modeled_capital_required_usd=0.0,
                modeled_delta_nav=0.0,
                expected_net_payoff_usd=capital * carry,
                expected_excess_over_cash_usd=0.0,
                stress_loss_usd=0.0,
                max_loss_usd=0.0,
                path_payoffs_usd={k: capital * carry for k in cases},
                price_evidence="assumed cash yield",
            )
            out.append(row)
            continue
        if not finite(spot) or spot <= 0 or not base:
            row.update(
                status="unavailable", reason="missing underlying spot or identifier"
            )
            out.append(row)
            continue
        quote = quotes.get(sym) or {}
        qpx = quote.get("mark")
        has_quote = (
            finite(qpx)
            and qpx > 0
            and bool(quote.get("source"))
            and all(finite(quote.get(k)) for k in ("bid", "ask", "depth"))
            and 0 < quote["bid"] <= qpx <= quote["ask"]
            and quote["depth"] > 0
        )
        if has_quote:
            try:
                created = stamp(opportunity["created_at"])
                cutoff = stamp(
                    opportunity.get("information_cutoff") or opportunity["created_at"]
                )
                has_quote = (
                    stamp(quote["asof"]) <= cutoff <= created
                    and stamp(quote["asof"]).astimezone(NY).date()
                    >= latest_completed(created)
                    and (
                        not quote.get("available_at")
                        or stamp(quote["asof"])
                        <= stamp(quote["available_at"])
                        <= cutoff
                    )
                )
            except (ValueError, KeyError, TypeError):
                has_quote = False
        positive_method = method in (
            "ordinary",
            "margin",
            "leveraged_etf",
            "long_call",
            "call_spread",
            "protective_put",
        )
        sign = -1 if method == "short" or (method == "ordinary" and reduce) else 1
        leverage = (
            (-3 if sym == "SQQQ" else -1)
            if method == "inverse_etf"
            else 3
            if method == "leveraged_etf"
            else 1
        )
        if reduce and method == "ordinary":
            leverage = {"TQQQ": 3, "SQQQ": -3, "SH": -1}.get(sym, 1)
        if not eligible_source:
            row.update(
                status="inapplicable",
                reason="source disposition does not propose exposure",
            )
        elif reduce and method != "ordinary":
            row.update(
                status="inapplicable",
                reason="source only reduces a held funded position",
            )
        elif not reduce and (
            (negative and positive_method) or (not negative and not positive_method)
        ):
            row.update(status="inapplicable", reason="different directional exposure")
        elif opt:
            row.update(
                status="theoretical",
                reason="illustrative standardized contract lacks a bound executable option series and NBBO",
            )
        elif not sym or not has_quote:
            row.update(
                status="unavailable",
                reason="missing/stale contemporaneous security book, modeled depth or mapped product",
            )
        elif method == "margin" and (
            not caps.get("margin") or capital < CFG["account"]["minimum_margin_equity"]
        ):
            row.update(
                status="theoretical",
                reason="margin permission or minimum modeled equity unavailable",
            )
        elif method == "short" and (
            not caps.get("margin")
            or not caps.get("borrow_verified")
            or not finite(quote.get("borrow_available"))
            or not finite(quote.get("borrow_rate"))
        ):
            row.update(
                status="theoretical",
                reason="missing verified short eligibility, locate or fee",
            )
        target_amt = capital * target
        if opt:
            start, half, _, legs = package(
                method, spot, spot, caldays + 7, SCENARIO["annual_iv"], rates
            )
            qty = math.floor(target_amt / max(1e-9, abs(start[1] * spot)))
            unit_cost = start[0] + half + transaction_fee(legs, 0, option=True)
            qty = min(qty, math.floor(capital / max(unit_cost, 1e-9)))
            stock_px = execution_price(spot * 1.0005, 1)
            if method == "protective_put":
                qty = min(
                    qty,
                    math.floor(
                        (capital - CFG["fees"]["stock_minimum_usd"]) / unit_cost
                    ),
                    math.floor(
                        capital
                        / (
                            unit_cost
                            + 100 * stock_px * CFG["fees"]["stock_bps_per_side"] / 10000
                        )
                    ),
                )
                qty = max(0, qty)
            base_value = start[0] * qty
            delta = qty * start[1]
            gross = abs(delta * spot)
            open_cost = qty * half + transaction_fee(qty * legs, 0, option=True)
            if method == "protective_put":
                open_cost += transaction_fee(100 * qty, stock_px)
            required = base_value + open_cost
            row.update(
                delta_units=delta,
                gamma=qty * start[2],
                vega_per_vol_point=qty * start[3],
                theta_per_day=qty * start[4],
                exercise_risk="illustrative European pricing; physical or early assignment requires separate explicit contract scenarios",
            )
            max_loss = (
                required
                if method != "protective_put"
                else max(0, required - qty * 90 * spot)
            )
        else:
            # Same initial directional notional across routes. An explicit >1
            # target is needed before a margin-share implementation borrows.
            px = (
                qpx
                if has_quote
                else (spot if method not in ("inverse_etf", "leveraged_etf") else 100.0)
            )
            step = 0.001 if caps.get("fractional", False) else 1.0
            ideal = target_amt / (abs(leverage) * px)
            if reduce:
                held = max(0, caps.get("held_quantity", 0))
                requested = caps.get("requested_quantity", impl.get("max_quantity"))
                ideal = held if target == 0 else ideal
                ideal = min(
                    held, ideal, max(0, requested) if requested is not None else held
                )
            fee_rate = CFG["fees"]["stock_bps_per_side"] / 10000
            ask = quote["ask"] if has_quote else px * 1.0005
            bid = quote["bid"] if has_quote else px * 0.9995
            entry_px = execution_price(ask if sign > 0 else bid, sign)
            reverse_px = execution_price(bid if sign > 0 else ask, -sign)
            if method not in ("margin", "short") and not reduce:
                cash_units = min(
                    (capital - CFG["fees"]["stock_minimum_usd"]) / entry_px,
                    capital / (entry_px * (1 + fee_rate)),
                )
                ideal = min(ideal, max(0, cash_units))
            qty = math.floor(ideal / step + 1e-10) * step
            base_value = qty * px
            gross = abs(leverage) * base_value
            delta = sign * leverage * base_value / spot
            open_cost = qty * sign * (entry_px - px) + transaction_fee(qty, entry_px)
            required = (
                0.5 * base_value
                if method in ("margin", "short")
                else 0.0
                if reduce
                else base_value
            ) + open_cost
            max_loss = None if method == "short" else base_value + open_cost
            if (
                has_quote
                and qty > quote["depth"] + 1e-9
                and row["status"] == "modeled_feasible"
            ):
                row.update(
                    status="unavailable",
                    reason="requested comparison units exceed modeled depth",
                )
            if (
                method == "short"
                and qty > quote.get("borrow_available", 0)
                and row["status"] == "modeled_feasible"
            ):
                row.update(
                    status="unavailable", reason="locate smaller than requested short"
                )
        if (
            not qty
            or required > capital + 0.000001
            or gross > capital * caps.get("max_leverage", 1.0) + 1e-8
        ) and row["status"] == "modeled_feasible":
            row.update(
                status="unavailable",
                reason="unit granularity, cash, position cap or leverage ceiling",
            )
        payoffs = {}
        charges = {}
        for name, path in cases.items():
            f = path["spot_factors"]
            end = spot * f[-1]
            if opt:
                val, _, exit_half, nlegs = package(
                    method, spot, end, 7, path["terminal_iv"], rates
                )
                exit_cost = qty * exit_half + transaction_fee(
                    qty * nlegs, 0, option=True
                )
                if method == "protective_put":
                    exit_cost += transaction_fee(
                        100 * qty, execution_price(end * 0.9995, -1)
                    )
                trade_pnl = qty * (val[0] - start[0])
                interest = (capital - base_value - open_cost) * carry
                finance = borrow = 0.0
            else:
                endfactor = f[-1]
                if (
                    method in ("inverse_etf", "leveraged_etf")
                    or (reduce and abs(leverage) != 1)
                    or (reduce and leverage < 0)
                ):
                    endfactor = math.prod(
                        max(0.0, 1 + leverage * (b / a - 1)) for a, b in zip(f, f[1:])
                    )
                exit_cost = qty * sign * (
                    px - reverse_px
                ) * endfactor + transaction_fee(qty, reverse_px * endfactor)
                trade_pnl = sign * base_value * (endfactor - 1)
                available = (
                    capital
                    - (0 if method == "short" or reduce else base_value)
                    - open_cost
                )
                interest = max(0, available) * carry
                finance = max(0, -available) * (rates + spread) * caldays / 365
                borrow = (
                    base_value
                    * quote.get("borrow_rate", SCENARIO["annual_borrow"])
                    * caldays
                    / 365
                    if method == "short"
                    else 0.0
                )
            payoffs[name] = (
                trade_pnl - open_cost - exit_cost + interest - finance - borrow
            )
            charges[name] = {
                "entry": open_cost,
                "exit": exit_cost,
                "financing": finance,
                "borrow": borrow,
            }
        expected = sum(cases[k]["probability"] * p for k, p in payoffs.items())
        row.update(
            modeled_units=sign * qty,
            modeled_delta_nav=delta * spot / capital,
            modeled_capital_required_usd=required,
            expected_net_payoff_usd=expected,
            expected_excess_over_cash_usd=expected - capital * carry,
            stress_loss_usd=max(0, -min(payoffs.values())),
            path_payoffs_usd=payoffs,
            costs_by_path_usd=charges,
            max_loss_usd=max_loss,
            probability_basis="registered hypothetical weights",
            financing_risk="gaps can exceed modeled capital; margin rules may change"
            if method in ("short", "margin")
            else None,
        )
        if reduce and method == "ordinary":
            row["payoff_basis"] = (
                "change in opportunity cost versus retaining the existing shares plus uncommitted cash carry"
            )
        out.append(row)
    return out
