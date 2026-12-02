"""Seven funded whole/fractional capital levels on the frozen Phase V opportunity stream."""

import argparse
import sys
from pathlib import Path
import pandas as pd
from profiles import HERE, OUT, save
from experiments.phase_vi.risk.allocation import (
    RULES,
    allocate,
    reallocation,
    weighted_risk,
)

P5 = HERE.parents[1] / "phase_v/construction"
sys.path.insert(0, str(P5))
from market import market
from ledger import arrays, simulate


def funded(out):
    m = market()
    a = arrays(m)
    rows = []
    top = {}
    for date, block in m.signals.groupby("decision", sort=True):
        names = block.sort_values(
            ["distribution_yield", "symbol"], ascending=[False, True]
        ).symbol.tolist()[:6]
        top[m.dates.get_loc(date)] = {s: 1 / 6 for s in names}
    for reserve in (0.0, 0.05):
        weights = {
            i: {k: v * (1 - reserve) for k, v in t.items()} for i, t in top.items()
        }
        for start in RULES["capitals_usd"]:
            for name, step in [("whole", 1.0), ("fractional", 0.001)]:
                d, _ = simulate(a, weights, start, step, 0.0005)
                rows.append(
                    dict(
                        starting_capital=start,
                        units=name,
                        minimum_unit=step,
                        signal_cash_reserve=reserve,
                        sessions=len(d),
                        start=d.date.iloc[0],
                        end=d.date.iloc[-1],
                        terminal_nav=d.nav.iloc[-1],
                        mean_funded_fraction=d.invested.mean(),
                        mean_names=d.positions.mean(),
                        mean_largest_weight=d.largest_weight.mean(),
                        mean_receivables_fraction=(d.receivables / d.nav).mean(),
                        total_cost_dollars=d.cost.sum(),
                        cost_fraction_opening_capital=d.cost.sum() / start,
                        annual_cost_fraction_average_nav=(
                            d.cost / (d.nav / (1 + d["return"]))
                        ).sum()
                        * 252
                        / len(d),
                        unavailable_expired_dollars=d.expired_target_dollars.sum(),
                        rounded_target_dollars=d.rounded_target_dollars.sum(),
                    )
                )
    save(pd.DataFrame(rows), out / "capital_funded.csv")
    prior = pd.read_csv(P5 / "results/allocation_summary.csv")
    control = prior[
        (prior.capital == 25000)
        & (prior.units == "whole")
        & (prior.bps == 5)
        & (prior.period == "2024plus")
    ]
    if control.method.nunique() != 13:
        raise ValueError("Original comparison membership changed")
    save(
        control[
            [
                "method",
                "period",
                "sessions",
                "cagr",
                "max_drawdown",
                "mean_invested",
                "mean_positions",
                "annual_traded_notional",
                "annual_cost_nav",
            ]
        ],
        out / "inherited_sizing_controls.csv",
    )


def compare_sizing(out):
    names = ["broad_core", "active_stock", "defensive_asset"]
    items = [
        dict(
            symbol=s,
            engine=e,
            eligible=True,
            reliability=a,
            expected_return=r,
            uncertainty=u,
            round_trip_cost=0.001,
        )
        for s, e, a, r, u in zip(
            names,
            ["A", "B", "D"],
            [0.9, 0.5, 0.7],
            [0.04, 0.08, 0.015],
            [0.015, 0.075, 0.018],
        )
    ]
    cov = [[0.04, 0.048, 0.002], [0.048, 0.16, 0.001], [0.002, 0.001, 0.01]]
    rows = []
    for method in [
        "equal",
        "fixed_engine",
        "evidence",
        "expected_net",
        "inverse_vol",
        "risk_contribution",
    ]:
        w = allocate(
            method,
            items,
            budget=0.95,
            covariance=cov,
            engine_budgets={"A": 0.60, "B": 0.20, "D": 0.10},
        )
        vals = [w[s] for s in names]
        var, rc = weighted_risk(vals, cov)
        for i, name in enumerate(names):
            rows.append(
                dict(
                    method=method,
                    symbol=name,
                    weight=vals[i],
                    risk_share=rc[i] / var if var else None,
                    portfolio_vol=var**0.5,
                    cash_weight=1 - sum(vals),
                )
            )
    save(pd.DataFrame(rows), out / "sizing_fixture.csv")
    replacements = []
    for description, edge, cost, variance, liquid in [
        ("base", 0.06, 0.002, 0.035, True),
        ("costly", 0.06, 0.02, 0.035, True),
        ("uncertain", 0.045, 0.002, 0.05, True),
        ("insufficient_depth", 0.06, 0.002, 0.035, False),
    ]:
        replacements.append(
            dict(
                case=description,
                candidate_return=edge,
                incumbent_return=0.04,
                uncertainty=0.01,
                cost=cost,
                variance_before=0.04,
                variance_after=variance,
                liquid=liquid,
                **reallocation(
                    edge,
                    0.04,
                    uncertainty=0.01,
                    cost=cost,
                    variance_before=0.04,
                    variance_after=variance,
                    liquid=liquid,
                ),
            )
        )
    save(pd.DataFrame(replacements), out / "replacement_fixture.csv")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--out", type=Path, default=OUT)
    out = p.parse_args().out
    out.mkdir(parents=True, exist_ok=True)
    funded(out)
    compare_sizing(out)
