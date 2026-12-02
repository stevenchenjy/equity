"""Rebuild the registered annual-filing subset and market session observations."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
import sys
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
P3 = HERE.parents[1] / "phase_iii/stocks"
sys.path.insert(0, str(P3))
import sources as prior

DATA = HERE / "data"
CACHE = Path(
    os.environ.get(
        "EQUITY_HYBRID_CACHE",
        Path.home() / "Documents/equity/.research-data-private/phase-v-hybrid-20261202",
    )
)
CUTOFF = "2026-11-30"
REVENUE = [
    "RevenueFromContractWithCustomerExcludingAssessedTax",
    "SalesRevenueNet",
    "Revenues",
]
DURATION = set(
    REVENUE
    + [
        "NetCashProvidedByUsedInOperatingActivities",
        "PaymentsToAcquirePropertyPlantAndEquipment",
        "OperatingIncomeLoss",
        "NetIncomeLoss",
    ]
)
INSTANT = {"Assets", "LiabilitiesCurrent", "StockholdersEquity"}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def extract_annual(symbol, raw):
    obj = json.loads(raw)
    assert obj["cik"] == prior.CIKS[symbol]
    rows = []
    for tag in sorted(DURATION | INSTANT):
        chars = obj["facts"]["us-gaap"].get(tag, {}).get("units", {}).get("USD", [])
        for r in chars:
            if (
                r["form"] != "10-K"
                or not "2017-01-01" <= r["end"] < r["filed"] <= CUTOFF
            ):
                continue
            end = pd.Timestamp(r["end"])
            if (pd.Timestamp(r["filed"]) - end).days > 130:
                continue
            if (
                tag in DURATION
                and not 348 <= (end - pd.Timestamp(r["start"])).days <= 382
            ):
                continue
            rows.append((symbol, r["end"], r["filed"], r["accn"], tag, r["val"]))
    return rows


def fetch(task):
    kind, symbol = task
    if kind == "sec":
        url = f"https://data.sec.gov/api/xbrl/companyfacts/CIK{prior.CIKS[symbol]:010d}.json"
    elif symbol == "WBA":
        url = "https://api.stockanalysis.com/api/symbol/s/WBA/history?range=10Y&period=Daily"
    else:
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?period1=1598486400&period2=1796083200&interval=1d&events=div%2Csplits%2CcapitalGains"
    path = CACHE / f"{kind}_{symbol}.json"
    existing = path.exists()
    if not existing:
        raw = prior.get(url)
    else:
        raw = path.read_bytes()
    manifest = DATA / "manifest.json"
    if manifest.exists():
        sources = json.loads(manifest.read_text())["sources"]
        expected = next(
            r["sha256"]
            for r in sources
            if r["source"] == kind and r["symbol"] == symbol
        )
        if digest(raw) != expected:
            raise ValueError(
                f"Provider vintage differs from frozen {kind}/{symbol}; restore the archived copy"
            )
    if not existing:
        path.write_bytes(raw)
    rec = {
        "source": kind,
        "symbol": symbol,
        "url": url,
        "sha256": digest(raw),
        "bytes": len(raw),
    }
    if kind == "sec":
        return rec, extract_annual(symbol, raw)
    if symbol == "WBA":
        quotes = pd.DataFrame(json.loads(raw)["data"]).rename(
            columns={"t": "date", "o": "open", "c": "close"}
        )
    else:
        res = json.loads(raw)["chart"]["result"][0]
        assert res["meta"]["symbol"] == symbol and res["meta"]["currency"] == "USD"
        q = res["indicators"]["quote"][0]
        dates = (
            pd.to_datetime(res["timestamp"], unit="s", utc=True)
            .tz_convert("America/New_York")
            .strftime("%Y-%m-%d")
        )
        quotes = pd.DataFrame({"date": dates, "open": q["open"], "close": q["close"]})
    quotes["date"] = pd.to_datetime(quotes.date).dt.strftime("%Y-%m-%d")
    quotes = quotes.loc[
        quotes.date.between("2020-08-27", "2024-03-04" if symbol == "WBA" else CUTOFF)
    ].copy()
    assert quotes.date.is_unique and quotes[["open", "close"]].gt(0).all().all()
    return rec, quotes[["date", "open", "close"]].assign(symbol=symbol)


def build():
    DATA.mkdir(exist_ok=True)
    CACHE.mkdir(parents=True, exist_ok=True)
    manifest = DATA / "manifest.json"
    fixed = json.loads(manifest.read_text()) if manifest.exists() else None
    tasks = [("sec", s) for s in sorted(prior.CIKS)]
    tasks += [("quotes", s) for s in sorted(set(prior.CIKS) | set(prior.INITIAL))]
    provenance, annual, quotes = [], [], []
    with ThreadPoolExecutor(max_workers=3) as pool:
        for rec, data in pool.map(fetch, tasks):
            provenance.append(rec)
            if rec["source"] == "sec":
                annual.extend(data)
            else:
                quotes.append(data)
    ann = (
        pd.DataFrame(
            annual, columns=["symbol", "end", "filed", "accession", "tag", "value"]
        )
        .drop_duplicates()
        .sort_values(["symbol", "end", "filed", "tag"])
    )
    if ann.duplicated(["symbol", "end", "filed", "accession", "tag"]).any():
        raise ValueError("Ambiguous original annual tag")
    qt = pd.concat(quotes).sort_values(["symbol", "date"])
    original = pd.read_csv(
        P3 / "data/quote.csv.gz", usecols=["symbol", "date", "close"]
    )
    matched = qt.merge(
        original, on=["date", "symbol"], validate="1:1", suffixes=("", "_prior")
    )
    assert (
        len(matched) == len(qt)
        and (matched.close / matched.close_prior - 1).abs().max() < 0.0001
    )
    files = {}
    for frame, dest in [
        (ann, DATA / "annual_fields.csv.gz"),
        (qt, CACHE / "session_marks.csv.gz"),
    ]:
        tmp = dest.with_name(dest.stem + ".stage.gz")
        prior.dump(frame, tmp)
        value = digest(tmp.read_bytes())
        files[dest.name] = value
        if fixed and value != fixed["files"][dest.name]:
            tmp.unlink()
            raise ValueError(
                f"Frozen input digest changed for {dest.name}; preserve old version"
            )
        # gzip embeds a basename. Always use the same staging basename.
        tmp.replace(dest)
    info = {
        "cutoff": CUTOFF,
        "files": files,
        "sources": provenance,
        "market_rows_verified_against_phase_iii": len(matched),
        "maximum_relative_close_discrepancy": float(
            (matched.close / matched.close_prior - 1).abs().max()
        ),
    }
    if fixed and fixed != info:
        raise ValueError("Source vintage differs; keep the registered manifest")
    if not fixed:
        manifest.write_text(json.dumps(info, indent=2) + "\n")


def verify():
    manifest = json.loads((DATA / "manifest.json").read_text())
    paths = [DATA / "annual_fields.csv.gz"]
    if (CACHE / "session_marks.csv.gz").exists():
        paths.append(CACHE / "session_marks.csv.gz")
    for path in paths:
        if digest(path.read_bytes()) != manifest["files"][path.name]:
            raise ValueError(f"Frozen source digest failure {path}")
    return manifest


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--materialize", action="store_true")
    if cli.parse_args().materialize:
        build()
    else:
        verify()
