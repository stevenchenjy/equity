"""Causal synthetic stress against the same simulated multi-instrument economic ledger."""

import argparse
from datetime import date
from math import floor
from pathlib import Path
import pandas as pd
from profiles import OUT, save

from experiments.phase_vi.execution import simulator as sim
from experiments.phase_vi.risk.allocation import RULES, weighted_risk
from experiments.phase_vi.risk.analytics import portfolio_risk
from experiments.multi_strategy.options_model.model import put

DAY0 = "2025-03-03"
FILL = "2025-03-04"
SHOCK = "2025-03-05"
UNWIND = "2025-03-06"
EXPIRY = "2025-04-04"
UNDER = ["BROAD", "TECH", "SEMI", "SINGLE", "SHORT"]
SPLIT = {
    "BROAD": "broad_equity",
    "TECH": "technology",
    "SEMI": "semiconductors",
    "SINGLE": "individual_stock",
    "SHORT": "technology",
}
MIXED = {
    "BROAD": 300,
    "TECH": 150,
    "SEMI": 100,
    "SINGLE": 75,
    "LONG3": 100,
    "SHORT": -100,
    "P100": 1,
    "P95": 1,
    "P90": -1,
}
TERMS = {
    "LONG3": {
        "kind": "fund",
        "underlying": "BROAD",
        "leverage_multiple": 3,
        "initial": 1.0,
        "maintenance": 0.75,
    }
}
for strike in [90, 95, 100]:
    TERMS["P" + str(strike)] = {
        "kind": "put",
        "strike": float(strike),
        "underlying": "BROAD",
        "multiplier": 100,
        "expiry": EXPIRY,
        "settlement": "physical",
        "exercise_style": "american",
    }


def at(day):
    # US daylight saving starts March 9, 2025. Timestamps retain original UTC offsets.
    return day + "T16:00:00" + ("-04:00" if day >= "2025-03-09" else "-05:00")


def book(day, shocks=None, vol=0.25, spread_multiple=1.0, depth=10000, borrow=0.02):
    shocks = shocks or {}
    spots = {s: 100 * (1 + shocks.get(s, 0)) for s in UNDER}
    spot = spots["BROAD"]
    days = max(0, (date.fromisoformat(EXPIRY) - date.fromisoformat(day)).days)
    quotes = {}

    def mk(symbol, mark, spot, delta, option=False, gamma=0.0, vega=0.0, theta=0.0):
        half = (max(0.05, 0.01 * mark) if option else 0.0005 * mark) * spread_multiple
        quotes[symbol] = dict(
            mark=mark,
            bid=max(0.0, mark - half),
            ask=mark + half,
            spot=spot,
            delta=delta,
            depth=depth,
            gamma=gamma,
            vega=vega,
            theta=theta,
            asof=at(day),
            source="conditional_synthetic",
            borrow_available=10000,
            borrow_rate=borrow,
        )

    for s, px in spots.items():
        mk(s, px, px, 1.0)
    geared = max(0.01, 100 * (1 + 3 * shocks.get("BROAD", 0)))
    mk("LONG3", geared, spot, 3 * geared / spot)
    for strike in [90, 95, 100]:
        mid, greeks = put(spot, strike, days, vol, 0.04, 0.0)
        if not days:
            greeks = (-1.0 if spot < strike else 0.0, 0.0, 0.0, 0.0, 0.0)
        delta, gamma, vega, theta, _ = greeks
        mk("P" + str(strike), mid, spot, delta, True, gamma, vega, theta)
    return quotes


def open_book(positions):
    state = sim.initial_state(100000.0, margin=True, max_leverage=3.0)
    state = sim.advance(state, at=at(DAY0), quotes=book(DAY0), instruments=TERMS)
    order = dict(
        id="funded-fixture",
        opportunity_id="synthetic-portfolio",
        decision_id="synthetic-allocation",
        created_at=at(DAY0),
        information_cutoff=at(DAY0),
        eligible_at=at(FILL),
        expires_at=at(FILL),
        type="market",
        tif="DAY",
        legs=[dict(symbol=k, quantity=v) for k, v in positions.items()],
    )
    state = sim.submit(state, order)
    state = sim.advance(state, at=at(FILL), quotes=book(FILL), instruments=TERMS)
    if state["orders"][order["id"]]["status"] != "filled":
        raise ValueError(state["orders"][order["id"]])
    return state


