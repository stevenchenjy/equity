"""Monthly unleveraged three-ETF research portfolios on the frozen Phase II data."""

import json
import sys
from itertools import product
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
EXP = HERE.parents[1]
P2 = EXP / "phase_ii"
sys.path[:0] = [str(P2), str(EXP / "multi_strategy")]
from engine import simulate
from run import dates_for, known_rates, save
from signals_ii import risk_weights
from strategies import targets_for_period

ASSETS = ["SPY", "IEF", "GLD"]
NAMES = ["equal_weight", "inverse_vol", "erc", "risk_cap", "min_variance"]
TERMS = json.loads((P2 / "protocol.json").read_text())["engine"]
OUT = HERE / "results"
WINDOW = 126
CAP = 0.40


def shares(w, cov):
    return w * (cov @ w) / (w @ cov @ w)


def min_variance(cov):
    """Enumerate active sets for a three-asset, 10%–60% bounded variance minimum."""
    best = None
    for status in product((-1, 0, 1), repeat=3):
        s = np.asarray(status)
        free = s == 0
        if not free.any():
            continue
        w = np.where(s == -1, 0.1, 0.6)
        fixed = ~free
        sub = cov[np.ix_(free, free)]
        base = np.linalg.solve(sub, cov[np.ix_(free, fixed)] @ w[fixed])
        scale = np.linalg.solve(sub, np.ones(free.sum()))
        w[free] = scale * (1 - w[fixed].sum() + base.sum()) / scale.sum() - base
        if w.min() < 0.1 - 1e-10 or w.max() > 0.6 + 1e-10:
            continue
        var = w @ cov @ w
        if best is None or var < best[0]:
            best = (var, w)
    if best is None:
        raise ValueError("no feasible minimum variance allocation")
    return best[1]


def weights(cov):
    equal = np.ones(3) / 3
    erc = risk_weights(cov, "erc")
    # Move from equal dollars toward ERC in 1% steps. First feasible step wins.
    for fraction in np.linspace(0, 1, 101):
        capped = (1 - fraction) * equal + fraction * erc
        if shares(capped, cov).max() <= CAP + 1e-10:
            break
    return dict(
        zip(
            NAMES,
            [equal, risk_weights(cov, "inverse_vol"), erc, capped, min_variance(cov)],
        )
    )


def signals(prices):
    ret = prices.pct_change(fill_method=None)
    index = ret.index
    month = index.to_series().dt.to_period("M")
    decisions = []
    for i in np.flatnonzero(month.ne(month.shift())):
        if i <= WINDOW:
            continue
        covariance = ret.iloc[i - WINDOW : i].cov().to_numpy()
        cov = 0.9 * covariance + 0.1 * np.diag(np.diag(covariance))
        np.fill_diagonal(cov, np.maximum(np.diag(cov), 0.01**2 / 252))
        for name, w in weights(cov).items():
            rc = shares(w, cov)
            decisions.append(
                {
                    "date": index[i],
                    "cov_start": index[i - WINDOW],
                    "cov_end": index[i - 1],
                    "strategy": name,
                    **dict(zip(ASSETS, w)),
                    **dict(zip(["risk_" + s for s in ASSETS], rc)),
                }
            )
    return pd.DataFrame(decisions)


def simulate_panel(prices, rates, decisions, start):
    dates = dates_for(prices, start, "2026-11-30")
    all_daily, all_orders = [], []
    for name, group in decisions.groupby("strategy", sort=False):
        sched = group.set_index("date")[ASSETS].reindex(prices.index)
        target = targets_for_period(sched, {"kind": "monthly"}, dates)
        d, f, _ = simulate(prices.loc[dates], target, rates.loc[dates], TERMS)
        d = d.rename(columns={"equity": "nav", "daily_return": "net_return"})
        # net_return starts on the first evaluated session after the opening anchor.
        d["cost_return"] = d.transaction_cost / d.nav.shift()
        d["strategy"] = name
        f["strategy"] = name
        all_daily.append(d.iloc[1:].rename_axis("date").reset_index())
        all_orders.append(f)
    return pd.concat(all_daily, ignore_index=True), pd.concat(
        all_orders, ignore_index=True
    )


def summary(d, start, end, name):
    rows = []
    for strategy, sub in d.groupby("strategy"):
        a = sub.set_index("date").loc[start:end]
        r = a.net_return
        wealth = np.r_[1.0, (1 + r).cumprod().to_numpy()]
        rows.append(
            {
                "period": name,
                "strategy": strategy,
                "sessions": len(r),
                "total_return": wealth[-1] - 1,
                "cagr": wealth[-1] ** (252 / len(r)) - 1,
                "volatility": r.std() * np.sqrt(252),
                "max_drawdown": -(wealth / np.maximum.accumulate(wealth) - 1).min(),
                "cost_return_sum": a.cost_return.sum(),
                "turnover_annual": a.turnover.mean() * 252,
                "mean_gold_weight": a.weight_GLD.mean(),
                "mean_max_weight": a.max_weight.mean(),
            }
        )
    return rows


def main():
    prices = pd.read_csv(P2 / "data/prices.csv.gz", index_col="date", parse_dates=True)[
        ASSETS
    ]
    raw = pd.read_csv(
        P2 / "data/rates.csv.gz", index_col="date", parse_dates=True
    ).annual_rate
    rates = known_rates(raw, prices.index)
    decisions = signals(prices)
    OUT.mkdir(exist_ok=True)
    save(decisions[decisions.date >= "2006-01-01"], OUT / "decisions.csv.gz")
    daily, orders = simulate_panel(prices, rates, decisions, "2006-02-01")
    save(daily, OUT / "daily.csv.gz")
    save(orders, OUT / "executions.csv.gz")
    reserved, _ = simulate_panel(prices, rates, decisions, "2026-01-01")
    matches = {
        "equal_weight": "equal_1",
        "inverse_vol": "asset_inverse_vol",
        "erc": "asset_erc",
    }
    reference = pd.read_csv(
        P2 / "results/reserved/returns.csv.gz", index_col="date", parse_dates=True
    )
    for key, base in matches.items():
        series = reserved[reserved.strategy == key].set_index("date").net_return
        np.testing.assert_allclose(
            series, reference.loc[series.index, base], atol=1e-12, rtol=0
        )
    table = []
    for start, end, name in [
        ("2006", "2026-11-30", "full"),
        ("2006", "2018-12-31", "through_2018"),
        ("2019", "2025-12-31", "2019_2025"),
        ("2026", "2026-11-30", "2026_continuous"),
    ]:
        table += summary(daily, start, end, name)
    table += summary(reserved, "2026", "2026-11-30", "2026_fresh")
    table += summary(reserved, "2026-01-30", "2026-11-20", "frozen_peak_to_trough")
    save(pd.DataFrame(table), OUT / "summary.csv")
    print(
        f"{len(daily):,} net daily returns, {len(orders):,} fills, {len(table)} metric rows; three frozen comparators reconciled."
    )


if __name__ == "__main__":
    main()
