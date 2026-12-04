"""Matched-signal cash economics. Observed books are kept separate from scenarios."""

import math
import statistics
from .classifier import number


def charges(notional, qty, sell=False):
    return 0.000003 * qty + (max(0.01, 0.0000206 * notional) if sell else 0.0)


def net_shares(price, end, units, slip=0.001):
    return (
        units * (end - price)
        - charges(price * units, units)
        - charges(end * units, units, True)
        - slip * units * (price + end)
    )


def option_marks(leg, price, moves, days, hold):
    # Dollar-per-share European sensitivity at fixed IV, anchored to the observed midpoint.
    iv = number(leg, "iv_decimal")
    strike = number(leg, "strike")
    bid = number(leg, "bid")
    ask = number(leg, "ask")
    elapsed = hold * 7 / 5
    if not (0 < bid <= ask and iv > 0 and strike > 0 and days > elapsed and moves):
        return []
    sign = 1 if leg.get("kind") == "call" else -1
    normal = statistics.NormalDist()

    def value(spot, tau):
        if spot <= 0:
            return strike if sign < 0 else 0.0
        scale = iv * math.sqrt(tau / 365)
        d1 = math.log(spot / strike) / scale + scale / 2
        return sign * (
            spot * normal.cdf(sign * d1) - strike * normal.cdf(sign * (d1 - scale))
        )

    base = value(price, days)
    return [
        max(0, (ask + bid) / 2 + value(price * max(0, 1 + m), days - elapsed) - base)
        for m in moves
    ]


