"""Run registered allocation variants and primary account paired inference."""

import numpy as np
import pandas as pd

from allocations import METHODS, weights
from inputs import RESULT, dump
from ledger import arrays, simulate
from market import market
from statistics_tools import paired


def metrics(frame):
    ret = frame["return"].to_numpy()
    n = len(ret)
    path = np.cumprod(1 + ret)
    total = (1 + ret).prod() - 1
    peak = np.maximum.accumulate(np.r_[1.0, path])[1:]
    old = frame.nav / (1 + ret)
    market = frame.market_return.to_numpy()
    beta = np.cov(ret, market, ddof=1)[0, 1] / np.var(market, ddof=1)
    return dict(
        sessions=n,
        market_beta=beta,
        total_return=total,
        cagr=(1 + total) ** (252 / n) - 1,
        annual_vol=np.std(ret, ddof=1) * np.sqrt(252),
        max_drawdown=np.min(path / peak - 1),
        mean_invested=frame.invested.mean(),
        mean_positions=frame.positions.mean(),
        mean_hhi_nav=frame.hhi_nav.mean(),
        mean_largest_weight=frame.largest_weight.mean(),
        annual_traded_notional=(frame.notional / old).sum() * 252 / n,
        annual_cost_nav=(frame.cost / old).sum() * 252 / n,
        expired_dollars_over_requests=frame.expired_target_dollars.sum()
        / frame.requested_notional.sum()
        if frame.requested_notional.sum() > 0
        else np.nan,
        rounding_dollars_at_formations=frame.rounded_target_dollars.sum(),
        mean_receivables_weight=(frame.receivables / frame.nav).mean(),
        mean_hedge_weight=frame.hedge_weight.mean(),
        total_cost_dollars=frame.cost.sum(),
    )


def run(out=RESULT):
    m = market()
    target_by_date, target_rows = weights(m)
    out.mkdir(exist_ok=True, parents=True)
    dump(target_rows, out / "allocation_targets.csv.gz")
    a = arrays(m)
    market_return = m.adjusted.SPY.pct_change(fill_method=None)
    summaries = []
    primary = []
    returns = []
    fills = []
    for method in METHODS:
        targets = {i: r[method] for i, r in target_by_date.items()}
        for capital in [1000, 5000, 25000, 100000]:
            for units, step in [("whole", 1.0), ("fractional", 0.001)]:
                for bps in [5, 20]:
                    is_primary = (capital, units, bps) == (25000, "whole", 5)
                    frame, trades = simulate(
                        a, targets, capital, step, bps / 10000, detail=is_primary
                    )
                    frame["market_return"] = frame.date.map(market_return)
                    if is_primary:
                        primary.append(frame.assign(method=method))
                        if not trades.empty:
                            fills.append(trades.assign(method=method))
                    tags = dict(method=method, capital=capital, units=units, bps=bps)
                    returns.append(frame[["date", "return"]].assign(**tags))
                    year = frame.date.dt.year
                    for period, sub in [
                        ("all", frame),
                        ("through_2023", frame[year <= 2023]),
                        ("2024plus", frame[year >= 2024]),
                    ] + [(str(k), frame[year == k]) for k in [2024, 2025, 2026]]:
                        summaries.append(dict(**tags, period=period, **metrics(sub)))
    primary = pd.concat(primary, ignore_index=True)
    dump(primary, out / "allocation_daily_primary.csv.gz")
    dump(pd.concat(fills, ignore_index=True), out / "allocation_trades_primary.csv.gz")
    dump(pd.concat(returns, ignore_index=True), out / "allocation_returns.csv.gz")
    metrics_all = pd.DataFrame(summaries)
    comparison = metrics_all[metrics_all.method == "equal"][
        ["capital", "units", "bps", "period", "cagr"]
    ].rename(columns={"cagr": "equal_cagr"})
    metrics_all = metrics_all.merge(
        comparison, on=["capital", "units", "bps", "period"], validate="m:1"
    )
    metrics_all["cagr_difference_vs_equal"] = metrics_all.cagr - metrics_all.equal_cagr
    dump(metrics_all, out / "allocation_summary.csv")
    frame = primary.pivot(index="date", columns="method", values="return")
    tests = []
    for period, sub in [("all", frame), ("2024plus", frame[frame.index.year >= 2024])]:
        active = sub.drop(columns=["equal", "cash", "spy"]).sub(sub.equal, axis=0)
        stats = paired(active.to_numpy(), 20)
        for col, *numbers in zip(active.columns, *stats):
            tests.append([period, col, len(sub), *numbers])
    dump(
        pd.DataFrame(
            tests,
            columns=[
                "period",
                "method",
                "sessions",
                "daily_mean_difference",
                "lower",
                "upper",
                "p",
                "holm_p",
            ],
        ),
        out / "allocation_inference.csv",
    )


if __name__ == "__main__":
    import argparse
    from pathlib import Path

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=RESULT)
    run(parser.parse_args().out)
