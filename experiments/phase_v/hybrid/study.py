"""Run the frozen Phase V hybrid and horizon evaluation from verified files."""

import argparse
import hashlib
import json
from pathlib import Path
import numpy as np
import pandas as pd
from inputs import DATA, HERE, P3, prior, verify
from panel import FEATURES, HORIZONS, Markets, annual_data, make_panel, quarter_data
from forecasts import (
    blocks,
    company_tables,
    holm,
    individual,
    net_return,
    predict,
    returns_tables,
)


def event_study(m, quarters):
    out = []
    for row in quarters.itertuples():
        if not np.isfinite(row.quarter_change) or row.quarter_change == 0:
            continue
        i = m.calendar.searchsorted(row.filed, side="right")
        if i >= len(m.calendar):
            continue
        day = m.calendar[i]
        if day < pd.Timestamp("2024-01-01") or row.symbol not in prior.members(day):
            continue
        sector = prior.members(day)[row.symbol]
        for h in HORIZONS:
            end, raw, rf = m.outcome(day, row.symbol, h)
            if pd.isna(end):
                continue
            sec = m.outcome(day, sector, h)[1]
            out.append(
                dict(
                    symbol=row.symbol,
                    sector=sector,
                    filed=row.filed,
                    accession=row.accession,
                    decision=day,
                    exit=end,
                    horizon=h,
                    event="improvement" if row.quarter_change > 0 else "deterioration",
                    gross=raw,
                    net=net_return(raw, 0.0005),
                    stress=net_return(raw, 0.002),
                    sector_excess=net_return(raw, 0.0005) - net_return(sec, 0.0005),
                    cash_excess=net_return(raw, 0.0005) - rf,
                )
            )
    details = pd.DataFrame(out)
    summary = []
    for (h, sign), g in details.groupby(["horizon", "event"]):
        vals = g.sector_excess.groupby(g.decision.dt.to_period("M")).mean()
        lo, hi, p = blocks(vals, 12)
        summary.append(
            dict(
                horizon=h,
                event=sign,
                filings=g.accession.nunique(),
                issuers=g.symbol.nunique(),
                months=len(vals),
                mean_net=g.net.mean(),
                mean_stress=g.stress.mean(),
                mean_sector_excess=g.sector_excess.mean(),
                mean_cash_excess=g.cash_excess.mean(),
                month_equal_sector_excess=vals.mean(),
                month_equal_lo=lo,
                month_equal_hi=hi,
            )
        )
    return details, pd.DataFrame(summary)


