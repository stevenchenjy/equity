"""Emit a deterministic research-only gap-recovery watch from a sealed completed daily panel."""

import argparse
import hashlib
import json
from pathlib import Path
import pandas as pd


def scan(frame, roster, day, rule="gap_reverse"):
    day = pd.Timestamp(day)
    from market import THEMES

    thematic = rule == "relative_volume"
    valid_names = (
        set(roster["members"]) == set(THEMES)
        if thematic
        else len(set(roster["members"])) == 30
    )
    if (
        rule not in ("gap_reverse", "relative_volume")
        or roster["as_of"] != str(day.date())
        or not roster["source"]
        or not valid_names
    ):
        raise ValueError("A sourced 30-member as-of roster is required")
    names = sorted(set(roster["members"]))
    closed = pd.Timestamp(roster["session_close"])
    observed = pd.Timestamp(roster["observed_at"])
    if (
        closed.tzinfo is None
        or observed.tzinfo is None
        or closed.tz_convert("America/New_York").date() != day.date()
        or not closed <= observed <= pd.Timestamp.now(tz="UTC")
    ):
        raise ValueError("Invalid completion evidence")
    if day >= pd.Timestamp.now(tz="America/New_York").tz_localize(
        None
    ).normalize() + pd.Timedelta(days=1):
        raise ValueError("Future date")
    g = frame.copy()
    g["date"] = pd.to_datetime(g.date)
    g = g[g.date <= day].sort_values(["symbol", "date"])
    if g.duplicated(["symbol", "date"]).any():
        raise ValueError("Duplicate security/session")
    dates = sorted(g.date.unique())[-21:]
    if (
        len(dates) != 21
        or dates[-1] != day
        or [str(pd.Timestamp(d).date()) for d in dates] != roster["sessions"]
    ):
        raise ValueError("Missing completed session history")
    if (
        not g.loc[g.date.isin(dates) & g.symbol.isin(names)]
        .groupby("symbol")
        .size()
        .reindex(names)
        .eq(21)
        .all()
    ):
        raise ValueError("Incomplete dated roster coverage")
    import numpy as np

    fields = ["raw_close", "adjusted_open", "adjusted_close", "dollar_volume"] + (
        ["volume"] if thematic else []
    )
    h = g.loc[g.date.isin(dates) & g.symbol.isin(names)]
    if not np.isfinite(h[fields]).all().all() or not (h[fields] > 0).all().all():
        raise ValueError("Invalid prices or volumes")
    close = h.pivot(index="date", columns="symbol", values="adjusted_close")
    last = h[h.date == day].set_index("symbol")
    vol = close.pct_change(fill_method=None).tail(20).std()
    liquidity = (
        h.pivot(index="date", columns="symbol", values="dollar_volume")
        .tail(20)
        .median()
    )
    allow = vol[last.raw_close.ge(5) & liquidity.ge(1e7)].nlargest(10).index
    gap = last.adjusted_open / close.iloc[-2] - 1
    if thematic:
        volume = h.pivot(index="date", columns="symbol", values="volume")
        rel = volume.iloc[-1] / volume.iloc[:-1].median()
        score = rel[(rel > 2) & (close.iloc[-1] > close.iloc[-2])]
    else:
        score = (-gap)[gap.lt(-0.02) & last.adjusted_close.gt(last.adjusted_open)]
    score = (
        score.reindex(allow)
        .dropna()
        .sort_index()
        .sort_values(ascending=False, kind="stable")
    )
    return dict(
        session=str(day.date()),
        rule=rule,
        top_volatility=list(allow),
        candidate=score.index[0] if len(score) else None,
        expires="next regular opening observation",
        classification="research observation",
    )


def archived_panel(names, day):
    from market import bars

    ds = bars("SPY").loc[:day].tail(21).index
    f = pd.concat(
        [
            bars(s)
            .loc[ds]
            .rename(
                columns={
                    "open": "adjusted_open",
                    "close": "adjusted_close",
                    "dollar_vol": "dollar_volume",
                }
            )
            .assign(symbol=s, date=ds)
            for s in names
        ]
    )
    roster = dict(
        as_of=day,
        members=list(names),
        sessions=[str(d.date()) for d in ds],
        source="dated research roster and archived exchange sessions",
        session_close=str(pd.Timestamp(day + " 16:00", tz="America/New_York")),
        observed_at="2026-12-03T18:00:00-05:00",
    )
    return (
        f[
            [
                "date",
                "symbol",
                "raw_close",
                "adjusted_open",
                "adjusted_close",
                "dollar_volume",
                "volume",
            ]
        ],
        roster,
        day,
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--bars", required=True, type=Path)
    p.add_argument("--roster", required=True, type=Path)
    p.add_argument("--date", required=True)
    p.add_argument(
        "--rule", choices=["gap_reverse", "relative_volume"], default="gap_reverse"
    )
    a = p.parse_args()
    out = scan(pd.read_csv(a.bars), json.loads(a.roster.read_text()), a.date, a.rule)
    out["source_hashes"] = [
        hashlib.sha256(f.read_bytes()).hexdigest() for f in (a.bars, a.roster)
    ]
    print(json.dumps(out, indent=2))
