"""Replay immutable market-wide observations. Run as a standalone script."""

import argparse
from collections import Counter, defaultdict
from dataclasses import replace
from datetime import timedelta
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from classifier import classify, scores, cell_key, moment

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "market_wide"))
import replay as old
from common import OUT
from signals_wide import HOLDS, SHORT, INTRA
from engine import cost, quantity


def csv(root, name, rows):
    pd.DataFrame(rows).to_csv(root / (name + ".csv"), index=False, float_format="%.11g")


def save(path, x):
    path.write_text(json.dumps(x, indent=2, sort_keys=True, allow_nan=False) + "\n")


def categories(tape):
    events = defaultdict(list)
    for v in pd.read_csv(OUT / "public_filings.csv.gz").itertuples():
        if v.kind == "earnings":
            events[v.symbol].append(
                dict(
                    kind="earnings_release", accepted=v.accepted, source="SEC:" + v.acc
                )
            )
    sector = (
        pd.read_csv(OUT / "sector_context.csv.gz")
        .set_index(["published_day", "sector"])
        .mean_return.to_dict()
    )
    accepted = pd.read_csv(OUT / "coverage.csv").set_index("day").published.to_dict()
    deals = {
        s: (a, tape.actions.get(s, ["2024-11-14"])[0])
        for s, a, _, _ in json.loads((HERE / "deals.json").read_text())
    }
    out = {}
    for v in pd.read_csv(OUT / "features_enriched.csv.gz").to_dict("records"):
        at = moment(accepted[v["day"]])
        v["sector_move"] = sector.get((v["day"], v["sector"]))
        # As-of joins use the actual archive publication timestamp.
        fs = [
            e
            for e in events[v["symbol"]]
            if at - timedelta(days=5) <= moment(e["accepted"]) <= at
        ]
        label = classify(v, fs, at)["category"]
        terms = deals.get(v["symbol"])
        out[v["day"], v["symbol"]] = (
            "acquisition" if terms and terms[0] < v["day"] < terms[1] else label
        )
    return out


def shortened(e, hold):
    if hold != 1 or e.i == e.end:
        return e
    return replace(
        e,
        end=e.i,
        legs=[replace(l, marks=l.marks[:1], units=l.units[:1]) for l in e.legs],
        reason="one session exit",
    )


def target(e, low=True):
    l = e.legs[0]
    q = quantity(290, l.raw, True, low)
    if not q:
        return None
    v = q * l.raw
    return (
        l.marks[-1]
        - 1
        - (cost(v, q, False, low) + cost(v * l.marks[-1], q * l.units[-1], True, low))
        / v
    )


def fit(df):
    cells = {}
    for cats in [False, True]:
        for key, g in df.groupby(["rule", "hold"] + (["category"] if cats else [])):
            monthly = g.groupby("month").y.mean()
            if len(g) < 30 or len(monthly) < 6:
                continue
            cells[cell_key(key[0], key[1], key[2] if cats else "*")] = dict(
                n=len(g),
                months=len(monthly),
                gross_mean=float(g.gross.mean() * len(g) / (len(g) + 30)),
                gross_quantiles=[
                    float(v) for v in g.gross.quantile((np.arange(40) + 0.5) / 40)
                ],
                shrunk=float(g.y.mean() * len(g) / (len(g) + 30)),
                se=float(monthly.std() / np.sqrt(len(monthly))),
                hit=float((g.y > 0).mean()),
            )
    return cells


