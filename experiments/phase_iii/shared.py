"""Shared paths, observed panel readers and retrospective selection diagnostics."""

from itertools import combinations
import json
from pathlib import Path
from statistics import NormalDist
import sys

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
PHASE2 = HERE.parent / "phase_ii"
PHASE1 = HERE.parent / "multi_strategy"
sys.path.insert(0, str(PHASE2))
from core import (
    CFG,
    Market,
    metrics,
    references,
    return_panel,
    save,
    settings,
    simulate,
)
from signals_ii import build_signals
from strategies import targets_for_period

__all__ = [
    "CFG",
    "HERE",
    "PHASE1",
    "PHASE2",
    "PROTOCOL",
    "SCALE",
    "Market",
    "block_test",
    "build_signals",
    "fit_factors",
    "metrics",
    "read_dates",
    "references",
    "return_panel",
    "save",
    "selection_risk",
    "settings",
    "simulate",
    "targets_for_period",
]

PROTOCOL = json.loads((HERE / "protocol.json").read_text())
LOCK = json.loads((PHASE2 / "results/locked.json").read_text())
SCALE = LOCK["nested_choices"]["2026"]["nasdaq_window"]["scale"]


def read_dates(path):
    return pd.read_csv(path, index_col="date", parse_dates=True)


def block_test(differences, block, draws=3000):
    """Paired mean-return tests with circular blocks, centered max-t and pointwise intervals."""
    from analytics import uncertainty

    diffs = differences.copy()
    if diffs.isna().any().any() or len(diffs) <= block:
        raise ValueError("incomplete or insufficient observations")
    diffs["spy"] = 0.0
    result = uncertainty(
        diffs,
        list(differences),
        {"block_sessions": block, "draws": draws, "seed": 3120126},
    )
    return result.rename(
        columns={"ann_arithmetic_excess_spy": "ann_arithmetic_difference"}
    )


def selection_risk(differences, blocks=8, additional_counts=(52,)):
    """Bailey–López de Prado daily DSR and CSCV PBO, measured on a declared common comparator."""
    columns = differences.columns
    values = differences.to_numpy()
    if not np.isfinite(values).all() or len(values) < blocks * 3 or len(columns) < 2:
        raise ValueError("invalid family for selection diagnostics")
    means = values.mean(axis=0)
    sd = values.std(axis=0, ddof=1)
    if np.any(sd <= 1e-12):
        raise ValueError("constant candidate cannot be ranked")
    sr = means / sd
    normal = NormalDist()
    dispersion = sr.std(ddof=1)
    n = len(values)
    rows = []
    for count in (len(columns), *additional_counts):
        euler = np.euler_gamma
        null = dispersion * (
            (1 - euler) * normal.inv_cdf(1 - 1 / count)
            + euler * normal.inv_cdf(1 - 1 / (count * np.e))
        )
        for i, k in enumerate(columns):
            skew = differences[k].skew()
            kurt = differences[k].kurt() + 3
            var = 1 - skew * sr[i] + (kurt - 1) * sr[i] ** 2 / 4
            dsr = (
                normal.cdf((sr[i] - null) * np.sqrt(n - 1) / np.sqrt(var))
                if var > 0
                else np.nan
            )
            rows.append(
                dict(
                    strategy=k,
                    sessions=n,
                    assumed_trials=count,
                    daily_sharpe=sr[i],
                    expected_max_null_daily_sharpe=null,
                    skew=skew,
                    pearson_kurtosis=kurt,
                    dsr=dsr,
                )
            )
    # Eight contiguous, near-equal blocks. If multiple rules tie for the top training rank,
    # average their OOS failure indicators so the ordering of IDs cannot break a tie.
    segments = np.array_split(np.arange(n), blocks)
    outcomes = []
    for picked in combinations(range(blocks), blocks // 2):
        train = values[np.concatenate([segments[b] for b in picked])]
        test = values[
            np.concatenate([segments[b] for b in range(blocks) if b not in picked])
        ]
        train_sr = train.mean(0) / train.std(0, ddof=1)
        test_sr = pd.Series(test.mean(0) / test.std(0, ddof=1), index=columns)
        winners = columns[np.isclose(train_sr, train_sr.max(), rtol=1e-12, atol=1e-14)]
        ranks = test_sr.rank(method="average").loc[winners] / (len(columns) + 1)
        outcomes.append(
            dict(
                training_blocks=",".join(map(str, picked)),
                winners="|".join(winners),
                mean_test_rank_fraction=ranks.mean(),
                failure_fraction=(ranks <= 0.5).mean(),
            )
        )
    splits = pd.DataFrame(outcomes)
    return pd.DataFrame(rows), splits


def factors():
    prior = read_dates(PHASE1 / "supplement/inputs/factors.csv.gz")
    later = read_dates(PHASE2 / "equities/reserved/data/factors.csv.gz")
    return pd.concat([prior, later], verify_integrity=True)


def fit_factors(returns):
    # Only common observations enter a factor regression. The regression prints its true end.
    sys.path.insert(0, str(PHASE1 / "supplement"))
    from analyze import factor_attribution

    f = factors()
    dates = returns.index.intersection(f.index)
    return factor_attribution(returns.loc[dates], f.loc[dates], hac_lags=5)
