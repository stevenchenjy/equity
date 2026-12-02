"""Pin public outcome prices and SEC results-announcement filing receipts locally."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
import gzip
import re
from pathlib import Path
from urllib.parse import quote

from archive import C, D, P, E, AX, PLANS, RUNTIME, DEFAULT, Reader, digest, safe

SECTORS = {
    "Technology": "XLK",
    "Industrials": "XLI",
    "Real Estate": "XLRE",
    "Communication Services": "XLC",
    "Consumer Discretionary": "XLY",
    "Consumer Staples": "XLP",
    "Energy": "XLE",
    "Utilities": "XLU",
    "Health Care": "XLV",
    "Financials": "XLF",
    "Materials": "XLB",
}


def symbols(r):
    r.manifest.update(json.loads((r.root / "recovered.json").read_text()))
    selected = {
        x["ticker"]
        for x in (
            json.loads(l)
            for l in r.raw(C + "recommendation_snapshots.local.jsonl").splitlines()
        )
    }
    for key in r.paths(C + "opportunities.local/assessments/") + r.paths(
        D + "company_valuation_observations.local/"
    ):
        d = r.obj(key)
        selected.add(d.get("ticker") or d["projection"]["ticker"])
    for key in [C + "thesis_dossiers.local.json", PLANS]:
        selected.update(x["ticker"] for x in r.obj(key)["records"])
    for key in r.paths(P) + r.paths(E + "sent_decisions.local/"):
        if key.endswith("/manifest.json"):
            continue
        d = r.obj(key)
        cap = d.get("capital_decision", d)
        selected.update(
            x["ticker"] for x in cap.get("decisions", []) if x.get("ticker")
        )
    selected.update(
        x["ticker"]
        for x in r.csv(AX + "confirmed_execution_report.csv")
        if x["order_status"] == "filled"
    )
    for key in r.paths(E + "sent_decisions.local/"):
        d = r.obj(key)
        for section in ["held_positions", "watch_candidates"]:
            selected.update(x["ticker"] for x in d.get(section, []) if x.get("ticker"))
    return sorted(selected | {"SPY"} | set(SECTORS.values()))


def fetch_one(args):
    from curl_cffi import requests

    sym, folder = args
    # Yahoo daily chart in UTC bounds comfortably beyond the final NY close but before Dec 2.
    start = int(datetime(2026, 7, 1, tzinfo=timezone.utc).timestamp())
    end = int(datetime(2026, 12, 2, tzinfo=timezone.utc).timestamp())
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{quote(sym)}?period1={start}&period2={end}&interval=1d&events=div%2Csplits&includeAdjustedClose=true"
    last_error = ""
    for host in ("query1", "query2", "query1"):
        try:
            result = requests.get(
                url.replace("query1", host), impersonate="chrome", timeout=20
            )
            result.raise_for_status()
            data = result.json()["chart"]["result"][0]
            if (
                data["meta"]["symbol"].upper() != sym
                or data["meta"]["currency"] != "USD"
            ):
                raise ValueError("identity or currency mismatch")
            body = result.content
            path = folder / (sym + ".json.gz")
            path.write_bytes(gzip.compress(body, mtime=0))
            return sym, {
                "sha256": digest(body),
                "url": url.replace("query1", host),
                "bars": len(data["timestamp"]),
            }
        except Exception as exc:
            last_error = type(exc).__name__
    return sym, {"unavailable": last_error, "url": url}


def freeze(state, runtime):
    r = Reader(state)
    folder = state / "quotes_july"
    folder.mkdir(exist_ok=True)
    if (state / "quotes_july.json").exists():
        raise ValueError("vintage already exists")
    with ThreadPoolExecutor(max_workers=6) as ex:
        docs = dict(ex.map(fetch_one, [(x, folder) for x in symbols(r)]))
    (state / "quotes_july.json").write_text(
        json.dumps(docs, indent=2, sort_keys=True) + "\n"
    )
    corp = []
    sources = {}
    for path in sorted(
        (runtime / "02_filings/companyfacts_snapshots.local").glob(
            "*/submissions-*.json"
        )
    ):
        raw = path.read_bytes()
        sha = digest(raw)
        if path.stem.split("-")[-1] != sha:
            raise ValueError("SEC source digest")
        d = json.loads(raw)
        recent = d["filings"]["recent"]
        tickers = d.get("tickers", [])
        for i, form in enumerate(recent["form"]):
            stamp = recent["acceptanceDateTime"][i]
            if (
                form in ["8-K", "8-K/A"]
                and "2.02" in re.split(r"[,; ]+", recent["items"][i])
                and "2026-08-01" <= stamp[:10] <= "2026-12-01"
            ):
                corp.extend(
                    (sym, stamp, recent["accessionNumber"][i], sha) for sym in tickers
                )
                sources[sha] = str(path.relative_to(runtime))
    raw = json.dumps(
        {"rows": sorted(set(corp)), "input_files": sources}, sort_keys=True
    ).encode()
    (state / "sec_items.json.gz").write_bytes(gzip.compress(raw, mtime=0))
    (state / "sec_items.sha256").write_text(digest(raw) + "\n")


if __name__ == "__main__":
    a = argparse.ArgumentParser()
    a.add_argument("--state", type=Path, default=DEFAULT)
    a.add_argument("--runtime", type=Path, default=RUNTIME)
    args = a.parse_args()
    freeze(safe(args.state), args.runtime)
