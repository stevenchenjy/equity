"""End-of-session signals. Targets are passed to the subsequent close auction."""
from __future__ import annotations

import numpy as np
import pandas as pd


def evaluate_signals(prices: pd.DataFrame, spec: dict) -> pd.DataFrame:
    """Return target weights on decision dates. Entirely missing rows mean hold."""
    symbols = spec["symbols"]
    p = prices.loc[:, symbols]
    result = pd.DataFrame(0.0, index=prices.index, columns=symbols)
    kind = spec["kind"]
    window = spec.get("lookback")
    first = symbols[0] if symbols else None

    if kind == "cash":
        return pd.DataFrame(0.0, index=prices.index, columns=["SPY"])
    if kind in {"hold", "fixed", "equal"}:
        result.loc[:, :] = spec.get("leverage", 1) / len(symbols)
    elif kind in {"trend", "inverse", "hedge"}:
        market = p["SPY"]
        moving = market.rolling(window).mean()
        up = market.gt(moving).astype(float).where(moving.notna())
        if kind == "hedge":
            result["QQQ"] = 1.0
            result["SPY"] = -0.5 * (1 - up)
        else:
            result["SPY"] = up
            if kind == "inverse":
                result["SH"] = 1 - up
    elif kind in {"momentum", "style_spread"}:
        scores = p.pct_change(window, fill_method=None)
        # Listed order is the deterministic tie breaker.
        ranks = scores.rank(axis=1, ascending=False, method="first")
        result = ranks.eq(1).astype(float)
        if kind == "style_spread":
            result = result - 0.5
        result.loc[scores.isna().any(axis=1)] = np.nan
    elif kind == "multi_trend":
        lookbacks = spec["windows"]
        signals = [p.div(p.shift(n)).sub(1) for n in lookbacks]
        result = sum(s.gt(0).astype(float).where(s.notna()) for s in signals)
        result /= len(symbols) * len(lookbacks)
    elif kind in {"inverse_vol", "blend", "vol"}:
        vol_window = 63 if kind == "blend" else window
        vols = p.pct_change(fill_method=None).rolling(vol_window).std() * np.sqrt(252)
        vols = vols.where(vols > 0)
        if kind == "vol":
            result = (spec["target_vol"] / vols).clip(upper=spec["cap"])
        else:
            inv = 1 / vols
            result = inv.div(inv.sum(axis=1), axis=0)
            if kind == "blend":
                fraction = spec["trend_share"]
                avg = p["SPY"].rolling(window).mean()
                trend = (p["SPY"] > avg).astype(float).where(avg.notna())
                result *= 1 - fraction
                result["SPY"] += fraction * trend
    elif kind == "drawdown":
        peak = p[first].rolling(window).max()
        dd = 1 - p[first] / peak
        result[first] = np.where(dd >= spec["threshold"], spec["fraction"], 1.0)
        result[first] = result[first].where(dd.notna())
    elif kind == "reversion":
        diff = p[first].diff()
        gain = diff.clip(lower=0).rolling(window).sum()
        loss = -diff.clip(upper=0).rolling(window).sum()
        rsi = 100 * gain / (gain + loss)
        position = pd.Series(np.nan, index=p.index)
        position.loc[rsi < spec["entry"]] = 1.0
        position.loc[rsi > spec["exit"]] = 0.0
        result[first] = position.ffill().fillna(0.0).where(gain.notna())
    elif kind == "pairs":
        # Dollar-neutral relative-value hypothesis. Zero spread crossing closes the bet.
        spread = np.log(p[symbols[0]] / p[symbols[1]])
        roll = spread.rolling(window)
        z = (spread - roll.mean()) / roll.std()
        pos = 0.0
        states = []
        for score in z:
            if score >= spec["entry_z"]:
                pos = -0.5
            elif score <= -spec["entry_z"]:
                pos = 0.5
            elif pos * score >= 0:
                pos = 0.0
            states.append(pos if pd.notna(score) else np.nan)
        result[symbols[0]] = states
        result[symbols[1]] = -result[symbols[0]]
    else:
        raise ValueError(f"unknown strategy kind {kind}")

    result.loc[p.isna().any(axis=1) | result.isna().any(axis=1)] = np.nan
    frequency = spec.get("frequency", "daily")
    if frequency != "daily":
        freq = {"month": "M", "week": "W-FRI"}[frequency]
        period = p.index.to_series().dt.to_period(freq)
        result.loc[period.eq(period.shift())] = np.nan
    return result


def targets_for_period(signals, spec, index):
    """Initialize from the most recent complete scheduled decision, then honor its clock."""
    before = signals.loc[:index[0]].dropna()
    if before.empty:
        raise ValueError(f"No complete signal by anchor {index[0]} for {spec}")
    result = signals.reindex(index).copy()
    result.iloc[0] = before.iloc[-1]
    if spec["kind"] in {"hold", "cash"}:
        result.iloc[1:] = np.nan
    return result
