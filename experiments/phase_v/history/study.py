"""Offline historical evaluation. Preserve every record; share only aggregate data."""

import argparse
from collections import Counter, defaultdict
from datetime import datetime
import gzip
import json
from pathlib import Path

import numpy as np
import pandas as pd

from archive import DEFAULT, HERE, M, Reader, canonical, digest, safe
from markets import SECTORS
from records import CUTOFF, NY, records, stamp
from validation import compare_prices, same_date
from report_inventory import admissions, summarize as report_coverage

HORIZONS = (1, 5, 10, 20, 60, 126)


def output(frame, path):
    frame.to_csv(
        path,
        index=False,
        float_format="%.10g",
        compression={"method": "gzip", "mtime": 0} if path.suffix == ".gz" else None,
    )


def markets(r):
    quote_manifest = json.loads((r.root / "quotes_july.json").read_text())
    adj = {}
    close = {}
    for symbol, receipt in quote_manifest.items():
        if "sha256" not in receipt:
            continue
        raw = gzip.decompress(
            (r.root / "quotes_july" / (symbol + ".json.gz")).read_bytes()
        )
        if digest(raw) != receipt["sha256"]:
            raise ValueError("Public quote digest differs")
        chart = json.loads(raw)["chart"]["result"][0]
        days = [
            datetime.fromtimestamp(t, NY).date().isoformat() for t in chart["timestamp"]
        ]
        if len(days) != len(set(days)) or max(days) > CUTOFF:
            raise ValueError("Date outside outcome vintage")
        adj[symbol] = pd.Series(
            chart["indicators"]["adjclose"][0]["adjclose"], index=days, dtype=float
        )
        close[symbol] = pd.Series(
            chart["indicators"]["quote"][0]["close"], index=days, dtype=float
        )
    s = pd.DataFrame(adj).reindex(sorted(adj["SPY"].index))
    c = pd.DataFrame(close).reindex(s.index)
    bulk = {}
    for k in r.paths(M + "market_discovery.local/"):
        envelope = r.obj(k)
        payload = envelope["payload"]
        if envelope["sha256"] != canonical(payload):
            raise ValueError("Grouped prices hash differs")
        date = payload["session"]
        v = {x: q["c"] for x, q in payload["rows"].items() if q.get("c", 0) > 0}
        if date in bulk and bulk[date] != v:
            raise ValueError("Conflicting grouped date")
        bulk[date] = v
    grouped = pd.DataFrame.from_dict(bulk, orient="index").reindex(s.index)
    # Missing grouped sessions are never compressed out of the exchange calendar.
    return (
        s,
        c,
        grouped,
        {
            "public_symbols_requested": len(quote_manifest),
            "public_symbols_available": len(adj),
            "bulk_market_sessions": len(bulk),
            "first_grouped_date": min(bulk),
            "last_grouped_date": max(bulk),
            "market_calendar_first": s.index[0],
            "market_calendar_last": s.index[-1],
        },
    )


def relative_path(prices, start, horizon):
    a = prices[start : start + horizon + 1]
    if len(a) != horizon + 1 or not np.isfinite(a).all() or min(a) <= 0:
        return None
    return a / a[0] - 1


def case_outcomes(ticker, origin, h, prices, sector, benchmark):
    if ticker not in prices:
        return {}
    a = relative_path(prices[ticker], origin, h)
    b = relative_path(prices[benchmark], origin, h)
    if a is None or b is None:
        return {}
    sector_path = relative_path(prices[sector], origin, h) if sector in prices else None
    daily = (1 + a[1:]) / (1 + a[:-1]) - 1
    return dict(
        absolute=a[-1],
        active=a[-1] - b[-1],
        sector_active=a[-1] - sector_path[-1] if sector_path is not None else np.nan,
        mfe=max(a),
        mae=min(a),
        large_price_move=bool(max(abs(daily)) > 0.40),
    )


def scenario(prices, reference_index, origin, h, reference, target):
    if (
        not reference
        or not target
        or reference_index is None
        or reference_index > origin
    ):
        return {}
    if not np.isfinite(prices[reference_index]) or prices[reference_index] <= 0:
        return {}
    # The reference quote must agree with the originally archived denominator. Future vendor
    # split rebases without a demonstrably matching denomination are left uncovered.
    if abs(prices[reference_index] / reference - 1) > 0.005:
        return {}
    path = prices[origin : origin + h + 1]
    if not np.isfinite(path).all() or np.any(path <= 0):
        return {}
    level = reference * path / prices[reference_index]
    hit = np.flatnonzero(level >= target if target >= reference else level <= target)
    return dict(
        target_abs_pct_error=abs(target / level[-1] - 1),
        target_reached=len(hit) > 0,
        target_first_close=int(hit[0]) if len(hit) else np.nan,
    )


