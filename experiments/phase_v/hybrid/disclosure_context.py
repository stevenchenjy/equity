"""Check whether earnings may already have been discussed in a results 8-K."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import numpy as np
import pandas as pd
from inputs import CACHE, DATA, HERE, digest, prior


def acquire():
    calendar = pd.read_csv(
        DATA / "quarterly_calendar.csv.gz", parse_dates=["filed", "end"]
    )
    calendar = calendar[calendar.filed.between("2024-01-01", "2026-11-30")]
    manifest = DATA / "earnings_context_manifest.json"
    frozen = json.loads(manifest.read_text()) if manifest.exists() else None

    def extract(group):
        symbol, quarters = group
        declarations = {}

        def load(name):
            url = "https://data.sec.gov/submissions/" + name
            path = CACHE / ("submissions_" + name)
            raw = path.read_bytes() if path.exists() else prior.get(url)
            declarations[name] = {"url": url, "sha256": digest(raw)}
            if frozen and frozen["sources"][name] != declarations[name]:
                raise ValueError(f"Changed vintage {name}")
            if not path.exists():
                path.write_bytes(raw)
            return json.loads(raw)

        main = load(f"CIK{prior.CIKS[symbol]:010d}.json")["filings"]
        parts = [main["recent"]]
        until = (quarters.filed + pd.Timedelta(days=5)).clip(
            upper=pd.Timestamp("2026-11-30")
        )
        for part in main["files"]:
            if (
                (quarters.end <= pd.Timestamp(part["filingTo"]))
                & (until >= pd.Timestamp(part["filingFrom"]))
            ).any():
                parts.append(load(part["name"]))
        reports = []
        for part in parts:
            for form, items, period, filed, accepted, acc in zip(
                part["form"],
                part["items"],
                part["reportDate"],
                part["filingDate"],
                part["acceptanceDateTime"],
                part["accessionNumber"],
            ):
                if (
                    form == "8-K"
                    and "2.02" in items.split(",")
                    and period
                    and "2023-01-01" <= filed <= "2026-11-30"
                ):
                    reports.append(
                        dict(
                            event_date=pd.Timestamp(period),
                            filed_8k=pd.Timestamp(filed),
                            accepted_8k=accepted,
                            accession_8k=acc,
                        )
                    )
        reports = pd.DataFrame(reports).drop_duplicates()
        out = []
        for r in quarters.itertuples():
            pool = reports[
                reports.event_date.between(r.end, r.filed)
                & reports.filed_8k.le(r.filed + pd.Timedelta(days=5))
            ]
            row = dict(
                symbol=symbol,
                accession=r.accession,
                quarter_end=r.end,
                filing_date=r.filed,
                matching_8ks=len(pool),
            )
            if len(pool) == 1:
                row.update(pool.iloc[0].to_dict())
            out.append(row)
        return out, declarations

    records = []
    sources = {}
    with ThreadPoolExecutor(max_workers=3) as pool:
        for rows, files in pool.map(extract, calendar.groupby("symbol")):
            records += rows
            sources.update(files)
    f = pd.DataFrame(records).sort_values(["symbol", "filing_date"])
    tmp = DATA / "earnings_context.stage.gz"
    prior.dump(f, tmp)
    info = {
        "sources": dict(sorted(sources.items())),
        "file_sha256": digest(tmp.read_bytes()),
        "quarterly_filings": len(f),
    }
    if frozen and frozen != info:
        tmp.unlink()
        raise ValueError("Earnings context vintage differs")
    tmp.replace(DATA / "earnings_context.csv.gz")
    if not frozen:
        manifest.write_text(json.dumps(info, indent=2) + "\n")


def evaluate(out):
    frozen = json.loads((DATA / "earnings_context_manifest.json").read_text())
    src = DATA / "earnings_context.csv.gz"
    if digest(src.read_bytes()) != frozen["file_sha256"]:
        raise ValueError("Earnings context digest")
    context = pd.read_csv(src, parse_dates=["event_date"])
    firm = pd.read_csv(
        out / "forecasts.csv.gz", dtype={"horizon": str}, parse_dates=["decision"]
    ).query('horizon=="quarter"')
    observations = pd.read_csv(
        out / "acceptance_labels.csv.gz",
        dtype={"horizon": str},
        parse_dates=["decision"],
    ).dropna(subset=["actual"])
    pending = firm.assign(horizon="next").merge(
        context, on=["symbol", "accession"], how="left", validate="m:1"
    )
    constrained = observations.merge(
        context, on=["symbol", "accession"], how="left", validate="m:1"
    )
    both = pd.concat([pending, constrained], ignore_index=True)
    both["context"] = np.where(
        both.event_date.isna(),
        "unverified_or_multiple",
        np.where(
            both.decision < both.event_date,
            "before_results_8k_event_date",
            "on_or_after_results_8k_event_date",
        ),
    )
    outrows = []
    for (h, status), g in both.groupby(["horizon", "context"]):
        unique = g.sort_values("decision").drop_duplicates(["symbol", "accession"])
        for model in ["base", "both"]:
            outrows.append(
                dict(
                    horizon=h,
                    context=status,
                    model=model,
                    forecasts=len(g),
                    distinct_filings=len(unique),
                    mse=((unique[model] - unique.actual) ** 2).mean(),
                    mae=(unique[model] - unique.actual).abs().mean(),
                )
            )
    prior.dump(pd.DataFrame(outrows), out / "quarter_release_context.csv")


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--materialize", action="store_true")
    cli.add_argument("--out", type=Path, default=HERE / "results")
    args = cli.parse_args()
    if args.materialize:
        acquire()
    else:
        evaluate(args.out)
