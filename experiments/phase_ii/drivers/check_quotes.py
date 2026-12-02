"""Check the underlying closes on the post-hoc peak, trough and rotation event dates."""

import argparse
import csv
import gzip
import json
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from urllib.parse import urlencode

HERE = Path(__file__).resolve().parent
SYMBOLS = ("SPY", "IEF", "GLD", "QQQ", "TQQQ", "SQQQ")
DATES = {
    "2026-01-29",
    "2026-10-29",
    "2026-10-30",
    "2026-11-04",
    "2026-11-05",
    "2026-11-20",
    "2026-11-30",
}


def fetch(destination):
    from curl_cffi import requests

    query = urlencode(
        dict(assetclass="etf", fromdate="2004-12-01", todate="2026-11-30", limit=10000)
    )
    rows = []
    receipts = {}
    for s in SYMBOLS:
        url = f"https://api.nasdaq.com/api/quote/{s}/historical?{query}"
        response = requests.get(url, impersonate="chrome", timeout=30)
        response.raise_for_status()
        src = response.json()["data"]
        assert src["symbol"] == s
        for item in src["tradesTable"]["rows"]:
            day = datetime.strptime(item["date"], "%m/%d/%Y").date().isoformat()
            if day in DATES:
                rows.append(
                    (s, day, float(item["close"].replace("$", "").replace(",", "")))
                )
        receipts[s] = dict(
            url=url,
            retrieved_utc=datetime.now(UTC).isoformat(),
            response_sha256=sha256(response.content).hexdigest(),
        )
    # Verify the complete in-memory candidate before creating the new destination.
    validate(rows)
    destination.mkdir(parents=True, exist_ok=False)
    path = destination / "nasdaq_closes.csv"
    with path.open("w", newline="") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(["symbol", "date", "nasdaq_close"])
        writer.writerows(sorted(rows))
    (destination / "receipts.json").write_text(
        json.dumps(
            dict(sources=receipts, csv_sha256=sha256(path.read_bytes()).hexdigest()),
            indent=2,
        )
        + "\n"
    )


def validate(rows):
    if len(rows) != len(SYMBOLS) * len(DATES) or {(s, d) for s, d, _ in rows} != {
        (s, d) for s in SYMBOLS for d in DATES
    }:
        raise ValueError("missing or duplicate Nasdaq observation")
    marks = {}
    for s in SYMBOLS:
        with gzip.open(HERE.parent / "data" / "source" / f"{s}.json.gz", "rt") as f:
            marks[s] = {d: c for d, c, _, _ in json.load(f)["bars"]}
    worst = max(abs(c / marks[s][d] - 1) * 10000 for s, d, c in rows)
    # Nasdaq retains fractional-cent prints. The vendor can round to cents
    # with a small representation error when reporting binary floats.
    if max(abs(c - marks[s][d]) for s, d, c in rows) > 0.0051:
        raise ValueError(f"Sources differ by more than half a cent: {worst} bps")
    return worst


def check(folder):
    path = folder / "nasdaq_closes.csv"
    metadata = json.loads((folder / "receipts.json").read_text())
    if sha256(path.read_bytes()).hexdigest() != metadata["csv_sha256"]:
        raise ValueError("pinned quote extract hash mismatch")
    with path.open() as f:
        rows = [
            (row["symbol"], row["date"], float(row["nasdaq_close"]))
            for row in csv.DictReader(f)
        ]
    print(
        f"Verified {len(rows)} historical closes, largest difference {validate(rows):.6f} bp."
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--fetch", type=Path, help="save to a new directory")
    args = p.parse_args()
    if args.fetch:
        fetch(args.fetch)
    check(args.fetch or HERE / "quote_check")