def stress(out):
    mixed = open_book(MIXED)
    levered = open_book({"BROAD": 1800})
    short = open_book({"SHORT": -1100})
    # A joint price path above measures mark-to-market loss. This separate covariance
    # perturbation holds all delta weights and asset volatilities fixed.
    weights = portfolio_risk(mixed)["economic_exposure_by_underlying"]
    vols = {"BROAD": 0.20, "TECH": 0.30, "SEMI": 0.40, "SINGLE": 0.45, "SHORT": 0.35}
    corr = []
    for rho in [0.25, 0.85]:
        names = sorted(weights)
        w = [weights[k] for k in names]
        cov = [
            [vols[i] * vols[j] * (1 if i == j else rho) for j in names] for i in names
        ]
        variance, contri = weighted_risk(w, cov)
        corr.extend(
            dict(
                common_correlation=rho,
                underlying=s,
                signed_delta_nav=w[j],
                assumed_annual_volatility=vols[s],
                annual_portfolio_delta_volatility=variance**0.5,
                variance_contribution_share=contri[j] / variance,
            )
            for j, s in enumerate(names)
        )
    save(pd.DataFrame(corr), out / "correlation_stress.csv")
    runs = [
        ("unchanged_market", mixed, SHOCK, {}, 0.25, 1.0, 10000, None),
        (
            "broad_decline_20",
            mixed,
            SHOCK,
            {s: -0.20 for s in UNDER},
            0.25,
            1.0,
            10000,
            None,
        ),
        (
            "technology_and_semiconductors",
            mixed,
            SHOCK,
            {
                "BROAD": -0.10,
                "TECH": -0.30,
                "SEMI": -0.45,
                "SINGLE": -0.15,
                "SHORT": -0.30,
            },
            0.25,
            1.0,
            10000,
            None,
        ),
        ("individual_gap_50", mixed, SHOCK, {"SINGLE": -0.50}, 0.25, 1.0, 10000, None),
        ("iv_up_20_points", mixed, SHOCK, {}, 0.45, 1.0, 10000, None),
        (
            "correlated_selloff",
            mixed,
            SHOCK,
            {
                "BROAD": -0.25,
                "TECH": -0.27,
                "SEMI": -0.30,
                "SINGLE": -0.27,
                "SHORT": -0.25,
            },
            0.45,
            1.0,
            10000,
            None,
        ),
        ("mixed_short_squeeze", mixed, SHOCK, {"SHORT": 1.0}, 0.45, 1.0, 10000, None),
        (
            "standalone_short_squeeze",
            short,
            SHOCK,
            {"SHORT": 1.0},
            0.45,
            1.0,
            10000,
            None,
        ),
        ("margin_gap", levered, SHOCK, {"BROAD": -0.50}, 0.25, 1.0, 10000, None),
        (
            "margin_gap_thin_exit",
            levered,
            SHOCK,
            {"BROAD": -0.50},
            0.25,
            10.0,
            10,
            None,
        ),
        ("house_margin_increase", levered, SHOCK, {}, 0.25, 1.0, 10000, "margin_terms"),
        (
            "contract_expiry_physical",
            mixed,
            EXPIRY,
            {"BROAD": -0.15},
            0.25,
            1.0,
            10000,
            None,
        ),
        (
            "short_put_early_assignment",
            mixed,
            SHOCK,
            {"BROAD": -0.15},
            0.25,
            1.0,
            10000,
            "assignment",
        ),
    ]
    flat = open_book({"BROAD": 1600, "SHORT": -100})
    for name, bps in [
        ("original_31d_carry", 0.0),
        ("financing_and_loan_plus_500bp", 0.05),
    ]:
        # New terms become known on the March 5 close; interest applies over the next 30 calendar days.
        day = sim.advance(
            flat,
            at=at(SHOCK),
            quotes=book(SHOCK, borrow=0.02 + bps),
            rates={"cash_rate": 0.04, "debit_spread": 0.03 + bps},
        )
        runs.append((name, day, EXPIRY, {}, 0.25, 1.0, 10000, None))
    rows = []
    positions = []
    events = []
    exposures = []
    for name, start, day, shocks, vol, width, depth, action in runs:
        start_nav = start["metrics"]["nav"]
        actions = []
        if action == "assignment":
            actions = [
                dict(
                    id="explicit-assignment",
                    known_at=at(day),
                    effective_date=day,
                    kind="assignment",
                    symbol="P90",
                    quantity=1,
                )
            ]
        if action == "margin_terms":
            actions = [
                dict(
                    id="modeled-house-increase",
                    known_at=at(day),
                    effective_date=day,
                    kind="margin_terms",
                    symbol="BROAD",
                    initial=0.8,
                    maintenance=0.7,
                )
            ]
        state = sim.advance(
            start,
            at=at(day),
            quotes=book(
                day,
                shocks,
                vol,
                width,
                depth,
                borrow=0.07 if name == "financing_and_loan_plus_500bp" else 0.02,
            ),
            actions=actions,
        )
        steps = [("before", start), ("shock", state)]
        if state["force_symbols"]:
            state = sim.advance(
                state, at=at(UNWIND), quotes=book(UNWIND, shocks, vol, width, depth)
            )
            steps.append(("next_close", state))
        for stage, ss in steps:
            m = ss["metrics"]
            risk = portfolio_risk(
                ss,
                sector_map=SPLIT,
                financing_rate=ss["rates"]["cash_rate"] + ss["rates"]["debit_spread"],
                borrow_rates={s: q["borrow_rate"] for s, q in ss["quotes"].items()},
            )
            rows.append(
                dict(
                    scenario=name,
                    stage=stage,
                    date=ss["last_at"][:10],
                    opening_nav=start_nav,
                    return_from_funded_open=m["nav"] / start_nav - 1,
                    reserve_cash=m["cash"],
                    margin_call=m["margin_call"],
                    insolvent=m["insolvent"],
                    fills=len(ss["fills"]),
                    option_delta_units_broad=risk["option_greeks_by_underlying"]
                    .get("BROAD", {})
                    .get("delta_units", 0.0),
                    debit_interest_run_rate=risk["estimated_annual_debit_interest"],
                    stock_loan_run_rate=risk["estimated_annual_stock_loan"],
                    **{
                        k: m[k]
                        for k in [
                            "nav",
                            "gross_exposure",
                            "net_exposure",
                            "net_delta",
                            "effective_leverage",
                            "initial_required",
                            "maintenance_required",
                            "buying_power_stock",
                            "margin_utilization",
                            "spendable",
                            "realized_pnl",
                            "unrealized_pnl",
                            "gross_leg_delta",
                            "gamma",
                            "theta",
                            "vega",
                            "cash_interest",
                            "financing",
                            "borrow",
                            "fees",
                            "spread_cost",
                            "slippage",
                        ]
                    },
                )
            )
            for s, q in ss["positions"].items():
                if q:
                    positions.append(
                        dict(
                            scenario=name,
                            stage=stage,
                            symbol=s,
                            units=q,
                            mark=ss["quotes"][s]["mark"],
                        )
                    )
            for underlying, v in risk["economic_exposure_by_underlying"].items():
                exposures.append(
                    dict(
                        scenario=name,
                        stage=stage,
                        underlying=underlying,
                        sector=SPLIT.get(underlying, "unclassified"),
                        delta_nav=v,
                    )
                )
        for e in state["events"][len(start["events"]) :]:
            events.append(
                dict(
                    scenario=name,
                    event=e["kind"],
                    at=e["at"],
                    symbol=e.get("symbol"),
                    reason=e.get("reason"),
                    delivered=e.get("delivered_quantity"),
                )
            )
    for name, records in [
        ("stress_book", rows),
        ("stress_positions", positions),
        ("stress_events", events),
        ("stress_economic_exposures", exposures),
    ]:
        save(pd.DataFrame(records), out / (name + ".csv"))


