"""Supplemental filing-acceptance clocks with the same frozen quarterly forecasters."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import numpy as np
import pandas as pd
from forecasts import MODELS, design, finite_dot, fit, fold_plan
from inputs import CACHE, DATA, HERE, digest, prior
from panel import HORIZONS, quarter_data

EARLY = {
    "2024-07-03",
    "2025-07-03",
    "2024-11-29",
    "2025-11-28",
    "2026-11-27",
    "2024-12-24",
    "2025-12-24",
    "2026-12-24",
}


def close_stamp(day):
    d = pd.Timestamp(day)
    return (
        (d + pd.Timedelta(hours=13 if d.strftime("%Y-%m-%d") in EARLY else 16))
        .tz_localize("America/New_York")
        .tz_convert("UTC")
    )


def acquire():
    cal = pd.read_csv(DATA / "quarterly_calendar.csv.gz")
    cal = cal[cal.filed.between("2024-01-01", "2026-11-30")]
    man = DATA / "acceptance_manifest.json"
    fixed = json.loads(man.read_text()) if man.exists() else None

    def one(item):
        sym, g = item
        need = set(g.accession)
        output = []
        manifest = {}

        def get(name):
            url = f"https://data.sec.gov/submissions/{name}"
            path = CACHE / ("submissions_" + name)
            raw = path.read_bytes() if path.exists() else prior.get(url)
            rec = {"sha256": digest(raw), "url": url}
            if fixed and rec != fixed["sources"][name]:
                raise ValueError(f"Submission source changed {name}")
            if not path.exists():
                path.write_bytes(raw)
            manifest[name] = rec
            return json.loads(raw)

        def scan(table):
            for a, form, t in zip(
                table["accessionNumber"], table["form"], table["acceptanceDateTime"]
            ):
                if form == "10-Q" and a in need:
                    output.append((sym, a, t))
                    need.remove(a)

        main = get(f"CIK{prior.CIKS[sym]:010d}.json")["filings"]
        scan(main["recent"])
        for part in main["files"]:
            if not need:
                break
            days = g[g.accession.isin(need)].filed
            if days.between(part["filingFrom"], part["filingTo"]).any():
                scan(get(part["name"]))
        if need:
            raise ValueError((sym, need))
        return output, manifest

    data = []
    sources = {}
    with ThreadPoolExecutor(max_workers=3) as pool:
        for rows, files in pool.map(one, cal.groupby("symbol")):
            data.extend(rows)
            sources.update(files)
    f = pd.DataFrame(data, columns=["symbol", "accession", "accepted_utc"]).sort_values(
        ["symbol", "accepted_utc"]
    )
    tmp = DATA / "filing_acceptance.stage.gz"
    prior.dump(f, tmp)
    full = {
        "sources": dict(sorted(sources.items())),
        "file_sha256": digest(tmp.read_bytes()),
        "records": len(f),
    }
    if fixed and fixed != full:
        tmp.unlink()
        raise ValueError("Acceptance manifest drift")
    tmp.replace(DATA / "filing_acceptance.csv.gz")
    if not fixed:
        man.write_text(json.dumps(full, indent=2) + "\n")


def evaluate(out):
    man = json.loads((DATA / "acceptance_manifest.json").read_text())
    path = DATA / "filing_acceptance.csv.gz"
    if digest(path.read_bytes()) != man["file_sha256"]:
        raise ValueError("Accepted release timestamp digest changed")
    acc = pd.read_csv(path)
    acc["accepted_utc"] = pd.to_datetime(acc.accepted_utc, utc=True)
    q = quarter_data().merge(acc, on=["symbol", "accession"], validate="one_to_one")
    f = pd.read_csv(
        out / "decision_panel.csv.gz",
        parse_dates=["decision", "quarter_public_session"],
    )
    # Retain predictors for every out-of-time row, including firms whose future tags are absent.
    scored = []
    for year in [2024, 2025, 2026]:
        _, train, _ = fold_plan(f, "quarter_target", "quarter_public_session", year)
        view = f[f.decision.dt.year.eq(year)].copy()
        ix = f.decision.dt.year.eq(year)
        w = 1 / f[train].groupby(
            ["symbol", "quarter_target_accession"]
        ).quarter_target_accession.transform("size")
        for model, extra in MODELS.items():
            matrix = design(f, extra)
            coef = fit(
                matrix[train], f.loc[train, "quarter_target"].to_numpy(), w.to_numpy()
            )
            view[model] = finite_dot(matrix[ix], coef)
        scored.append(view)
    scored = pd.concat(scored)
    records = []
    for r in scored.itertuples():
        start = close_stamp(r.decision)
        future = q[(q.symbol == r.symbol) & (q.accepted_utc > start)].sort_values(
            "accepted_utc"
        )
        for h in HORIZONS[1:]:
            end = getattr(r, "report_due_" + h)
            if pd.isna(end):
                continue
            stop = close_stamp(end)
            z = dict(
                decision=r.decision,
                symbol=r.symbol,
                horizon=h,
                window_start_utc=start,
                window_end_utc=stop,
            )
            if len(future) and future.iloc[0].accepted_utc <= stop:
                row = future.iloc[0]
                z.update(
                    accession=row.accession,
                    accepted_utc=row.accepted_utc,
                    actual=row.quarter_change,
                    **{m: getattr(r, m) for m in MODELS},
                )
            records.append(z)
    t = pd.DataFrame(records)
    prior.dump(t, out / "acceptance_labels.csv.gz")
    summary = []
    for h, g in t.groupby("horizon"):
        usable = (
            g.dropna(subset=["actual"])
            .sort_values("decision")
            .drop_duplicates(["accession", "symbol"])
        )
        for model in MODELS:
            summary.append(
                dict(
                    horizon=h,
                    model=model,
                    eligible_windows=len(g),
                    forms=g.accession.notna().sum(),
                    usable_unique=len(usable),
                    issuers=usable.symbol.nunique(),
                    decisions=usable.decision.nunique(),
                    mse=((usable[model] - usable.actual) ** 2).mean(),
                    mae=(usable[model] - usable.actual).abs().mean(),
                )
            )
    prior.dump(pd.DataFrame(summary), out / "acceptance_horizons.csv")


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--materialize", action="store_true")
    cli.add_argument("--out", type=Path, default=HERE / "results")
    args = cli.parse_args()
    if args.materialize:
        acquire()
    else:
        evaluate(args.out)
