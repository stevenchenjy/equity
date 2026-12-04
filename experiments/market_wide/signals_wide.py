"""Apply the registered technical definitions to a point-in-time market shortlist."""

import sys
from functools import lru_cache
from itertools import combinations
import numpy as np
import pandas as pd
from common import HERE, OUT
from prices import bars

sys.path.insert(0, str(HERE.parent / "active_stocks"))
from signals import HOLDS as ORIGINAL_HOLDS, SHORT, INTRA

HOLDS = {**ORIGINAL_HOLDS, "momentum_63": 63}
from filings import extract
from market import DOW


def dump(frame, name):
    compress = {"method": "gzip", "mtime": 0} if name.endswith(".gz") else None
    frame.to_csv(OUT / name, index=False, compression=compress, float_format="%.10g")


@lru_cache(maxsize=512)
def frame(s):
    return bars(s)


def features(short):
    m = frame("SPY")
    index = m.index
    market = m.close.pct_change(fill_method=None)
    marketvar = market.rolling(60).var()
    releases = extract()
    fundamentals = pd.read_csv(DOW / "quarterly.csv.gz", parse_dates=["end", "filed"])
    out = []
    for s, rows in short.groupby("symbol", sort=True):
        f = frame(s)
        x = rows.set_index("price_day").copy()
        x["bar_match"] = False
        x["relative_volume"] = x.rvol.where((x.rvol > 2) & (x.move > 0))
        if f.empty:
            out.append(x.reset_index())
            continue
        f = f.reindex(index)
        # Raw-price agreement limits accidental symbol reuse and split-unit errors.
        match = (f.raw_close.reindex(x.index) / x.raw - 1).abs() < 0.012
        x["bar_match"] = match
        c = f.close
        ret = c.pct_change(fill_method=None)
        prev = c.shift()
        beta = ret.rolling(60).cov(market) / marketvar
        res = ret - beta.shift() * market
        tr = pd.concat(
            [f.high - f.low, (f.high - prev).abs(), (f.low - prev).abs()], axis=1
        ).max(axis=1)
        atr = tr.rolling(20).mean()
        gap = f.open / prev - 1
        oc = c / f.open - 1
        z = res / res.shift().rolling(20).std()
        cols = dict(
            momentum=c / c.shift(10) - 1,
            breakout=c / c.shift().rolling(20).max() - 1,
            atr_break=((c - prev) / atr.shift()).where(c - prev > 1.5 * atr.shift()),
            residual=res.rolling(10).sum(),
            gap_continue=gap.where((gap > 0.02) & (oc > 0)),
            gap_reverse=-gap.where((gap < -0.02) & (oc > 0)),
            stat_reversal=-z.where(z < -2),
            atr_pct=atr / c,
            gap=gap,
            acceleration=ret.rolling(5).mean() - ret.shift(5).rolling(5).mean(),
        )
        for col, ser in cols.items():
            x[col] = ser.reindex(x.index).where(match)
        x["earnings"] = np.nan
        x["deterioration_short"] = np.nan
        for a in releases.loc[releases.symbol == s, "accepted_8k"]:
            t = (
                pd.Timestamp(a)
                .tz_convert("America/New_York")
                .tz_localize(None)
                .normalize()
            )
            pos = index.searchsorted(t, side="right")
            if (
                pos < len(index)
                and (day := index[pos]) in x.index
                and x.at[day, "move"] > 0
                and x.at[day, "rvol"] > 1
                and match.at[day]
            ):
                x.at[day, "earnings"] = x.at[day, "move"] * x.at[day, "rvol"]
        fs = fundamentals[fundamentals.symbol == s].sort_values("filed")
        for row in fs.itertuples():
            old = fs[
                (fs.filed < row.filed) & ((row.end - fs.end).dt.days.between(350, 380))
            ]
            if old.empty or row.Assets <= 0:
                continue
            prevq = old.iloc[-1]
            diff = prevq.NetIncomeLoss / prevq.Assets - row.NetIncomeLoss / row.Assets
            pos = index.searchsorted(row.filed, side="right")
            if (
                diff > 0
                and pos < len(index)
                and index[pos] in x.index
                and match.at[index[pos]]
            ):
                x.at[index[pos], "deterioration_short"] = diff
        out.append(x.reset_index())
    return pd.concat(out, ignore_index=True)