def run(out):
    verify()
    provenance = json.loads((DATA / "inherited_hashes.json").read_text())
    for name, dig in provenance.items():
        path = (
            DATA / name
            if name in {"quarterly_calendar.csv.gz", "session_outcomes.csv.gz"}
            else P3 / name
        )
        if hashlib.sha256(path.read_bytes()).hexdigest() != dig:
            raise ValueError(f"source digest mismatch {path}")
    out.mkdir(parents=True, exist_ok=True)

    def save(f, n):
        prior.dump(f, out / n)

    m = Markets()
    a = annual_data()
    q = quarter_data()
    f = make_panel(m, a, q)
    save(f, "decision_panel.csv.gz")
    cover = []
    for name in FEATURES:
        known = f[name].notna()
        cover.append(
            dict(
                feature=name,
                observations=int(known.sum()),
                eligible=len(f),
                fraction=known.mean(),
                issuers=f[known].symbol.nunique(),
            )
        )
    save(pd.DataFrame(cover), "feature_coverage.csv")
    p, folds = predict(f)
    save(p, "forecasts.csv.gz")
    save(folds, "folds.csv")
    dates, market = returns_tables(p)
    save(dates, "ranked_sleeves.csv.gz")
    save(market, "return_horizons.csv")
    corp, company = company_tables(p, f)
    save(company, "company_horizons.csv")
    r = market[(market.horizon == "60") & (market.model == "both")].iloc[0]
    c = company[
        (company.target == "quarter")
        & (company.model == "both")
        & (company.within_sessions == "next")
    ].iloc[0]
    tests = pd.DataFrame(
        [
            dict(
                hypothesis="60_session_top6_net_gain_vs_base",
                n=r.decisions,
                estimate=r.top6_vs_base,
                lo=r.top6_vs_base_lo,
                hi=r.top6_vs_base_hi,
                p=r.top6_vs_base_descriptive_p,
            ),
            dict(
                hypothesis="next_10q_mse_reduction_vs_base",
                n=c.unique_accessions,
                estimate=c.average_paired_mse_gain,
                lo=c.mse_gain_lo,
                hi=c.mse_gain_hi,
                p=c.descriptive_p,
            ),
        ]
    )
    tests["holm_p"] = holm(tests.p)
    save(tests, "primary.csv")
    observations, events = event_study(m, q)
    save(observations, "filing_event_labels.csv.gz")
    save(events, "filing_horizons.csv")
    sec = []
    oos = f[f.decision.dt.year >= 2024]
    for date, keep in oos.groupby("decision"):
        for h in HORIZONS:
            basket = (
                keep.groupby("sector")
                .agg(
                    strength=("sector_strength", "first"),
                    forward=("sector_ret_" + h, "first"),
                )
                .dropna()
            )
            if len(basket) >= 5:
                sec.append(
                    dict(
                        decision=date,
                        horizon=h,
                        represented_sectors=len(basket),
                        rank_ic=basket.strength.rank().corr(basket.forward.rank()),
                    )
                )
    sector_ic = pd.DataFrame(sec)
    save(sector_ic, "sector_strength_by_date.csv.gz")
    save(
        sector_ic.groupby("horizon")
        .agg(
            decisions=("decision", "size"),
            mean_sector_rank_ic=("rank_ic", "mean"),
            median_sector_rank_ic=("rank_ic", "median"),
            min_sectors=("represented_sectors", "min"),
        )
        .reset_index(),
        "sector_strength.csv",
    )
    # Descriptive liquidity sensitivity, defined within each month's roster before inspecting the trade.
    ranked = p[p.horizon.isin(HORIZONS)].merge(
        oos[["decision", "symbol", "liquidity"]],
        on=["decision", "symbol"],
        validate="m:1",
    )
    liq = []
    for (date, h), g in ranked.groupby(["decision", "horizon"]):
        order = g.liquidity.rank(method="first", pct=True)
        for bucket, active in [
            ("less_liquid_half", order <= 0.5),
            ("more_liquid_half", order > 0.5),
        ]:
            candidates = g[active].sort_values(
                ["both", "symbol"], ascending=[False, True]
            )
            pick = candidates.head(3)
            liq.append(
                dict(
                    decision=date,
                    horizon=h,
                    bucket=bucket,
                    selected_dollar_volume=np.exp(pick.liquidity).median(),
                    net_at_5bp=net_return(pick.actual.mean(), 0.0005),
                    net_at_20bp=net_return(pick.actual.mean(), 0.002),
                    vs_same_liquidity_half=net_return(pick.actual.mean(), 0.0005)
                    - net_return(candidates.actual.mean(), 0.0005),
                )
            )
    l = pd.DataFrame(liq)
    save(
        l.groupby(["horizon", "bucket"])
        .agg(
            decisions=("decision", "size"),
            median_daily_dollars=("selected_dollar_volume", "median"),
            net_at_5bp=("net_at_5bp", "mean"),
            net_at_20bp=("net_at_20bp", "mean"),
            vs_same_liquidity_half=("vs_same_liquidity_half", "mean"),
        )
        .reset_index(),
        "liquidity_diagnostic.csv",
    )
    zi, ics = individual(f)
    save(zi, "partial_ic_by_date.csv.gz")
    save(ics, "signal_increment.csv")
    # Report availability includes every OOS roster decision even if the underlying tag is absent.
    avail = []
    z = f[f.decision.dt.year >= 2024]
    for h in HORIZONS[1:]:
        for kind in ["quarter", "annual"]:
            exit = z["report_due_" + h]
            known = z[kind + "_public_session"]
            arrived = exit.notna() & (known <= exit)
            usable = arrived & z[kind + "_target"].notna()
            avail.append(
                dict(
                    horizon=h,
                    target=kind,
                    fully_observed_windows=exit.notna().sum(),
                    forms_within=arrived.sum(),
                    signed_labels_within=usable.sum(),
                    distinct_usable_accessions=z.loc[
                        usable, kind + "_target_accession"
                    ].nunique(),
                    missing_tag_within=(arrived & ~usable).sum(),
                )
            )
    save(pd.DataFrame(avail), "report_arrival.csv")
    from acceptance import evaluate
    from figures import render

    evaluate(out)
    from disclosure_context import evaluate as evaluate_earnings_context

    evaluate_earnings_context(out)
    render(out)


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--out", type=Path, default=HERE / "results")
    run(cli.parse_args().out)
