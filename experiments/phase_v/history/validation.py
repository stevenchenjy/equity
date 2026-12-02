"""Independent price comparison and a same-origin, descriptive disposition contrast."""

import numpy as np
import pandas as pd


def compare_prices(close, bulk):
    common = close.columns.intersection(bulk.columns)
    a = close[common].pct_change(fill_method=None)
    b = bulk[common].pct_change(fill_method=None)
    delta = (a - b).stack().abs()
    return {
        "paired_split_price_daily_returns": len(delta),
        "distinct_matched_symbols": int(delta.index.get_level_values(1).nunique()),
        "median_absolute_gap_bps": float(delta.median() * 10000),
        "p99_absolute_gap_bps": float(delta.quantile(0.99) * 10000),
        "over_100_bps": int(sum(delta > 0.01)),
        "over_500_bps": int(sum(delta > 0.05)),
    }


def same_date(case):
    a = case[case.source.eq("research_assessment")].dropna(subset=["active"])
    grouped = a.groupby(["horizon", "origin", "action"]).active.mean().unstack()
    out = []
    for h in [1, 5, 10, 20, 60, 126]:
        by = grouped.xs(h) if h in grouped.index.levels[0] else pd.DataFrame()
        for label in ["rejected", "economics_failed", "unresolved", "reopen"]:
            both = by.reindex(columns=["supported", label]).dropna()
            out.append(
                {
                    "horizon": h,
                    "comparison": label,
                    "paired_origin_dates": len(both),
                    "supported_minus_comparator": (both.supported - both[label]).mean()
                    if len(both)
                    else np.nan,
                }
            )
    return pd.DataFrame(out)