def rank(f):
    out = []
    idx = frame("SPY").index
    symbols = f.loc[f.bar_match, "symbol"].unique()
    closes = {s: frame(s).close.reindex(idx).to_numpy() for s in symbols}
    for day, g in f.groupby("day", sort=True):
        g = g.sort_values("symbol")
        i = idx.get_loc(g.price_day.iloc[0])

        def add(rule, row, second="", score=None):
            out.append(
                dict(
                    day=day,
                    rule=rule,
                    symbol=row.symbol,
                    second=second,
                    sector=row.sector,
                    vol=row.vol,
                    liquidity=row.liquidity,
                    score=score if score is not None else getattr(row, rule),
                    raw=row.raw,
                    bar_match=row.bar_match,
                )
            )

        for rule in sorted(
            set(ORIGINAL_HOLDS) - SHORT - INTRA | {"deterioration_short"}
        ):
            q = g[g[rule] > 0].sort_values(rule, ascending=False, kind="stable")
            for row in q.head(3).itertuples():
                add(rule, row, "short" if rule == "deterioration_short" else "")
        mom = g.dropna(subset=["momentum"]).sort_values(
            "momentum", ascending=False, kind="stable"
        )
        if len(mom) > 1 and mom.iloc[0].momentum > 0 > mom.iloc[-1].momentum:
            add(
                "long_short",
                mom.iloc[0],
                mom.iloc[-1].symbol,
                mom.iloc[0].momentum - mom.iloc[-1].momentum,
            )
        best = None
        for sector, v in g[g.bar_match & (g.sector != "Unknown")].groupby("sector"):
            if len(v) < 2 or i < 60:
                continue
            syms = list(v.symbol)
            cs = np.array([closes[s][i - 60 : i + 1] for s in syms])
            with np.errstate(invalid="ignore", divide="ignore"):
                rr = cs[:, 1:] / cs[:, :-1] - 1
                corr = np.corrcoef(rr)
                logs = np.log(cs[:, -20:])
            for a, b in combinations(range(len(syms)), 2):
                if not corr[a, b] >= 0.5:
                    continue
                ratio = logs[a] - logs[b]
                std = ratio.std(ddof=1)
                if not std > 0:
                    continue
                z = (ratio[-1] - ratio.mean()) / std
                if abs(z) > 1.5 and (best is None or abs(z) > best[0]):
                    best = abs(z), syms[a if z < 0 else b], syms[b if z < 0 else a]
        if best:
            add("sector_pair", g[g.symbol == best[1]].iloc[0], best[2], best[0])
    data = pd.DataFrame(out)
    data = pd.concat(
        [data, data[data.rule == "momentum"].assign(rule="momentum_63")],
        ignore_index=True,
    )
    data["rank"] = data.groupby(["day", "rule"]).cumcount() + 1
    return data


def intraday(short):
    index = frame("SPY").index
    group = {
        s: {d: g for d, g in bars(s, "5m").groupby(lambda t: t.date())}
        for s in short.loc[short.day >= "2026-10-08", "symbol"].unique()
        if not bars(s, "5m").empty
    }
    found = []
    counts = {}
    for day, g in short[short.day >= "2026-10-08"].groupby("day"):
        i = index.get_loc(day) + 1
        if i >= len(index):
            continue
        date = index[i].date()
        end = "12:55" if str(date) == "2026-11-27" else "15:55"
        ts = pd.date_range(
            str(date) + " 09:30",
            str(date) + " " + end,
            tz="America/New_York",
            freq="5min",
        )
        for row in g.itertuples():
            b = group.get(row.symbol, {}).get(date)
            counts["candidates"] = counts.get("candidates", 0) + 1
            if b is None:
                continue
            b = b.reindex(ts)
            valid = b[["open", "high", "low", "close", "volume"]].notna().all(axis=1)
            counts["complete"] = counts.get("complete", 0) + int(valid.all())
            daily = frame(row.symbol)
            if (
                daily.empty
                or row.price_day not in daily.index
                or abs(daily.at[row.price_day, "raw_close"] / row.raw - 1) >= 0.012
            ):
                continue
            vw = (
                (b.high + b.low + b.close) / 3 * b.volume
            ).cumsum() / b.volume.cumsum()
            for rule, cond in [
                ("opening_range", b.close > b.high.iloc[:6].max()),
                (
                    "vwap_recovery",
                    (b.close.shift() < 0.99 * vw.shift()) & (b.close >= 0.99 * vw),
                ),
            ]:
                hits = np.flatnonzero((cond & valid.cummin()).to_numpy())
                hits = hits[(hits >= 6) & (hits < len(b) - 1)]
                if len(hits):
                    k = hits[0] + 1
                    if not np.isfinite(b.open.iloc[k]) or not b.volume.iloc[k] > 0:
                        continue
                    found.append(
                        dict(
                            day=day,
                            entry_day=index[i],
                            rule=rule,
                            symbol=row.symbol,
                            second="",
                            sector=row.sector,
                            vol=row.vol,
                            liquidity=row.liquidity,
                            score=1,
                            raw=row.raw,
                            bar_match=True,
                            entry_time=ts[k],
                            entry=b.open.iloc[k],
                            exit=b.close.iloc[-1]
                            if np.isfinite(b.close.iloc[-1])
                            else daily.raw_close.get(index[i], np.nan),
                        )
                    )
    df = pd.DataFrame(found)
    if len(df):
        df = df.sort_values(["day", "rule", "entry_time", "symbol"])
        df["rank"] = df.groupby(["day", "rule"]).cumcount() + 1
    from common import write_json

    write_json(OUT / "intraday_coverage.json", counts)
    return df


if __name__ == "__main__":
    short = pd.read_csv(OUT / "shortlists.csv.gz", parse_dates=["day", "price_day"])
    f = features(short)
    dump(f, "features.csv.gz")
    dump(rank(f), "signals.csv.gz")
    dump(intraday(short), "intraday.csv.gz")
