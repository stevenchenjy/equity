"""Scenario comparison of funded, integer units against the same underlying shocks."""

import math
from itertools import pairwise
from statistics import stdev

from experiments.phase_vi.execution.comparison import euro
from experiments.phase_vi.execution.simulator import execution_price, transaction_fee

SHOCKS = (-0.3, -0.15, 0, 0.15, 0.5)
IDS = (
    "ordinary_shares",
    "margin_shares",
    "leveraged_etf",
    "inverse_etf",
    "direct_short",
    "long_options",
    "defined_risk_spread",
    "protective_put",
    "maintain_holdings",
    "hold_cash",
)
PRODUCTS = {
    "ETN": {"leveraged_etf": ("ETNG", 2)},
    "CRM": {"leveraged_etf": ("CRMG", 2)},
    "QQQ": {"leveraged_etf": ("TQQQ", 3), "inverse_etf": ("SQQQ", -3)},
}
RESEARCH_DOLLARS = 10_000


def number(v):
    if isinstance(v, bool):
        return None
    try:
        x = float(v)
    except (ValueError, TypeError):
        return None
    return x if math.isfinite(x) else None


def percent(v):
    if not isinstance(v, str) or not v.endswith("%"):
        return None
    z = number(v[:-1])
    return None if z is None else z / 100


def money(v):
    return round(v, 4) if v is not None else None


def payoff(spot, legs, debit, multiplier, contracts=1):
    """At expiry, dollars for one or more equally sized standard option packages."""
    if (
        not math.isfinite(spot)
        or spot < 0
        or not math.isfinite(debit)
        or debit < 0
        or type(multiplier) is not int
        or multiplier < 1
        or type(contracts) is not int
        or contracts < 0
    ):
        raise ValueError("invalid option payoff inputs")
    intrinsic = 0
    for side, strike, units in legs:
        if (
            side not in ("call", "put")
            or not math.isfinite(strike)
            or strike <= 0
            or units not in (-1, 1)
        ):
            raise ValueError("invalid option leg")
        intrinsic += units * max(
            0, (spot - strike) if side == "call" else (strike - spot)
        )
    return (intrinsic - debit) * multiplier * contracts


def reset_return(multiple, returns):
    value = 1.0
    for r in returns:
        if not math.isfinite(r) or r < -1:
            raise ValueError("invalid underlying return")
        value *= max(0, 1 + multiple * r)
    return value - 1


def recovery(loss_fraction):
    return None if loss_fraction >= 1 else max(0, 1 / (1 - max(0, loss_fraction)) - 1)


def realized_vol(close):
    if len(close) < 6 or any(p <= 0 for p in close):
        return None
    return stdev(math.log(b / a) for a, b in pairwise(close)) * math.sqrt(252)


def route_template(name):
    return {
        "id": name,
        "status": "blocked",
        "blockers": [],
        "reference_clock": None,
        "expiry": None,
        "indicative": False,
        "execution_verified": False,
        "capital_required_usd": None,
        "estimated_execution_cost_usd": None,
        "initial_delta_dollars": None,
        "scenario_pnl_usd": {},
        "quantity": None,
        "account_feasibility": {},
        "opportunity_cost_note": "Incremental exposure uses a hypothetical research reference. No real sizing decision.",
    }


def stock_side(asset, short=False):
    mark = asset["mark"]
    books = asset.get("book")
    if not books:
        return mark * (1 + (-1 if short else 1) * 0.0005), "modeled_5bp_half_spread"
    return books["bid" if short else "ask"], "observed_venue_side"


