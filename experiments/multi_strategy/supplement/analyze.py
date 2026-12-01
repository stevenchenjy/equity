"""Offline reference comparisons. Uses the main experiment's frozen test returns."""

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
FACTORS = ["Mkt-RF", "SMB", "HML", "RMW", "CMA", "Mom"]
CONTROL = ["spy", "qqq", "tqqq", "cash"]


def panel(path):
    frame = pd.read_csv(path, index_col="date", parse_dates=["date"])
    if frame.empty or frame.index.has_duplicates or not frame.index.is_monotonic_increasing:
        raise ValueError(f"Invalid time index in {path}")
    return frame


def load_reference():
    folder = HERE / "inputs"
    manifest = json.loads((folder / "manifest.json").read_text())
    frames = []
    for name in ["factors.csv.gz", "option_indices.csv.gz"]:
        path = folder / name
        if hashlib.sha256(path.read_bytes()).hexdigest() != manifest["files"][name]["sha256"]:
            raise ValueError(f"Reference snapshot hash mismatch: {name}")
        frame = panel(path)
        if not np.isfinite(frame).all().all() or len(frame) != manifest["files"][name]["rows"]:
            raise ValueError(f"Invalid reference observations in {name}")
        frames.append(frame)
    return frames


def factor_attribution(returns, factors, hac_lags=5):
    """Daily arithmetic attribution, with Newey–West covariance for the intercept."""
    aligned = factors.reindex(returns.index)
    if aligned.isna().any().any() or not np.isfinite(returns).all().all():
        raise ValueError("A required strategy or same-session factor return is missing")
    if len(aligned) < 30:
        raise ValueError("At least 30 same-session returns required for descriptive attribution")
    x = np.column_stack([np.ones(len(aligned)), aligned[FACTORS].values])
    y = returns.subtract(aligned["RF"], axis="index").values
    coefficients, _, rank, _ = np.linalg.lstsq(x, y, rcond=None)
    if rank != x.shape[1]:
        raise ValueError("Singular factor design")
    errors = y - np.einsum("ij,jk->ik", x, coefficients)
    inv = np.linalg.inv(np.einsum("ij,ik->jk", x, x))
    intercept_influence = np.einsum("ij,j->i", x, inv[:, 0])
    rows = []
    for i, name in enumerate(returns.columns):
        score = intercept_influence * errors[:, i]
        variance = np.sum(score ** 2)
        for lag in range(1, hac_lags + 1):
            variance += 2 * (1 - lag / (hac_lags + 1)) * np.sum(score[lag:] * score[:-lag])
        se = 252 * np.sqrt(max(0.0, variance * len(x) / (len(x) - rank)))
        alpha = 252 * coefficients[0, i]
        total_ss = ((y[:, i] - y[:, i].mean()) ** 2).sum()
        row = {
            "strategy": name, "start": str(aligned.index[0].date()), "end": str(aligned.index[-1].date()),
            "sessions": len(x), "alpha_arithmetic_ann": alpha, "alpha_hac_se_ann": se,
            "alpha_lo95": alpha - 1.96 * se, "alpha_hi95": alpha + 1.96 * se, "hac_lags": hac_lags,
            "r_squared": 1.0 - (errors[:, i] ** 2).sum() / total_ss if total_ss > 0 else np.nan,
            "annual_mean_excess": 252 * y[:, i].mean(),
        }
        for j, factor in enumerate(FACTORS, 1):
            row[f"beta_{factor}"] = coefficients[j, i]
            row[f"mean_contribution_ann_{factor}"] = 252 * coefficients[j, i] * aligned[factor].mean()
        rows.append(row)
    return pd.DataFrame(rows)


def matched_levels(levels, references, start, end, label):
    """Keep actual wealth at the common endpoints, including P&L on missing index dates."""
    levels = levels.loc[start:end]
    if len(levels) < 2 or levels.isna().any().any() or (levels <= 0).any().any():
        raise ValueError(f"Incomplete comparator wealth in {label}")
    common = levels.index.intersection(references.index)
    if len(common) < 2 or common[0] != levels.index[0] or common[-1] != levels.index[-1]:
        raise ValueError(f"Missing start/end marks for {label}")
    missing = levels.index.difference(common)
    matched = levels.loc[common].join(references.loc[common])
    wealth = matched / matched.iloc[0]
    drawdown = wealth / wealth.cummax() - 1
    years = (common[-1] - common[0]).days / 365.2425
    rows = []
    for name in wealth:
        rows.append({"period": label, "series": name, "start_close": str(common[0].date()),
                     "end_close": str(common[-1].date()), "common_closes": len(common),
                     "omitted_index_dates": "|".join(missing.strftime("%Y-%m-%d")),
                     "total_return": wealth[name].iloc[-1] - 1,
                     "cagr": wealth[name].iloc[-1] ** (1 / years) - 1,
                     "max_drawdown_common_closes": drawdown[name].min()})
    return rows


def main(returns_path, prices_path, out):
    factors, indices = load_reference()
    returns = panel(returns_path)
    if not set(CONTROL).issubset(returns.columns):
        raise ValueError("Missing test controls")
    out.mkdir(parents=True, exist_ok=True)
    attribution = factor_attribution(returns, factors)
    # Rebase at the first common close. Each benchmark is already held, and any
    # P&L on an unpublished interior Cboe date still changes the next wealth mark.
    wealth = returns[CONTROL].add(1).cumprod()
    rows = matched_levels(wealth, indices, wealth.index[0], wealth.index[-1], "test_first_to_last_close")
    windows = [("covid_selloff", "2020-02-19", "2020-03-23"),
               ("calendar_2022", "2021-12-31", "2022-12-30")]
    for label, start, end in windows:
        if pd.Timestamp(start) in wealth.index and pd.Timestamp(end) in wealth.index:
            rows += matched_levels(wealth, indices, start, end, label)
    # Independent historical reference window. TQQQ had yet to launch in 2008.
    prices = panel(prices_path)
    if pd.Timestamp("2007-12-31") in prices.index and pd.Timestamp("2008-12-31") in prices.index:
        rows += matched_levels(prices[["SPY", "QQQ"]], indices, "2007-12-31", "2008-12-31",
                               "calendar_2008_prelaunch_PPUT")
    attribution.to_csv(out / "factor_attribution.csv", index=False, float_format="%.10g")
    pd.DataFrame(rows).to_csv(out / "option_index_comparison.csv", index=False, float_format="%.10g")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--returns", type=Path, default=HERE.parent / "results/test/returns.csv.gz")
    parser.add_argument("--prices", type=Path, default=HERE.parent / "data/prices.csv.gz")
    parser.add_argument("--output", type=Path, default=HERE / "results")
    args = parser.parse_args()
    main(args.returns, args.prices, args.output)