def holm(curves):
    names = list(curves)
    y = np.array([curves[n] for n in names]).T
    n = len(y)
    mu = y.mean(0)
    null = y - mu
    rng = np.random.default_rng(61203)
    draws = []
    for _ in range(1999):
        idx = (
            (rng.integers(n, size=(n + 19) // 20)[:, None] + np.arange(20)) % n
        ).ravel()[:n]
        draws.append(null[idx].mean(0))
    p = (1 + (np.array(draws) >= mu).sum(0)) / 2000
    order = p.argsort()
    adj = np.empty_like(p)
    adj[order] = np.maximum.accumulate(
        np.minimum(1, p[order] * np.arange(len(p), 0, -1))
    )
    return [
        dict(comparison=k, sessions=n, daily_mean=mu[i], raw_p=p[i], holm_p=adj[i])
        for i, k in enumerate(names)
    ]


def diagnose(root, tape, events, known, pred, configs):
    retained = pd.read_csv(OUT / "forecasts.csv.gz")
    if list(pred.idx) != list(retained.idx) or not np.allclose(
        pred.lower, retained.lower, rtol=1e-8, atol=1e-10
    ):
        raise ValueError("original selector did not reproduce")
    support = Counter()
    by = defaultdict(lambda: defaultdict(list))
    for e in events:
        if (
            e.rank != 1
            or e.rule in INTRA | SHORT | {"momentum_63"}
            or e.reason == "right censored"
            or target(e, False) is None
        ):
            continue
        day = tape.days[e.i - 1]
        for year, cfg in configs.items():
            if tape.days[e.end] >= pd.Timestamp(f"{year}-01-01"):
                continue
            row = dict(
                rule=e.rule,
                regime=old.regime(tape, e.i),
                vol="high" if e.vol >= 0.05 else "lower",
            )
            by[year][tuple(row[k] for k in cfg["columns"])].append(str(day)[:7])
    priced = {(e.i, e.rule, e.s): e for e in events if e.rank == 1}
    gaps = Counter()
    for v in known:
        if not old.START <= str(tape.days[v["i"] - 1].date()) <= old.END:
            continue
        y = v["year"]
        m = by[y][tuple(v[k] for k in configs[y]["columns"])]
        support["known_rank_one"] += 1
        support[
            "under_30"
            if len(m) < 30
            else "under_6_months"
            if len(set(m)) < 6
            else "model_available"
        ] += 1
        if len(m) >= 30 and len(set(m)) >= 6:
            e = priced.get((v["i"], v["rule"], v["symbol"]))
            if e is None:
                gaps["unpriceable_or_identity_mismatch"] += 1
            elif (
                tape.days[e.end] > pd.Timestamp(old.END) or e.reason == "right censored"
            ):
                gaps["not_mature_by_cutoff"] += 1
            elif target(e, False) is None:
                gaps["fractional_size_unavailable"] += 1
    if sum(gaps.values()) != support["model_available"] - len(pred):
        raise ValueError("forecast funnel does not reconcile")
    cuts = dict(
        nonpositive_even_before_cost=int((pred.gross_mean <= 0).sum()),
        positive_gross_erased_by_cost=int(
            ((pred.gross_mean > 0) & (pred["mean"] <= 0)).sum()
        ),
        positive_net_failed_lower_bound=int(
            ((pred["mean"] > 0) & (pred.lower <= 0)).sum()
        ),
        passed=int((pred.lower > 0).sum()),
    )
    save(
        root / "funnel.json",
        dict(
            original_scored=len(pred),
            unscored_reasons=dict(gaps),
            upstream=dict(support),
            model_available_without_score=support["model_available"] - len(pred),
            first_failing_gate=cuts,
            confidence_rejections_total=int((pred.lower <= 0).sum()),
            min_support=int(pred.n.min()),
            downstream_first_failures={
                k: 0
                for k in [
                    "liquidity",
                    "portfolio_risk",
                    "instrument_availability",
                    "account_constraints",
                    "implementation",
                    "insufficient_training",
                ]
            },
            note="Liquidity and rank precede scoring. Execution and portfolio gates were never reached. Outcomes cover mature priced opportunities only.",
        ),
    )
    # Identical scores stay together. Empty nominal deciles are intentional.
    pred = pred.copy()
    pred["decile"] = np.ceil(10 * pred.lower.rank(method="average") / len(pred)).astype(
        int
    )
    cols = []
    paired = []
    for i, g in pred.groupby("decile"):
        book = defaultdict(list)
        for x in g.sort_values(["i", "rule", "idx"]).itertuples():
            book[x.i].append(events[x.idx])
        stats, *_ = old.simulate(tape, book, 290, old.START, old.END, low=False)
        cols.append(
            dict(
                decile=i,
                n=len(g),
                distinct_scores=g.lower.nunique(),
                lower=g.lower.mean(),
                expected=g["mean"].mean(),
                realized=g.realized.mean(),
                hit_forecast=g.hit.mean(),
                win_rate=(g.realized > 0).mean(),
                isolated_290_expectancy=290 * g.realized.mean(),
                funded_pnl=stats["pnl"],
                drawdown=stats["drawdown"],
                trades=stats["trades"],
            )
        )
        for x in g.itertuples():
            e = events[x.idx]
            marks = np.r_[1, e.legs[0].marks]
            daily = marks[1:] / np.maximum(marks[:-1], 1e-12) - 1
            gross = np.maximum(0, 1 + 2 * daily - 0.01 / 252).prod() - 1
            ordinary = target(e)
            paired.append(
                dict(
                    decile=i,
                    ordinary=ordinary,
                    synthetic_daily_2x=gross - 0.002 - 0.01 / 290,
                )
            )
    csv(root, "deciles", cols)
    pair = pd.DataFrame(paired)
    pair["increment"] = pair.synthetic_daily_2x - pair.ordinary
    csv(
        root,
        "paired_exposure",
        pair.groupby("decile")
        .agg(
            n=("increment", "size"),
            ordinary=("ordinary", "mean"),
            synthetic_daily_2x=("synthetic_daily_2x", "mean"),
            increment=("increment", "mean"),
            improved=("increment", lambda x: (x > 0).mean()),
        )
        .reset_index(),
    )
    matured = [
        (tape.days[e.end], target(e, False))
        for e in events
        if e.rank == 1
        and e.rule not in INTRA | SHORT | {"momentum_63"}
        and e.reason != "right censored"
        and tape.days[e.end] <= pd.Timestamp(old.END)
    ]
    annual_base = {
        y: float(
            np.mean(
                [
                    v > 0
                    for end, v in matured
                    if end < pd.Timestamp(f"{y}-01-01") and v is not None
                ]
            )
        )
        for y in pred.year.unique()
    }
    hits = pred.realized.gt(0)
    baseline_brier = float(np.mean((pred.year.map(annual_base) - hits) ** 2))
    # Resample entire decision sessions in 20-session blocks, retaining identical forecasts.
    blocks = pred.groupby("i").indices
    days = np.arange(
        tape.days.searchsorted(old.START), tape.days.searchsorted(old.END, side="right")
    )
    rng = np.random.default_rng(61203)
    corr = []
    for _ in range(499):
        ii = (
            (
                rng.integers(len(days), size=(len(days) + 19) // 20)[:, None]
                + np.arange(20)
            )
            % len(days)
        ).ravel()[: len(days)]
        indexes = np.concatenate([blocks[d] for d in days[ii] if d in blocks])
        draw = pred.iloc[indexes]
        corr.append(draw.lower.rank().corr(draw.realized.rank()))
    base = hits.mean()
    save(
        root / "calibration.json",
        dict(
            score="original lower bound",
            spearman=float(pred.lower.rank().corr(pred.realized.rank())),
            brier=float(np.mean((pred.hit - pred.realized.gt(0)) ** 2)),
            historical_base_brier=baseline_brier,
            rank_correlation_block_interval=np.quantile(corr, [0.025, 0.975]).tolist(),
            constant_sample_frequency_brier=float(base * (1 - base)),
            observed_hit=float(base),
            expected_hit=float(pred.hit.mean()),
            mean_error=float((pred["mean"] - pred.realized).mean()),
            interval_05_95_coverage=float(
                pred.realized.between(pred.q05, pred.q95).mean()
            ),
        ),
    )


def run(root):
    root.mkdir(exist_ok=True, parents=True)
    tape = old.Tape()
    ev, known, _ = old.load_signals(tape)
    pred, cfg = old.forecast(tape, ev)
    diagnose(root, tape, ev, known, pred, cfg)
    repr_pred, repr_models = old.forecast(tape, ev, low_fee=True)
    save(
        root / "cost_reclassification.json",
        dict(
            scored=len(repr_pred),
            positive_mean=int((repr_pred["mean"] > 0).sum()),
            positive_lower=int((repr_pred.lower > 0).sum()),
        ),
    )
    cat = categories(tape)
    source = {}
    rows = []
    books = defaultdict(lambda: defaultdict(list))
    for e in ev:
        if e.rank != 1:
            continue
        books[e.rule][e.i].append(e)
        if e.rule in SHORT | INTRA | {"momentum_63"}:
            continue
        category = cat.get((str(tape.days[e.i - 1].date()), e.s), "unexplained")
        for hold in sorted({1, HOLDS[e.rule]}):
            v = shortened(e, hold)
            source[e.i, e.rule, e.s, hold] = v
            y = target(v)
            if y is not None and not (e.reason == "right censored" and hold != 1):
                rows.append(
                    dict(
                        rule=e.rule,
                        hold=hold,
                        category=category,
                        end=tape.days[v.end],
                        month=str(tape.days[e.i - 1])[:7],
                        gross=v.legs[0].marks[-1] - 1,
                        y=y,
                    )
                )
        if e.rule == "relative_volume":
            books["volume_one"][e.i].append(shortened(e, 1))
    df = pd.DataFrame(rows)
    models = {
        y: fit(df[df.end < pd.Timestamp(f"{y}-01-01")]) for y in (2024, 2025, 2026)
    }
    # Prospective registration uses the full mature sample as of Nov 30.
    save(root / "forward_model.json", fit(df[df.end <= pd.Timestamp(old.END)]))
    csv(
        root,
        "conditional_performance",
        df[(df.month >= "2024-01") & (df.end <= pd.Timestamp(old.END))]
        .groupby(["rule", "hold", "category"])
        .agg(
            n=("y", "size"),
            mean_net=("y", "mean"),
            win_rate=("y", lambda x: (x > 0).mean()),
        )
        .reset_index(),
    )
    picks = defaultdict(dict)
    decisions = []
    for x in known:
        if x["year"] not in models:
            continue
        i, r, s = x["i"], x["rule"], x["symbol"]
        category = cat.get((str(tape.days[i - 1].date()), s), "unexplained")
        for h in sorted({1, HOLDS[r]}):
            p = scores(models[x["year"]], r, h, category)
            if not p:
                continue
            for key, metric in [
                ("conditional_mean", "ordinary_score"),
                ("conditional_uncertainty", "cautious_score"),
            ]:
                val = (p[metric], r, s, -h)
                if val[0] > 0 and val > picks[key].get(i, (0, "", "", 0)):
                    picks[key][i] = val
    for key, selected in picks.items():
        for i, (score, r, s, neg_h) in selected.items():
            if e := source.get((i, r, s, -neg_h)):
                books[key][i].append(e)
            decisions.append(
                dict(
                    profile=key,
                    date=tape.days[i - 1],
                    rule=r,
                    symbol=s,
                    hold=-neg_h,
                    score=score,
                    priced=(i, r, s, -neg_h) in source,
                )
            )
    for i, (_, r, s) in old.choose(known, repr_models).items():
        if e := source.get((i, r, s, HOLDS[r])):
            books["original_rule_repriced"][i].append(e)
    books["conditional_instrument"] = books["conditional_uncertainty"]
    csv(root, "adaptive_decisions", decisions)
    leaderboard = []
    compare = {}
    tapeledger = []
    family_daily = {}
    family_intraday = {}
    for r in sorted(
        set(HOLDS)
        | {
            "cash",
            "frozen_adaptive",
            "original_rule_repriced",
            "volume_one",
            "conditional_mean",
            "conditional_uncertainty",
            "conditional_instrument",
        }
    ):
        start = "2026-10-09" if r in INTRA else old.START
        for mode, opts in [
            ("representative", dict(low=True)),
            ("wide_spread", dict(low=True, adverse=True)),
            ("former_tariff", {}),
            ("fractional_if_supported", dict(low=True, frac=True)),
        ]:
            st, tr, rr, ref = old.simulate(
                tape,
                books[r],
                290,
                start,
                old.END,
                collect=mode == "representative",
                **opts,
            )
            if r in {
                "volume_one",
                "conditional_mean",
                "conditional_uncertainty",
                "conditional_instrument",
            }:
                eq = np.r_[1, (1 + rr).cumprod()]
                crossed = np.flatnonzero(eq / np.maximum.accumulate(eq) <= 0.75)
                if len(crossed):
                    i = tape.days.searchsorted(start) + int(crossed[0]) - 1
                    # The first close breaching the cap is observed after that morning's entries.
                    restricted = {j: es for j, es in books[r].items() if j <= i}
                    st, tr, rr, ref = old.simulate(
                        tape,
                        restricted,
                        290,
                        start,
                        old.END,
                        collect=mode == "representative",
                        **opts,
                    )
                    st["suspension_date"] = str(tape.days[i].date())
            if mode == "representative" and r not in INTRA:
                compare[r] = rr
            if mode == "representative" and r in HOLDS and st["trades"]:
                (family_intraday if r in INTRA else family_daily)[r] = rr - ref
            if mode == "representative":
                tapeledger.extend(dict(profile=r, **v) for v in tr)
            leaderboard.append(
                dict(
                    rule=r,
                    mode=mode,
                    start=start,
                    end=old.END,
                    compounded=st["pnl"] / 290,
                    **st,
                )
            )
    csv(root, "fixed_daily_inference", old.inference(family_daily))
    csv(root, "fixed_intraday_inference", old.inference(family_intraday))
    csv(root, "leaderboard", leaderboard)
    csv(root, "trades", tapeledger)
    csv(
        root,
        "inference",
        holm(
            {
                a + " minus " + b: compare[a] - compare[b]
                for a in ["conditional_mean", "conditional_uncertainty"]
                for b in ["volume_one", "cash", "earnings"]
            }
        ),
    )
    return root


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--out", type=Path, default=OUT.parents[1] / "event-aware-20261203/results"
    )
    run(parser.parse_args().out)
