"""Rebuild reports in an empty directory from checksum-verified data without a broker connection."""

import argparse
import hashlib
import json
import tempfile
from pathlib import Path
import numpy as np
import pandas as pd
from paths import BASE, CACHE, HERE, OLD, OUT, WIDE, csv, dump, sha
from experiments.earnings_alpha import competition, diagnostics, leaderboards, routes


def fingerprints():
    roots = [CACHE, OLD / "1d", OLD / "5m"]
    inputs = [p for root in roots for p in root.rglob("*") if p.is_file()]
    inputs += [
        WIDE / n
        for n in (
            "coverage.csv",
            "shortlists.csv.gz",
            "signals.csv.gz",
            "intraday.csv.gz",
        )
    ]
    inputs += [
        BASE / "event-aware-20261203/results" / n
        for n in ("leaderboard.csv", "trades.csv")
    ]
    return {str(p.relative_to(BASE)): sha(p) for p in sorted(inputs)}


def bounds(root):
    p = pd.read_csv(root / "forecasts.csv.gz")
    rows = []
    for (h, side), g in p.dropna(subset=["actual"]).groupby(["hold", "side"]):
        w = (g.actual > 0).astype(float)
        g = g.assign(
            error=g["mean"] - g.actual,
            prob_error=g.prob - w,
            brier_change=(g.prob - w) ** 2 - (g.prob_raw - w) ** 2,
            prior_difference=(g.prob - w) ** 2 - (g.base_win - w) ** 2,
            tail_error=(g.actual < g.downside).astype(float) - 0.05,
            n=1,
        )
        cols = ["error", "prob_error", "brier_change", "prior_difference", "tail_error"]
        daily = g.groupby("i")[cols + ["n"]].sum()
        days = np.arange(g.i.min(), g.i.max() + 1)
        a = daily.reindex(days, fill_value=0).to_numpy()
        rng = np.random.default_rng(3046)
        n = len(days)
        dist = []
        for _ in range(999):
            ix = (rng.integers(n, size=(int(np.ceil(n / 20)), 1)) + np.arange(20)) % n
            sums = a[ix.ravel()[:n]].sum(axis=0)
            dist.append(sums[:-1] / sums[-1])
        for j, k in enumerate(cols):
            low, high = np.quantile(np.asarray(dist)[:, j], [0.025, 0.975])
            rows.append(
                dict(
                    hold=h,
                    side=side,
                    metric=k,
                    mean=g[k].mean(),
                    lower95=low,
                    upper95=high,
                )
            )
    csv(root / "calibration_intervals.csv", pd.DataFrame(rows))
    from model import bars

    last = bars("SPY").index.get_loc("2026-11-30")
    p["right_censored"] = p.end > last
    p["missing_mature"] = p.actual.isna() & ~p.right_censored
    csv(
        root / "outcome_coverage.csv",
        p.groupby(["year", "hold", "side"], as_index=False).agg(
            forecasts=("idx", "size"),
            priced=("actual", "count"),
            right_censored=("right_censored", "sum"),
            missing_mature=("missing_mature", "sum"),
        ),
    )


def check(root):
    leaderboard = pd.read_csv(root / "leaderboard.csv")
    trades = pd.read_csv(root / "trade_ledger.csv.gz")
    f = pd.read_csv(CACHE / "panel.csv.gz")
    if f.duplicated(["accession", "symbol"]).any():
        raise ValueError("duplicate signal identity")
    avail = pd.to_datetime(f.available, utc=True)
    if not (
        (pd.to_datetime(f.accepted, utc=True) <= avail)
        & (
            avail
            < pd.to_datetime(f.entry + " 09:30").dt.tz_localize("America/New_York")
        )
    ).all():
        raise ValueError("information clock crossed entry")
    known = trades[trades.signal_id != "passive_start"].merge(
        f[["accession", "symbol", "entry"]],
        left_on=["signal_id", "symbol"],
        right_on=["accession", "symbol"],
        validate="many_to_one",
        suffixes=("_fill", "_signal"),
    )
    if not (
        len(known) == (trades.signal_id != "passive_start").sum()
        and (known.entry_fill == known.entry_signal).all()
    ):
        raise ValueError("untraceable simulated entry")
    for x in leaderboard.itertuples():
        tr = trades[(trades.strategy == x.strategy) & (trades["mode"] == x.mode)]
        if len(tr) != x.trades or abs(tr.net.sum() - x.net) > 1e-5:
            raise ValueError("trade ledger failed " + str((x.strategy, x.mode)))
    intra = pd.read_csv(root / "intraday_ledger.csv")
    if not (
        (
            pd.to_datetime(intra.accepted, utc=True)
            < pd.to_datetime(intra.decision, utc=True)
        )
        & (
            pd.to_datetime(intra.decision, utc=True)
            < pd.to_datetime(intra.entry, utc=True)
        )
        & (intra.first_watch < intra.day)
    ).all():
        raise ValueError("intraday ordering")
    consensus = (
        pd.read_csv(CACHE / "consensus.csv.gz")
        .dropna(subset=["vintage_eps_surprise"])
        .merge(
            f[["accession", "symbol", "accepted"]],
            on=["accession", "symbol"],
            validate="one_to_one",
        )
    )
    if not (
        pd.to_datetime(consensus["at"], utc=True)
        < pd.to_datetime(consensus.accepted, utc=True)
    ).all():
        raise ValueError("post-release estimate")
    daily = pd.read_csv(root / "profitability_leaderboard.csv")
    intratrades = pd.read_csv(root / "intraday_portfolio_ledger.csv")
    for r in daily[
        daily.scope == "earnings intraday matched-price subset"
    ].itertuples():
        selected = intratrades[intratrades.strategy == r.strategy]
        if len(selected) != r.trades or abs(selected.net.sum() - r.net) > 1e-5:
            raise ValueError("intraday account failed reconciliation")
        if not set(zip(selected.accession, selected.symbol, selected.entry)).issubset(
            set(zip(intra.accession, intra.symbol, intra.entry))
        ):
            raise ValueError("intraday fill lacks signal")
    return len(trades), len(known), len(intra)


def build(root):
    competition.main(root)
    diagnostics.main(root)
    routes.main(root)
    leaderboards.main(root)
    bounds(root)
    return check(root)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("action", choices=["seal", "replay"])
    mode = ap.parse_args().action
    manifest = HERE / "historical_hashes.json"
    raw = fingerprints()
    input_digest = hashlib.sha256(json.dumps(raw, sort_keys=True).encode()).hexdigest()
    if mode == "seal":
        bounds(OUT)
        check(OUT)
        files = {p.name: sha(p) for p in OUT.iterdir() if p.suffix in {".csv", ".gz"}}
        dump(OUT.parent / "input_hashes.json", raw)
        dump(manifest, dict(inputs=input_digest, files=files))
    else:
        sealed = json.loads(manifest.read_text())
        if input_digest != sealed["inputs"]:
            raise ValueError("research input manifest changed")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            counts = build(root)
            if {p.name: sha(p) for p in root.iterdir()} != sealed["files"]:
                raise ValueError("replayed result fingerprints differ")
            if any(sha(OUT / n) != v for n, v in sealed["files"].items()):
                raise ValueError("published research file changed")
        print(
            f"Verified {len(raw)} input hashes. Rebuilt {len(sealed['files'])} files. Reconciled {counts[0]} portfolio trades, {counts[1]} SEC-linked entries and {counts[2]} intraday ticket observations."
        )


if __name__ == "__main__":
    main()