def size_cases(out):
    rows = []
    for cap in RULES["capitals_usd"]:
        reserved = cap * 0.05
        budget = cap * 0.20
        # Each row uses the same cash/collateral budget; deltas intentionally differ by implementation.
        for name, unit_cost, step, initial, exposure, fee in [
            ("ordinary_whole", 100.0, 1, 1, 100.0, 0.01),
            ("ordinary_thousandth", 100.0, 0.001, 1, 100.0, 0.01),
            ("leveraged_etf_3x", 100.0, 1, 1, 300.0, 0.01),
            ("inverse_etf_1x", 100.0, 1, 1, -100.0, 0.01),
            ("financed_stock", 100.0, 1, 0.5, 100.0, 0.01),
            ("direct_short", 100.0, 1, 0.5, -100.0, 0.01),
            ("long_put", 500.0, 1, 1, -5000.0, 1.0),
            ("debit_vertical", 200.0, 1, 1, -2000.0, 2.0),
            ("protective_package", 10500.0, 1, 1, 5000.0, 1.01),
        ]:
            if name in ("long_put", "debit_vertical", "protective_package"):
                one_unit_overhead = {
                    "long_put": 6.0,
                    "debit_vertical": 12.0,
                    "protective_package": 12.00,
                }[name]
            else:
                one_unit_overhead = 0.0005 * unit_cost + max(fee, 0.0001 * unit_cost)
            if name == "ordinary_thousandth":
                # Pay one per-order commission minimum, rather than a minimum per fractional unit.
                qty = floor(budget / (unit_cost * (1 + 0.0006)) / step) * step
                while (
                    qty > 0
                    and qty * unit_cost * (1 + 0.0005)
                    + max(0.01, 0.0001 * qty * unit_cost)
                    > budget + 1e-10
                ):
                    qty = round(qty - step, 6)
            else:
                qty = (
                    floor(budget / (unit_cost * initial + one_unit_overhead) / step)
                    * step
                )
            unavailable = cap < 2000 and name in ("financed_stock", "direct_short")
            if unavailable:
                qty = 0
            if name == "ordinary_thousandth":
                cost = (
                    0.0005 * qty * unit_cost + max(0.01, 0.0001 * qty * unit_cost)
                    if qty
                    else 0.0
                )
            else:
                cost = qty * one_unit_overhead
            rows.append(
                dict(
                    capital=cap,
                    implementation=name,
                    budget=budget,
                    account_cash_reserve=reserved,
                    unit_step=step,
                    funded_units=qty,
                    minimum_one_unit_budget=(unit_cost * initial + one_unit_overhead)
                    * step
                    if step == 1
                    else unit_cost * step * (1 + 0.0005) + 0.01,
                    margin_equity_floor_blocked=unavailable,
                    opening_cost=cost,
                    cash_or_initial_collateral=qty * unit_cost * initial + cost,
                    effective_signed_delta_nav=qty * exposure / cap,
                    opening_cost_nav=cost / cap,
                    external_requirements="margin and dated locate/loan"
                    if name == "direct_short"
                    else "margin terms"
                    if name == "financed_stock"
                    else "chain/depth and permission"
                    if name in ("long_put", "debit_vertical", "protective_package")
                    else "fractional entitlement"
                    if step < 1
                    else "product access and quoted depth",
                )
            )
    save(pd.DataFrame(rows), out / "capital_instruments.csv")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--out", type=Path, default=OUT)
    out = p.parse_args().out
    out.mkdir(exist_ok=True, parents=True)
    size_cases(out)
    stress(out)
