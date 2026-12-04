"""Deterministic close and completed-five-minute-bar signal generation."""

from itertools import combinations
from filings import extract
import numpy as np
import pandas as pd
from market import DOW, NAMES, THEMES, BENCH, PRODUCTS, END, members, bars

HOLDS = {
    "breakout": 5,
    "relative_volume": 3,
    "gap_continue": 3,
    "gap_reverse": 3,
    "atr_break": 5,
    "momentum": 10,
    "residual": 10,
    "long_short": 5,
    "earnings": 5,
    "deterioration_short": 10,
    "stat_reversal": 2,
    "sector_pair": 5,
    "opening_range": 1,
    "vwap_recovery": 1,
}
SHORT = {"long_short", "deterioration_short", "sector_pair"}
INTRA = {"opening_range", "vwap_recovery"}


def panel():
    stocks = {s: bars(s) for s in NAMES + THEMES + BENCH + PRODUCTS}
    index = stocks["SPY"].index
    market = stocks["SPY"].close.pct_change(fill_method=None)
    sec = pd.read_csv(DOW / "quarterly.csv.gz", parse_dates=["end", "filed"])
    releases = extract()
    features = []
    for s in NAMES + THEMES:
        f = stocks[s].reindex(index).copy()
        c = f.close
        prev = c.shift()
        ret = c.pct_change(fill_method=None)
        beta = ret.rolling(60).cov(market) / market.rolling(60).var()
        resid = ret - beta.shift() * market
        tr = pd.concat(
            [f.high - f.low, (f.high - prev).abs(), (f.low - prev).abs()], axis=1
        ).max(axis=1)
        atr = tr.rolling(20).mean()
        strength = f.volume / f.volume.shift().rolling(20).median()
        f["vol"] = ret.rolling(20).std()
        f["liquidity"] = f.dollar_vol.rolling(20).median()
        f["atr_pct"] = atr / c
        f["beta"] = beta
        f["rvol"] = strength
        f["gap"] = f.open / prev - 1
        f["move"] = ret
        f["breakout"] = c / c.shift().rolling(20).max() - 1
        f["relative_volume"] = strength.where((strength > 2) & (ret > 0))
        oc = c / f.open - 1
        f["gap_continue"] = f.gap.where((f.gap > 0.02) & (oc > 0))
        f["gap_reverse"] = -f.gap.where((f.gap < -0.02) & (oc > 0))
        f["atr_break"] = ((c - prev) / atr.shift()).where(
            (c - prev) > 1.5 * atr.shift()
        )
        f["momentum"] = c / c.shift(10) - 1
        f["residual"] = resid.rolling(10).sum()
        z = resid / resid.shift().rolling(20).std()
        f["stat_reversal"] = -z.where(z < -2)
        f["earnings"] = np.nan
        for a in releases.loc[releases.symbol == s, "accepted_8k"].dropna().unique():
            t = (
                pd.Timestamp(a)
                .tz_convert("America/New_York")
                .tz_localize(None)
                .normalize()
            )
            i = index.searchsorted(t, side="right")
            if i < len(index) and ret.iloc[i] > 0 and strength.iloc[i] > 1:
                f.loc[index[i], "earnings"] = ret.iloc[i] * strength.iloc[i]
        data = sec[sec.symbol == s].sort_values("filed")
        f["deterioration_short"] = np.nan
        for row in data.itertuples():
            prevq = data[
                (data.filed < row.filed)
                & ((row.end - data.end).dt.days.between(350, 380))
            ]
            if prevq.empty or row.Assets <= 0:
                continue
            last = prevq.iloc[-1]
            ch = row.NetIncomeLoss / row.Assets - last.NetIncomeLoss / last.Assets
            # File dates without acceptance times become observable the following session.
            i = index.searchsorted(row.filed, side="right")
            if i < len(index) and ch < 0:
                f.iloc[i, f.columns.get_loc("deterioration_short")] = -ch
        features.append(f.assign(symbol=s, date=index))
    return stocks, pd.concat(features, ignore_index=True)


