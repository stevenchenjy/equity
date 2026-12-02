"""Export an aggregate-only coverage table from a completed private reconstruction."""

import argparse
import json
from pathlib import Path

import pandas as pd


def coverage(root):
    a = pd.read_csv(root / "daily.csv")
    o = pd.read_csv(root / "snapshots.csv")
    i = pd.read_csv(root / "observed_intervals.csv")
    lots = pd.read_csv(root / "realized_round_trips.csv")
    archive = json.loads((root / "archive_counts.json").read_text())
    quotes = json.loads((root / "public_quotes_receipt.json").read_text())
    result = {
        "valuation_currency": "USD",
        "household_return_series_eligible": False,
        "broker_accounts_with_reconstructed_returns": 1,
        "balance_observations": len(o),
        "after_close_balance_observations": int(o.is_after_close.sum()),
        "after_close_cash_and_share_checks_passed": int(
            (
                o.is_after_close
                & o.shares_match_daily_close
                & (o.cash_diff_vs_daily_close.abs() <= 0.02)
            ).sum()
        ),
        "max_after_close_public_nav_deviation_bps": float(
            (
                o.loc[o.is_after_close, "public_close_nav_minus_observed"]
                / o.loc[o.is_after_close, "nav"]
            )
            .abs()
            .max()
            * 10000
        ),
        "observed_intervals": len(i),
        "flow_free_twr_intervals": int(i.actual_holding_period_twr.count()),
        "dated_mwr_intervals": int(i.actual_mwr_period.count()),
        "close_aligned_benchmark_intervals": int(i.benchmark_close_alignment.sum()),
        "private_source_files": len(
            json.loads((root / "evidence/sha256.json").read_text())
        ),
        "public_quote_series": len(quotes["sources"]),
        "public_quote_split_events": sum(
            len(z["split_events"]) for z in quotes["sources"]
        ),
        "isolated_canonical_performance_observations": archive[
            "canonical_performance_observations"
        ],
        "timestamped_shadow_observations_through_nov30": archive["observation"],
        "shadow_outcomes_through_nov30": archive["outcome"],
        "shadow_excluded_correction": archive["excluded_correction"],
        "manual_execution_rows_in_vintage": archive["manual_order_states"],
        "delivery_ledger_rows_in_vintage": archive["delivery_attempts"],
        "windows": [],
    }
    for name, sub in a.groupby("window", sort=False):
        result["windows"].append(
            {
                "window": name,
                "start": sub.date.min(),
                "end": sub.date.max(),
                "sessions": len(sub),
                "complete_nav_marks": int(sub.marked_nav.count()),
                "flow_free_daily_returns": int(sub.flow_free_return.count()),
                "flat_to_flat_trade_segments": int((lots.window == name).sum()),
            }
        )
    return result


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--private-input", type=Path, required=True)
    ap.add_argument("--output", type=Path, required=True)
    ap.add_argument("--cohorts", type=Path)
    args = ap.parse_args()
    args.output.write_text(
        json.dumps(coverage(args.private_input), indent=2, sort_keys=True) + "\n"
    )
    if args.cohorts:
        c = pd.read_csv(
            args.private_input / "shadow_cohorts.csv",
            usecols=["model", "status", "count", "mean_net_return_25bp"],
        )
        c.to_csv(args.cohorts, index=False, float_format="%.10g")