def routes(q, event, forecast, hold, deep, capacity, capital=290, instrument_caps=None):
    s = q["symbol"]
    price = number(q, "ask") or number(q, "price")
    if price <= 0:
        return {}
    budget = capital / (price * 1.001 + 0.000003)
    maxq = capacity.get("cash_quantity_at_sampled_price")
    qty = math.floor(min(budget, maxq)) if maxq is not None else math.floor(budget)
    gross = forecast.get("gross_mean") if forecast else None
    moves = forecast.get("gross_quantiles", []) if forecast else []
    cap = event.get("cash_terms")

    def shares(n):
        return dict(
            quantity=n,
            expected_net_usd=net_shares(price, price * (1 + gross), n)
            if gross is not None and n > 0 and cap is None
            else None,
            cash_close_scenario_usd=net_shares(price, cap, n)
            if cap and n > 0
            else None,
            down_20pct_scenario_usd=net_shares(price, price * 0.8, n) if n else None,
            maximum_capital_at_risk=n * price,
            capacity_verified=maxq is not None,
            hold_sessions=hold,
        )

    out = {
        "ordinary": shares(qty),
        "fractional": shares(
            math.floor(min(budget, maxq) * 10000) / 10000 if maxq is not None else 0
        ),
    }
    if maxq is None:
        out["fractional"]["status"] = "symbol capacity unknown"
    out["margin"] = dict(
        incremental_units=(capacity.get("cash_and_margin_quantity", 0) - maxq)
        if maxq is not None
        else None,
        expected_net_usd=None,
        reason="requires incremental capacity, financing rate and collateral",
    )
    out["direct_short"] = dict(
        available_units=capacity.get("short_quantity"),
        expected_net_usd=None,
        reason="requires a locate and current borrow charge; loss not capped",
    )
    listed = deep.get("listed_stock_products", {})
    tickers = listed.get("candidates", {}).get(s)
    for k, inverse in [("leveraged_etf", False), ("inverse_etf", True)]:
        candidates = []
        for t in tickers or []:
            v = listed.get("quotes", {}).get(t, {})
            name = v.get("listed_name", "").lower()
            if (
                "inverse" in name or "-2x" in name or "short" in name or "bear" in name
            ) == inverse:
                candidates.append(
                    dict(
                        symbol=t, ask=v.get("ask"), bid=v.get("bid"), asof=v.get("asof")
                    )
                )
        out[k] = dict(
            listed_candidates=candidates,
            directory_checked=tickers is not None,
            hold_sessions=hold,
            expected_net_usd=None,
            reason="daily reset; requires verified mandate, matched advantage, capacity and fresh quote",
        )
    opt = deep.get("instruments", {}).get("options", {}).get(s, {})
    legs = opt.get("legs", {})
    for k in ("call", "put"):
        leg = legs.get(k, {})
        ask = number(leg, "ask")
        mult = number(leg, "multiplier")
        strike = number(leg, "strike")
        good = (
            ask > 0
            and mult == 100
            and leg.get("standard")
            and leg.get("underlying") == s
        )
        debit = ask * mult + 0.0375 if good else None
        instrument_cap = (instrument_caps or {}).get(leg.get("code"), {})
        out[k] = dict(
            account_cash_contracts=instrument_cap.get("cash_quantity_at_sampled_price"),
            capacity_asof=instrument_cap.get("asof"),
            debit=debit,
            affordable=debit <= capital if debit is not None else None,
            maximum_loss=debit,
            expected_net_usd=None,
            asof=leg.get("asof"),
            bid=leg.get("bid"),
            expiry=leg.get("expiry"),
            delta=leg.get("delta"),
            theta=leg.get("theta"),
            reason="historical executable option path and account-specific contract capacity required",
        )
        marks = (
            option_marks(leg, price, moves, opt.get("days_to_expiry") or 0, hold)
            if good
            else []
        )
        if marks:
            # Cross both spreads and pay estimated regulatory charges. No historical chain fills exist.
            exit_values = [
                max(0, m - (ask - number(leg, "bid")) / 2) * 100 for m in marks
            ]
            profits = [
                v - debit - 0.0375 - max(0.01, 0.0000206 * v) for v in exit_values
            ]
            out[k]["modeled_mean_net_per_contract"] = statistics.mean(profits)
            out[k]["modeled_loss_frequency"] = sum(v < 0 for v in profits) / len(
                profits
            )
        if good and cap:
            intrinsic = max(0, (cap - strike) * (1 if k == "call" else -1)) * mult
            out[k]["at_expiry_if_underlying_at_cash_terms"] = intrinsic - debit
    combo = opt.get("combo", {})
    ask = number(combo, "ask")
    first = legs.get("call", {})
    second = legs.get("higher_call", {})
    width = number(second, "strike") - number(first, "strike")
    good = (
        0 < ask < width
        and all(
            l.get("standard")
            and l.get("multiplier") == 100
            and l.get("underlying") == s
            for l in (first, second)
        )
        and first.get("expiry") == second.get("expiry")
    )
    out["debit_spread"] = dict(
        debit=100 * ask + 0.075 if good else None,
        max_gain=100 * (width - ask) - 0.075 if good else None,
        expected_net_usd=None,
        firm_atomic=combo.get("firm_atomic_verified", False),
        asof=combo.get("exchange_asof"),
        reason="firm two-leg debit, atomic capacity and historical matched advantage required",
    )
    if good and moves and number(combo, "bid") > 0:
        lo = option_marks(first, price, moves, opt.get("days_to_expiry") or 0, hold)
        hi = option_marks(second, price, moves, opt.get("days_to_expiry") or 0, hold)
        if lo and hi:
            exit_half = (ask - number(combo, "bid")) / 2
            out["debit_spread"]["modeled_mean_net_per_spread"] = statistics.mean(
                max(0, min(width, l - h) - exit_half) * 100 - 100 * ask - 0.17
                for l, h in zip(lo, hi)
            )
    if gross is not None and not cap:
        days = hold * 7 / 5
        out["margin"]["theoretical_1_5x_net"] = (
            capital * 1.5 * (gross - 0.002) - capital * 0.5 * 0.08 * days / 365 - 0.01
        )
        out["direct_short"]["theoretical_1x_net"] = (
            capital * (-gross - 0.002 - 0.10 * days / 365) - 0.01
        )
        if hold == 1:
            for name, scale in [("leveraged_etf", 2), ("inverse_etf", -1)]:
                out[name]["theoretical_daily_reset_net"] = (
                    capital
                    * (
                        sum(max(-1, scale * m) for m in moves) / len(moves)
                        - 0.002
                        - 0.01 / 252
                    )
                    - 0.01
                    if moves
                    else None
                )
    return out
