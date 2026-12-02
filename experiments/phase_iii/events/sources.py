"""Pin SEC item 2.02 submission metadata for the eight previously fixed banks."""

import argparse
from datetime import datetime, timezone
from pathlib import Path
import hashlib
import json
import time
from urllib.request import Request, urlopen

import pandas as pd

HERE = Path(__file__).resolve().parent
CIKS = json.loads((HERE.parents[1] / "phase_ii/equities/protocol.json").read_text())[
    "ciks"
]
START, END = "2016-10-01", "2026-11-30"


def fetch(dest):
    dest.mkdir(exist_ok=True, parents=True)
    if any(dest.iterdir()):
        raise ValueError("new source vintage needs a new folder")
    receipts = []
    rows = []

    def get(name, bank):
        url = "https://data.sec.gov/submissions/" + name
        for attempt in range(3):
            try:
                time.sleep(0.25)
                request = Request(
                    url,
                    headers={
                        "User-Agent": "Equity research local reproducibility study data-requests@example.org"
                    },
                )
                with urlopen(request, timeout=30) as response:
                    raw = response.read()
                break
            except OSError:
                if attempt == 2:
                    raise
                time.sleep(2**attempt)
        receipts.append(
            dict(
                symbol=bank,
                url=url,
                raw_sha256=hashlib.sha256(raw).hexdigest(),
                bytes=len(raw),
                captured_utc=datetime.now(timezone.utc).isoformat(),
            )
        )
        return json.loads(raw)

    def events(data, bank):
        filings = pd.DataFrame(data)
        mask = (
            (filings.form == "8-K")
            & filings.filingDate.between(START, END)
            & filings["items"].str.contains(r"(?:^|,)\s*2\.02(?:,|$)", na=False)
        )
        for r in filings[mask].itertuples():
            rows.append(
                dict(
                    symbol=bank,
                    accession=r.accessionNumber,
                    filing_date=r.filingDate,
                    accepted=getattr(r, "acceptanceDateTime", ""),
                    report_date=r.reportDate,
                    items=r.items,
                    primary_document=r.primaryDocument,
                )
            )

    for bank, cik in sorted(CIKS.items()):
        filings = get(f"CIK{cik:010d}.json", bank)["filings"]
        events(filings["recent"], bank)
        for entry in filings["files"]:
            if entry["filingTo"] >= START and entry["filingFrom"] <= END:
                events(get(entry["name"], bank), bank)
        print(bank, len(rows), flush=True)
    frame = (
        pd.DataFrame(rows)
        .drop_duplicates()
        .sort_values(["filing_date", "symbol", "accession"])
    )
    if frame.accession.duplicated().any() or set(frame.symbol) != set(CIKS):
        raise ValueError("invalid event population")
    path = dest / "filings.csv"
    frame.to_csv(path, index=False)
    (dest / "manifest.json").write_text(
        json.dumps(
            dict(
                receipts=receipts,
                rows=len(frame),
                sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
            ),
            indent=2,
            sort_keys=True,
        )
        + "\n"
    )


def load(path=HERE / "data"):
    f = path / "filings.csv"
    if (
        hashlib.sha256(f.read_bytes()).hexdigest()
        != json.loads((path / "manifest.json").read_text())["sha256"]
    ):
        raise ValueError("filing history changed")
    return pd.read_csv(f, dtype=str)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--fetch", type=Path)
    args = ap.parse_args()
    if args.fetch:
        fetch(args.fetch)
    print(load(args.fetch or HERE / "data").groupby("symbol").size())