def equity_route(name, symbol, asset, multiple, budget, margin=None):
    r = route_template(name)
    if not asset or not asset.get("mark") or asset["mark"] <= 0:
        r["blockers"] = ["instrument_mark_missing"]
        return r
    mark = asset["mark"]
    short = name == "direct_short"
    price, source = stock_side(asset, short)
    entry = execution_price(price, -1 if short else 1)
    # Choose by common economic target; never size from owner cash or assumed approval.
    n = math.floor(budget / (mark * abs(multiple)))
    signed = -n if short else n
    fee = transaction_fee(n, entry)
    capital = n * entry + fee
    incremental_cost = (
        abs(entry - price) * n
        + fee
        + (
            max(0, asset["book"]["ask"] - asset["book"]["bid"]) / 2 * n
            if asset.get("book")
            else mark * 0.0005 * n
        )
    )
    r.update(
        status="indicative",
        indicative=True,
        reference_clock=asset["asof"],
        quantity=signed,
        instrument=symbol,
        initial_delta_dollars=money(signed * mark * multiple),
        estimated_execution_cost_usd=money(incremental_cost),
        capital_required_usd=money(capital),
        side_source=source,
        execution_unit_price_model=entry,
        scope="one_session_or_immediate_shock",
        dollar_target=budget,
    )
    r["blockers"] = ["firm_executable_price_and_full_depth_unconfirmed"]
    if asset.get("book") and n > asset["book"]["bid_size" if short else "ask_size"]:
        r["blockers"].append("research_size_exceeds_displayed_venue_depth")
    if not asset.get("book") or not asset["book"].get("fresh_at_completion"):
        r["blockers"].append("stale_or_missing_venue_quote")
    margin = margin or {}
    if name in ("margin_shares", "direct_short"):
        initial = percent(margin.get("im_short_ratio" if short else "im_long_ratio"))
        maint = percent(margin.get("mm_short_ratio" if short else "mm_long_ratio"))
        rate = percent(margin.get("short_fee_rate")) if short else None
        im = initial if initial is not None and initial > 0 else 0.5
        r["capital_required_usd"] = money(im * n * entry + fee)
        debit = max(0, 1 - im) * n * entry if not short else 0.0
        r["funding"] = {
            "observed_initial_ratio": initial,
            "observed_maintenance_ratio": maint,
            "provider_reference_short_rate": rate,
            "provider_short_pool_indicative": margin.get("short_pool_remain")
            if short
            else None,
            "provider_permission_indicator": margin.get(
                "is_short_permit" if short else "is_long_permit"
            ),
            "initial_ratio_modeled_if_missing": im
            if initial is None or initial != im
            else None,
            "debit_usd": money(debit),
            "interest_days": 30,
            "rate_basis": "Actual/365 assumed; short rate annualization requires confirmation.",
            "carry_cost_30d_by_assumed_apr": {
                str(apr): money((n * entry if short else debit) * apr * 30 / 365)
                for apr in (0.03, 0.065, 0.12)
            },
            "short_reference_cost_30d_if_annual": money(n * entry * rate * 30 / 365)
            if rate is not None
            else None,
        }
        r["blockers"].extend(
            ["committed_locate_recall_cost_dividends_unconfirmed"]
            if short
            else ["account_debit_apr_and_financing_permission_unconfirmed"]
        )
        if margin.get("is_short_permit" if short else "is_long_permit") is False:
            r["blockers"].append("provider_permission_indicator_false")
        if short:
            r["loss_bound"] = "unbounded on a short squeeze"
            r["short_collateral_note"] = (
                "Sale proceeds encumbered; variation margin, borrow recall and early buy-in possible."
            )
        if maint is not None and maint > 0:
            adverse = 0.5 if short else -0.3
            after = n * mark * (1 + adverse)
            equity = (
                im * n * entry
                + (-1 if short else 1) * n * (mark * (1 + adverse) - entry)
                - fee
            )
            r["funding"]["stress_margin_deficit_usd"] = money(
                max(0, maint * after - equity)
            )
            r["funding"]["stress_spot_change"] = adverse
    if abs(multiple) > 1:
        r["reset"] = {
            "daily_target": multiple,
            "round_trip_underlying": [0.10, 1 / 1.10 - 1],
            "modeled_round_trip_fund_return": reset_return(
                multiple, [0.10, 1 / 1.10 - 1]
            ),
            "scope": "Daily reset before fees, tracking differences, trading halts and liquidation.",
        }
    for shock in SHOCKS:
        fund_change = max(-1, multiple * shock)
        pnl = signed * (mark * (1 + fund_change) - entry) - fee
        r["scenario_pnl_usd"][str(shock)] = money(pnl)
    return r