def daily_signals(stocks, features, thematic=False):
    out = []
    eligible = {}
    for day, fr in features.groupby("date", sort=True):
        if day < pd.Timestamp("2023-01-01" if thematic else "2021-01-01"):
            continue
        groups = {s: "theme" for s in THEMES} if thematic else members(str(day.date()))
        f = (
            fr[fr.symbol.isin(groups) & fr.raw.ge(5) & fr.liquidity.ge(1e7)]
            .set_index("symbol")
            .sort_index()
        )
        f = f.nlargest(10, "vol")
        eligible[day] = list(f.index)
        if f.empty:
            continue
        for rule in sorted(HOLDS.keys() - INTRA - {"long_short", "sector_pair"}):
            col = (
                f[rule]
                .dropna()
                .sort_index()
                .sort_values(ascending=False, kind="stable")
            )
            if len(col) and col.iloc[0] > 0:
                out.append(
                    (
                        day,
                        rule,
                        col.index[0],
                        "" if rule != "deterioration_short" else "short",
                    )
                )
        m = f.momentum.dropna().sort_index().sort_values(ascending=False, kind="stable")
        if len(m) > 1 and m.iloc[0] > 0 > m.iloc[-1]:
            out.append((day, "long_short", m.index[0], m.index[-1]))
        if thematic:
            continue
        best = None
        for a, b in combinations(sorted(f.index), 2):
            if groups[a] != groups[b]:
                continue
            closes = pd.concat(
                [
                    stocks[a].close.loc[:day].tail(61),
                    stocks[b].close.loc[:day].tail(61),
                ],
                axis=1,
            ).dropna()
            if len(closes) < 61:
                continue
            rr = closes.pct_change().iloc[1:]
            if rr.iloc[:, 0].corr(rr.iloc[:, 1]) < 0.5:
                continue
            ratio = np.log(closes.iloc[:, 0] / closes.iloc[:, 1]).tail(20)
            z = (ratio.iloc[-1] - ratio.mean()) / ratio.std()
            if abs(z) > 1.5 and (best is None or abs(z) > best[0]):
                best = (abs(z), a if z < 0 else b, b if z < 0 else a)
        if best:
            out.append((day, "sector_pair", best[1], best[2]))
    return out, eligible


def intraday(stocks, eligible):
    """Day eligibility comes exclusively from yesterday; inspect only completed bars."""
    intra = {s: bars(s, "5m") for s in sorted(set(members(END)) | set(BENCH))}
    by = {s: {k: g for k, g in f.groupby(f.index.date)} for s, f in intra.items()}
    entries = {}
    failures = []
    dates = stocks["SPY"].index
    for date, spy in by["SPY"].items():
        day = pd.Timestamp(date)
        i = dates.get_loc(day)
        if i == 0:
            continue
        prior = eligible.get(dates[i - 1], [])
        last = "12:55" if str(date) == "2026-11-27" else "15:55"
        start = pd.Timestamp(str(date) + " 09:30", tz="America/New_York")
        end = pd.Timestamp(str(date) + " " + last, tz=start.tz)
        expected = pd.date_range(start, end, freq="5min")
        for s in prior:
            g = by.get(s, {}).get(date)
            if g is None:
                continue
            g = g.reindex(expected)
            typical = (g.high + g.low + g.close) / 3
            vwap = (typical * g.volume).cumsum() / g.volume.cumsum()
            # Missing observations break any later cumulative-volume or range signal.
            valid = g[["high", "low", "close", "volume"]].notna().all(axis=1).cummin()
            conds = {
                "opening_range": g.close > g.high.iloc[:6].max(),
                "vwap_recovery": (g.close.shift() < 0.99 * vwap.shift())
                & (g.close >= 0.99 * vwap),
            }
            for rule, cond in conds.items():
                hits = np.where((cond & valid).to_numpy())[0]
                hits = hits[(hits >= 6) & (hits < len(g) - 1)]
                if len(hits) == 0:
                    continue
                k = int(hits[0]) + 1
                if not np.isfinite(g.open.iloc[k]) or not g.volume.iloc[k] > 0:
                    failures.append((date, s, rule, "missing next bar"))
                    continue
                exit_mark = g.close.iloc[-1]
                if not np.isfinite(exit_mark):
                    failures.append(
                        (
                            date,
                            s,
                            rule,
                            "missing final five-minute bar; observed daily close used",
                        )
                    )
                    exit_mark = stocks[s].at[day, "raw_close"]
                spy_end = spy.close.get(end, np.nan)
                if not np.isfinite(spy_end):
                    spy_end = stocks["SPY"].at[day, "raw_close"]
                    failures.append(
                        (date, "SPY", rule, "matched control used observed daily close")
                    )
                item = (
                    g.index[k],
                    prior.index(s),
                    s,
                    float(g.open.iloc[k]),
                    float(exit_mark),
                    float(spy.open.get(g.index[k], np.nan)),
                    float(spy_end),
                )
                if (day, rule) not in entries or item[:2] < entries[day, rule][:2]:
                    entries[day, rule] = item
    return entries, failures, intra