def interval(frame, h):
    sums = frame.groupby("origin").active.agg(["sum", "count"])
    # Consecutive observation-date clusters preserve within-date dependence; small samples
    # and highly overlapping horizons cannot support a precision claim.
    length = max(5, h)
    if len(sums) < 4 * length:
        return np.nan, np.nan
    rng = np.random.default_rng(93843)
    n = len(sums)
    sample = rng.integers(n, size=(999, int(np.ceil(n / length))))
    idx = ((sample[:, :, None] + np.arange(length)) % n).reshape(len(sample), -1)[:, :n]
    means = sums["sum"].to_numpy()[idx].sum(axis=1) / sums["count"].to_numpy()[idx].sum(
        axis=1
    )
    return tuple(np.quantile(means, [0.025, 0.975]))


def summarize(full):
    out = []
    for (source, action, h), g in full.groupby(
        ["source", "action", "horizon"], sort=True
    ):
        obs = g.dropna(subset=["active"])
        hi = obs[obs.large_price_move.eq(False)]
        base = dict(
            source=source,
            action=action,
            horizon=h,
            origin_symbol_cases=len(g),
            mature_calendar_cases=sum(g.mature),
            measured=len(obs),
            distinct_origin_dates=obs.origin.nunique(),
            sector_measured=obs.sector_active.count(),
            mean_absolute=obs.absolute.mean(),
            median_absolute=obs.absolute.median(),
            mean_spy_relative=obs.active.mean(),
            median_spy_relative=obs.active.median(),
            mean_sector_relative=obs.sector_active.mean(),
            mean_close_mfe=obs.mfe.mean(),
            mean_close_mae=obs.mae.mean(),
            fraction_beating_spy=(obs.active > 0).mean(),
            cases_without_large_move=len(hi),
            mean_spy_relative_without_large_move=hi.active.mean(),
        )
        base["cluster_ci_low"], base["cluster_ci_high"] = interval(obs, h)
        out.append(base)
    return pd.DataFrame(out)


def catalyst(r, assessments):
    calendars = defaultdict(list)
    for key in r.paths(M + "earnings_events.local/scans/"):
        d = r.obj(key)
        asof = stamp(d["completed_at"])
        for day in d["dates"]:
            for ev in day.get("events", []):
                calendars[ev["event_id"]].append((asof, ev))
    raw = gzip.decompress((r.root / "sec_items.json.gz").read_bytes())
    if digest(raw) != (r.root / "sec_items.sha256").read_text().strip():
        raise ValueError("SEC evidence digest")
    sec = defaultdict(set)
    for symbol, ts, accession, _ in json.loads(raw)["rows"]:
        sec[symbol].add((stamp(ts), accession))
    out = []
    for x in assessments:
        assessment = stamp(x["assessed_at"])
        ev = x["earnings_event_review"]["event_id"]
        known = [
            (t, d)
            for t, d in calendars.get(ev, [])
            if t <= assessment and d["ticker"] == x["ticker"]
        ]
        j = dict(
            assessment=canonical(x),
            symbol=x["ticker"],
            event=ev,
            assessment_at=assessment.isoformat(),
            state="no_timestamp_matched_prior_schedule",
        )
        if known:
            _, d = max(known, key=lambda item: item[0])
            due = datetime.fromisoformat(d["event_date"]).date()
            j["expected_date"] = due.isoformat()
            if d.get("event_at") and stamp(d["event_at"]) <= assessment:
                j["state"] = "already_due_at_assessment"
            elif due < assessment.date():
                j["state"] = "already_due_at_assessment"
            elif (
                due == assessment.date()
                and not d.get("event_at")
                and (d.get("session") != "after_close" or assessment.hour >= 16)
            ):
                j["state"] = "same_day_order_unverified"
            elif due.isoformat() > CUTOFF:
                j["state"] = "not_due"
            else:
                filings = sorted(
                    (fd, ident)
                    for fd, ident in sec[x["ticker"]]
                    if 0 <= (fd.date() - due).days <= 4 and fd > assessment
                )
                j["state"] = (
                    "due_unconfirmed" if not filings else "due_with_results_filing"
                )
                if filings:
                    fd, ident = filings[0]
                    j.update(
                        filing=ident,
                        filing_date=fd.isoformat(),
                        calendar_days_to_filing=(fd.date() - assessment.date()).days,
                    )
        out.append(j)
    return pd.DataFrame(out)