def option_package(name, legs, debit, spot, budget, days, *, hedge=False, combo=None):
    """Expiry economics including modeled entry fees/slippage; matched delta target, whole contracts."""
    r = route_template(name)
    if not legs or any(
        not l.get("multiplier")
        or number(l.get("ask")) is None
        or l["ask"] <= 0
        or number(l.get("bid")) is None
        or l["bid"] <= 0
        or l["bid"] > l["ask"]
        for l, _ in legs
    ):
        r["blockers"] = ["incomplete_two_sided_leg_or_multiplier"]
        return r
    m = legs[0][0]["multiplier"]
    exp = legs[0][0]["expiry"]
    k = legs[0][0]["strike"]
    if (
        m <= 0
        or any(
            l["multiplier"] != m
            or l["expiry"] != exp
            or l["underlying"] != legs[0][0]["underlying"]
            for l, _ in legs
        )
        or debit is None
        or not math.isfinite(debit)
        or debit <= 0
    ):
        r["blockers"] = ["unmatched_contract_or_invalid_debit"]
        return r
    width = legs[1][0]["strike"] - k if len(legs) == 2 else None
    if width is not None and not 0 < debit < width:
        r["blockers"] = ["spread_debit_outside_strike_width"]
        return r
    typed = [(l["kind"], l["strike"], d) for l, d in legs]
    fees = sum(transaction_fee(1, debit, True) for _ in legs)
    slip = sum(
        abs(
            execution_price(l["ask"] if d > 0 else l["bid"], d)
            - (l["ask"] if d > 0 else l["bid"])
        )
        * m
        for l, d in legs
    )
    total = debit + (fees + slip) / m
    delta = (
        sum(d * l["delta"] for l, d in legs)
        if all(l.get("delta") is not None for l, _ in legs)
        else None
    )
    target = (
        math.floor(budget / (abs(delta) * m * spot))
        if delta and abs(delta) > 1e-8
        else None
    )
    capital_units = math.floor(budget / (total * m))
    units = min(capital_units, target) if target is not None else 0
    midpoint = sum(d * (l["ask"] + l["bid"]) / 2 for l, d in legs)
    max_loss = total * m
    cv = legs[0][0]["kind"] == "call"
    breakeven = k + total if cv else k - total
    if hedge:
        breakeven = spot + total
        max_loss = (spot + total - min(k, spot + total)) * m
    max_gain = (
        (width - total) * m
        if width is not None
        else None
        if cv or hedge
        else (k - total) * m
    )
    primary = legs[0][0]
    cost = money((debit - midpoint) * m + fees + slip)
    r.update(
        status="indicative",
        indicative=True,
        reference_clock=primary.get("asof"),
        expiry=exp,
        quantity=units,
        capital_required_usd=money(total * m),
        estimated_execution_cost_usd=cost,
        initial_delta_dollars=money((delta + (1 if hedge else 0)) * spot * m)
        if delta is not None
        else None,
        scenario_basis="One standard package; protective package includes one equivalent share lot. These per-package values remain visible when research-sized quantity is zero.",
        premium_per_share=money(debit),
        provider_combo=combo,
        contract_multiplier=m,
        break_even_underlying=money(breakeven),
        maximum_theoretical_loss_usd=money(max_loss),
        maximum_theoretical_gain_usd=money(max_gain),
        gain_unbounded=max_gain is None,
        modeled_entry_fee_plus_slippage_usd=money(fees + slip),
        budget_contracts_by_premium=capital_units,
        research_contracts_by_delta=target,
        dollar_target=budget,
        contract_symbols=[l["code"] for l, _ in legs],
        opportunity_cost_note="Premium funds cannot earn the cash alternative. Time value can expire; payoff has no forecast probability.",
    )
    r.update(
        capital_per_package_usd=money(total * m),
        research_sized_capital_required_usd=money(units * total * m),
        research_sized_entry_cost_usd=money(cost * units),
        research_sized_initial_delta_usd=money(r["initial_delta_dollars"] * units)
        if delta is not None
        else None,
    )
    if hedge:
        r.update(
            share_lot_value_usd=money(spot * m),
            initial_cash_if_new_shares_usd=money((spot + total) * m),
        )
    r["blockers"] = [
        "account_option_level_deliverables_and_full_execution_terms_unconfirmed"
    ]
    if not all(l.get("fresh_at_completion") for l, _ in legs):
        r["blockers"].append("stale_or_unverified_leg_book")
    if len(legs) > 1:
        r["blockers"].append("firm_timestamped_atomic_complex_book_unverified")
    if units == 0:
        r["blockers"].append("one_contract_exceeds_reference_delta_or_premium_budget")
    for shock in SHOCKS:
        value = payoff(spot * (1 + shock), typed, total, m) + (
            spot * shock * m if hedge else 0
        )
        r["scenario_pnl_usd"][str(shock)] = money(value)
    r["research_sized_scenario_pnl_usd"] = {
        s: money(v * units) for s, v in r["scenario_pnl_usd"].items()
    }
    r["expiry_delivery"] = {
        "call_exercise_cash_one_lot": money(k * m) if cv else None,
        "put_deliverable_shares": m if not cv else None,
        "short_call_assignment_shares": m if len(legs) > 1 else 0,
        "early_exercise_possible": any(l.get("style") == "AMERICAN" for l, _ in legs),
        "pin_and_post_expiry_gap": len(legs) > 1,
    }
    r["sensitivity"] = {}
    if (
        all(l.get("iv_decimal") and 0 < l["iv_decimal"] < 10 for l, _ in legs)
        and days > 0
    ):

        def model(remaining, bump, underlying_price=spot):
            return (
                sum(
                    d
                    * euro(
                        l["kind"],
                        underlying_price,
                        l["strike"],
                        remaining,
                        max(0.001, l["iv_decimal"] + bump),
                        0.04,
                    )[0]
                    for l, d in legs
                )
                * m
            )

        initial = model(days, 0)
        gap_spot = spot * 0.70
        remaining = max(days - 1, 1e-6)
        share_gap = (gap_spot - spot) * m if hedge else 0
        # Revalue one day later with time value intact. Anchor model changes to the
        # indicated starting mark and subtract the modeled entry friction once.
        r["overnight_gap"] = {
            "assumptions": "One calendar day passes, spot gaps down 30%. European model value change from current calibrated-IV model price, less entry friction. No exit fee or early exercise.",
            "one_package_iv_unchanged_usd": money(
                model(remaining, 0, gap_spot) - initial + share_gap - cost
            ),
            "one_package_iv_plus_10_points_usd": money(
                model(remaining, 0.10, gap_spot) - initial + share_gap - cost
            ),
        }
        r["sensitivity"] = {
            "model": "European holding spot and rates fixed, 4% annual risk-free and zero dividends; American early-exercise and discrete distributions excluded.",
            "one_day_time_change_usd": money(model(max(days - 1, 1e-6), 0) - initial),
            "plus_10_vol_points_usd": money(model(days, 0.10) - initial),
            "minus_10_vol_points_usd": money(model(days, -0.10) - initial),
        }
    return r
