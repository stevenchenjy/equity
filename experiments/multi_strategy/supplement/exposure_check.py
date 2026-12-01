"""Post-hoc descriptive SPY/cash controls sized only from validation-period beta."""
import argparse
from pathlib import Path
import sys

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from run import CONFIG, dates_for, inputs, run_weights, save
from strategies import evaluate_signals, targets_for_period

CANDIDATES = ("equal_weight", "multi_trend")


def beta(candidate, spy, cash):
    excess_market = spy - cash
    if cash.isna().any() or candidate.isna().any() or spy.isna().any() or excess_market.var() <= 0:
        raise ValueError("finite candidate and benchmark returns with varying SPY excess required")
    return (candidate - cash).cov(excess_market) / excess_market.var()


def validation_weights(panel, expected_dates):
    if not panel.index.equals(expected_dates):
        raise ValueError("validation returns must exactly match the configured validation sessions")
    rows = {}
    for name in CANDIDATES:
        value = beta(panel[name], panel.spy, panel.cash)
        rows[name] = (value, float(np.clip(value, 0, 1)))
    return rows


def describe(daily_returns, test, anchor):
    if not daily_returns.index.equals(test.index):
        raise ValueError("test return dates differ")
    nav = pd.concat([pd.Series([1.0], index=[anchor]), (1 + daily_returns).cumprod()])
    years = (nav.index[-1] - anchor).days / 365.25
    return {"beta_spy": beta(daily_returns, test.spy, test.cash),
            "cagr": nav.iloc[-1] ** (1/years) - 1,
            "max_drawdown": (1 - nav / nav.cummax()).max(),
            "volatility": daily_returns.std() * np.sqrt(252)}


def analyze(results, output):
    validation_start, validation_end = CONFIG["periods"]["validation"]
    test_start, test_end = CONFIG["periods"]["test"]
    # Freeze both allocations before loading holdout data.
    validate_prices, _ = inputs(validation_end)
    validation_dates = dates_for(validate_prices, validation_start, validation_end)[1:]
    calibration = pd.read_csv(results/"validation/returns.csv.gz", index_col="date", parse_dates=True)
    weights = validation_weights(calibration, validation_dates)

    prices, rates = inputs(test_end)
    test_dates = dates_for(prices, test_start, test_end)
    observed = pd.read_csv(results/"test/returns.csv.gz", index_col="date", parse_dates=True)
    if not observed.index.equals(test_dates[1:]):
        raise ValueError("test dates inconsistent with the configured experiment")
    rows = []
    for candidate, (estimate, weight) in weights.items():
        spec = {"kind":"fixed", "symbols":["SPY"], "leverage":weight, "frequency":"month"}
        signals = evaluate_signals(prices[["SPY"]], spec)
        targets = targets_for_period(signals, spec, test_dates)
        control, _, _ = run_weights(prices.loc[test_dates,["SPY"]], targets, rates, {})
        actual = describe(observed[candidate], observed, test_dates[0])
        comparison = describe(control.daily_return.iloc[1:], observed, test_dates[0])
        row = {"candidate":candidate, "analysis":"post_hoc_descriptive",
               "fit_start":validation_dates[0].date(), "fit_end":validation_dates[-1].date(),
               "fit_sessions":len(validation_dates), "validation_beta_spy":estimate,
               "target_spy_weight":weight, "target_cash_weight":1-weight,
               "test_start":observed.index[0].date(), "test_end":observed.index[-1].date(),
               "test_sessions":len(observed), "control_execution_cost_usd":control.transaction_cost.sum()}
        for key in actual:
            row[f"candidate_{key}"] = actual[key]
            row[f"control_{key}"] = comparison[key]
            row[f"candidate_minus_control_{key}"] = actual[key] - comparison[key]
        rows.append(row)
    save(pd.DataFrame(rows), output)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--results", type=Path, default=HERE.parent/"results")
    ap.add_argument("--output", type=Path, default=HERE/"results/exposure_controls.csv")
    args = ap.parse_args()
    analyze(args.results, args.output)