def run(state, public_out):
    r = Reader(state)
    private = safe(state / "evaluation")
    public_out.mkdir(parents=True, exist_ok=True)
    rows, counts, assessments = records(r)
    market, nominal, grouped, coverage = markets(r)
    counts.update(coverage)
    counts["independent_market_price_comparison"] = compare_prices(nominal, grouped)
    counts["archived_report_content_review"] = report_coverage(r)
    counts["dated_reports_against_canonical_versioned_records"] = admissions(r)
    source = pd.DataFrame(rows).sort_values("at", kind="stable")
    dated_scores = source[source.has_prospective_scores.eq(True)]
    counts["snapshots_with_sealed_prospective_scores"] = len(dated_scores)
    counts["first_sealed_score_at"] = dated_scores["at"].min()
    counts["last_sealed_score_at"] = dated_scores["at"].max()
    output(source, private / "original_records.csv.gz")
    datevec = market.index.to_numpy(str)
    date_to_index = {d: i for i, d in enumerate(datevec)}
    prices = {k: market[k].to_numpy() for k in market}
    bulk = {k: grouped[k].to_numpy() for k in grouped}
    raw = {k: nominal[k].to_numpy() for k in nominal}
    sector_sets = [
        (
            stamp(at).isoformat(),
            {v["ticker"]: SECTORS.get(v["sector"]) for v in r.csv(k)},
        )
        for at, k in r.obj("seed_versions.json")
    ]
    cases = []
    seen = set()
    for rec in source.to_dict("records"):
        when = rec["at"]
        if (
            isinstance(rec.get("market_session"), str)
            and rec["market_session"] > when[:10]
        ):
            raise ValueError("Source market session postdates the recorded observation")
        i = int(datevec.searchsorted(when[:10], side="right"))
        if when[:10] < datevec[0]:
            raise ValueError("Missing calendar for an earlier decision")
        origin = datevec[i] if i < len(datevec) else "pending"
        key = (rec["source"], rec["action"], rec["ticker"], origin)
        # Pending decisions may have multiple date groups beyond available market cutoff.
        if key in seen:
            continue
        seen.add(key)
        sector = None
        for date, labels in sector_sets:
            if date <= when:
                sector = labels.get(rec["ticker"])
        group = rec["source"] == "research_workflow"
        price = bulk if group else prices
        for h in HORIZONS:
            mature = i + h < len(datevec)
            row = dict(
                source=rec["source"],
                action=rec["action"],
                ticker=rec["ticker"],
                first_record=rec["key"],
                origin=origin,
                horizon=h,
                mature=mature,
                confidence=rec.get("confidence"),
                basis="grouped_price" if group else "adjusted_total_return",
            )
            if mature:
                row.update(case_outcomes(rec["ticker"], i, h, price, sector, "SPY"))
                if (
                    pd.notna(rec.get("target"))
                    and pd.notna(rec.get("ref"))
                    and rec["ticker"] in raw
                ):
                    row.update(
                        scenario(
                            raw[rec["ticker"]],
                            date_to_index.get(rec.get("market_session")),
                            i,
                            h,
                            rec["ref"],
                            rec["target"],
                        )
                    )
            cases.append(row)
    case = pd.DataFrame(cases)
    output(case, private / "checkpoints.csv.gz")
    output(same_date(case), public_out / "matched_dispositions.csv")
    sub = case[case.source.eq("recommendation")].dropna(subset=["active"])
    conf = (
        sub.groupby(["confidence", "horizon"])
        .agg(
            cases=("active", "size"),
            distinct_origin_dates=("origin", "nunique"),
            mean_spy_relative=("active", "mean"),
            fraction_beating_spy=("active", lambda s: (s > 0).mean()),
        )
        .reset_index()
    )
    output(conf, public_out / "confidence.csv")
    group = summarize(case)
    output(group, public_out / "quality.csv")
    targets = []
    for (src, h), g in case.groupby(["source", "horizon"]):
        g = g.dropna(subset=["target_abs_pct_error"])
        if len(g):
            targets.append(
                dict(
                    source=src,
                    horizon=h,
                    calibrated_cases=len(g),
                    median_absolute_price_error=g.target_abs_pct_error.median(),
                    fraction_touching_scenario=g.target_reached.astype(float).mean(),
                    median_first_touch_sessions=g.target_first_close.median(),
                )
            )
    output(pd.DataFrame(targets), public_out / "scenarios.csv")
    events = catalyst(r, assessments)
    output(events, private / "catalysts.csv")
    counts["catalyst_assessments_by_state"] = dict(Counter(events.state))
    counts["catalyst_distinct_events_by_state"] = dict(
        Counter(events.drop_duplicates(["event", "state"]).state)
    )
    filing_rows = (
        events.dropna(subset=["calendar_days_to_filing"])
        if "calendar_days_to_filing" in events
        else events.iloc[:0]
    )
    counts["median_calendar_days_assessment_to_results_filing"] = (
        float(filing_rows.calendar_days_to_filing.median())
        if len(filing_rows)
        else None
    )
    counts["as_recorded_rows"] = dict(Counter(source.source))
    counts["all_rows"] = len(source)
    counts["first_recorded_local"] = source["at"].min()
    counts["last_recorded_local"] = source["at"].max()
    counts["annualized_performance_tests"] = 0
    counts["sealed_score_snapshots_with_mature_one_session"] = sum(
        int(datevec.searchsorted(s[:10], side="right")) + 1 < len(datevec)
        for s in dated_scores["at"]
    )
    summary = (
        source.groupby(["source", "action", "raw_action"], dropna=False)
        .size()
        .reset_index(name="original_rows")
    )
    output(summary, public_out / "inventory.csv")
    counts["unique_six_horizon_cases"] = len(case) // 6
    (public_out / "coverage.json").write_text(
        json.dumps(counts, sort_keys=True, indent=2) + "\n"
    )
    return counts


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--state", type=Path, default=DEFAULT)
    p.add_argument("--output", type=Path, default=HERE / "results")
    args = p.parse_args()
    run(args.state, args.output)
