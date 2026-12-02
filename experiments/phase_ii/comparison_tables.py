"""Assemble cross-strategy decision tables and calendar returns from the frozen study."""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from core import BENCHMARKS, CFG, HERE, Market, metric_table, save


def table(folder, name):
    return pd.read_csv(folder / name, index_col="strategy")


def combine(primary, supplemental):
    """The budget experiment repeats the four controls and adds nine accounts."""
    extra = supplemental.drop(index=list(BENCHMARKS))
    return pd.concat([primary, extra], verify_integrity=True)


def report_period(root, period):
    folder = root / period
    budget = folder / "budget_menu"
    result = table(budget, "combined_metrics.csv")
    intervals = combine(table(folder, "metric_intervals.csv"), table(budget, "metric_intervals.csv"))
    result = result.join(intervals, validate="one_to_one")

    if period == "reserved":
        sensitivity = pd.read_csv(folder / "sensitivity.csv").set_index("strategy")
        adverse = sensitivity.query("scenario == 'adverse_cost'")
    else:
        market = Market(CFG[period][1])
        sessions = market.index(*CFG[period])
        accounts = {key: market.account(key, sessions, fees=CFG["adverse_cost"]) for key in market.specs}
        adverse = metric_table(market, accounts, CFG["adverse_cost"])
    stressed = combine(adverse, table(budget, "adverse_metrics.csv"))
    columns = ["total_return", "cagr", "max_drawdown"]
    result = result.join(stressed[columns].add_prefix("adverse_cost_"), validate="one_to_one")

    def worst_gap(path):
        scenarios = table(path, "liquidation_stress.csv")
        return scenarios.groupby(level="strategy").worst_after_gap.min()

    result["worst_two_gap_return"] = combine(worst_gap(folder), worst_gap(budget))
    frontier = pd.read_csv(budget / "expanded_pareto.csv").pivot(
        index="strategy", columns="risk", values="on_frontier"
    )
    result = result.join(frontier.add_prefix("on_frontier_"), validate="one_to_one")
    mandatory = ["adverse_cost_total_return", "cagr_252_lo95", "worst_two_gap_return", "on_frontier_max_drawdown"]
    if result[mandatory].isna().any().any():
        raise ValueError(f"Incomplete comparison in {period}")
    save(result, folder / "comparison.csv", index=True)

    base_returns, budget_returns = [
        pd.read_csv(path / "returns.csv.gz", index_col="date", parse_dates=True) for path in (folder, budget)
    ]
    pd.testing.assert_frame_equal(base_returns[list(BENCHMARKS)], budget_returns[list(BENCHMARKS)])
    daily = base_returns.join(budget_returns.drop(columns=list(BENCHMARKS)), validate="one_to_one")
    daily = daily.loc[:, result.index]
    for frequency, name in [("M", "monthly"), ("Y", "annual")]:
        buckets = daily.index.to_period(frequency)
        compounded = (1 + daily).groupby(buckets).prod() - 1
        np.testing.assert_allclose((1 + compounded).prod() - 1, result.total_return, atol=1e-9)
        dates = daily.index.to_series().groupby(buckets).agg(["first", "last", "count"])
        dates.columns = ["first_session", "last_session", "sessions"]
        save(dates.join(compounded).rename_axis("period"), folder / f"{name}.csv", index=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=HERE / "results")
    root = parser.parse_args().output
    for period in ("history", "reserved"):
        report_period(root, period)
