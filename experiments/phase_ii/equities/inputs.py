"""Build a pinned 2014–25 eight-bank price and as-filed fundamentals snapshot."""

import argparse
import gzip
import hashlib
import io
import json
import time
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
P1 = HERE.parents[1] / "multi_strategy"
CONF = json.loads((HERE / "protocol.json").read_text())
START, END = "2014-01-02", "2025-12-31"
VENDOR_SYMBOL = {"BK": "BNY"}  # Issuer-announced ticker rename on May 21, 2026, after the sample.
TAGS = ["NetIncomeLoss", "StockholdersEquity"]
NEW_YORK = ZoneInfo("America/New_York")


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def date_et(x):
    return datetime.fromtimestamp(x, NEW_YORK).date().isoformat()


def write_gz(path, raw):
    with path.open("wb") as target:
        with gzip.GzipFile(fileobj=target, mode="wb", mtime=0, filename="") as compressed:
            compressed.write(raw)


def clean_prices(raw, symbol, dates):
    chart = json.loads(raw)["chart"]
    if chart["error"] or len(chart["result"]) != 1:
        raise ValueError(f"{symbol}: incomplete chart")
    obj = chart["result"][0]
    meta = obj["meta"]
    if (meta["symbol"], meta["currency"], meta["instrumentType"], meta["exchangeTimezoneName"]) != (
        VENDOR_SYMBOL.get(symbol, symbol), "USD", "EQUITY", "America/New_York"
    ):
        raise ValueError(f"{symbol}: instrument identity")
    observed = pd.DatetimeIndex(pd.to_datetime([date_et(x) for x in obj["timestamp"]]), name="date")
    if not observed.equals(dates):
        raise ValueError(f"{symbol}: incomplete exchange session coverage")
    quote = obj["indicators"]["quote"][0]
    panel = pd.DataFrame({"close": quote["close"], "adjclose": obj["indicators"]["adjclose"][0]["adjclose"],
                          "volume": quote["volume"]}, index=observed)
    if not np.isfinite(panel).all().all() or (panel <= 0).any().any():
        raise ValueError(f"{symbol}: invalid close, adjusted close or volume")
    panel["dividend"] = 0.0
    for kind, events in obj.get("events", {}).items():
        if kind not in ["dividends", "splits", "capitalGains"]:
            raise ValueError(f"{symbol}: unclassified event {kind}")
        for event in events.values():
            day = pd.Timestamp(date_et(event["date"]))
            if day not in observed:
                raise ValueError(f"{symbol}: off-session corporate action")
            if kind != "splits":
                panel.loc[day, "dividend"] += event["amount"]
    expected = panel.close / (panel.close.shift() - panel.dividend)
    error = ((panel.adjclose / panel.adjclose.shift() - expected).abs() * 10000).iloc[1:]
    if error.max() > 1:
        raise ValueError(f"{symbol}: total-return adjustment discrepancy {error.idxmax()} {error.max():.4f}bp")
    return panel, {"max_return_check_bps": round(float(error.max()), 5),
                   "consecutive_unchanged": int(panel.adjclose.diff().eq(0).sum()),
                   "corporate_actions": {k:len(v) for k,v in obj.get("events", {}).items()}}


def annual_rows(source, tag, cik, *, cutoff=END):
    if (source["tag"], source["cik"], source["taxonomy"]) != (tag, cik, "us-gaap"):
        raise ValueError("SEC concept identity mismatch")
    rows = []
    for r in source["units"]["USD"]:
        if r["form"] != "10-K" or not ("2012-01-01" <= r["end"] <= cutoff and r["filed"] <= cutoff):
            continue
        age = (pd.Timestamp(r["filed"]) - pd.Timestamp(r["end"])).days
        if not 1 <= age <= 120:
            continue
        if tag == "NetIncomeLoss" and not 350 <= (pd.Timestamp(r["end"]) - pd.Timestamp(r["start"])).days <= 380:
            continue
        rows.append((r["end"], r["filed"], r["accn"], r["val"]))
    df = pd.DataFrame(rows, columns=["fiscal_end","filed","accession",tag]).drop_duplicates()
    if df.duplicated(["fiscal_end","filed","accession"]).any():
        raise ValueError("Conflicting original accession-period values")
    return df


def combine_facts(income, equity):
    f = pd.merge(income, equity, on=["fiscal_end","filed","accession"], validate="one_to_one")
    f = f.sort_values(["fiscal_end","filed","accession"]).drop_duplicates("fiscal_end", keep="first")
    if not (f.StockholdersEquity > 0).all():
        raise ValueError("Undefined income-to-equity ratio")
    f["profit_to_equity"] = f.NetIncomeLoss / f.StockholdersEquity
    return f


def sources():
    params = urlencode({"period1":1388620800,"period2":1767225600,"interval":"1d","events":"div,splits,capitalGains"})
    links = {}
    for sym,cik in CONF["ciks"].items():
        links[sym] = f"https://query1.finance.yahoo.com/v8/finance/chart/{VENDOR_SYMBOL.get(sym,sym)}?{params}"
        for tag in TAGS:
            links[f"{sym}.{tag}"] = f"https://data.sec.gov/api/xbrl/companyconcept/CIK{cik:010d}/us-gaap/{tag}.json"
    links["CLLZ"] = "https://cdn.cboe.com/api/global/us_indices/daily_prices/CLLZ_History.csv"
    return links


def fetch(dest):
    from curl_cffi import requests
    if dest.exists() and any(dest.iterdir()):
        raise ValueError("Choose an empty destination for a new vintage")
    dest.mkdir(parents=True, exist_ok=True)
    market = pd.read_csv(P1 / "data/prices.csv.gz", index_col="date", parse_dates=True)
    dates = market.loc[START:END].index
    links = sources()
    journal = {"source_urls":links,"source_sha256":{}, "price_checks":{}, "frozen_files":{}}
    prices, facts, checks = {}, [], []
    def acquire(key):
        for attempt in range(3):
            result = requests.get(links[key], impersonate="chrome", timeout=45)
            if result.status_code == 200:
                break
            time.sleep(1 + attempt)
        result.raise_for_status()
        journal["source_sha256"][key] = sha(result.content)
        time.sleep(0.20)
        return result.content
    for sym,cik in CONF["ciks"].items():
        p, audit = clean_prices(acquire(sym), sym, dates)
        journal["price_checks"][sym] = audit
        prices[sym] = p.adjclose
        checks.append(p.assign(symbol=sym).reset_index())
        tags = [annual_rows(json.loads(acquire(f"{sym}.{tag}")),tag,cik) for tag in TAGS]
        f = combine_facts(*tags)
        facts.append(f.assign(symbol=sym))
    cllz = pd.read_csv(io.BytesIO(acquire("CLLZ")),parse_dates=["DATE"],date_format="%m/%d/%Y")
    cllz = cllz.set_index("DATE").loc[START:END]
    if cllz.index.has_duplicates or not cllz.index.is_monotonic_increasing or not np.isfinite(cllz).all().all() or cllz.le(0).any().any():
        raise ValueError("Invalid CLLZ index data")
    files = {"prices.csv.gz":pd.DataFrame(prices), "fundamentals.csv.gz":pd.concat(facts,ignore_index=True),
             "price_checks.csv.gz":pd.concat(checks,ignore_index=True), "cllz.csv.gz":cllz.rename_axis("date")}
    for name, frame in files.items():
        include_index = name in {"prices.csv.gz","cllz.csv.gz"}
        raw = frame.to_csv(index=include_index, float_format="%.14g", lineterminator="\n").encode()
        write_gz(dest / name, raw)
        journal["frozen_files"][name] = {"sha256_uncompressed":sha(raw),"rows":len(frame)}
    journal["captured_utc"] = datetime.now(UTC).isoformat()
    (dest / "manifest.json").write_text(json.dumps(journal,indent=2,sort_keys=True)+"\n")


def verify(dest):
    j = json.loads((dest / "manifest.json").read_text())
    if j["source_urls"] != sources() or len(j["source_sha256"]) != len(sources()):
        raise ValueError("Unexpected source set")
    for name, meta in j["frozen_files"].items():
        raw = gzip.decompress((dest / name).read_bytes())
        if meta["sha256_uncompressed"] != sha(raw):
            raise ValueError(f"Snapshot mismatch: {name}")
    checks = pd.read_csv(dest / "price_checks.csv.gz",index_col="date",parse_dates=True)
    prices = pd.read_csv(dest / "prices.csv.gz",index_col="date",parse_dates=True)
    expected = pd.read_csv(P1 / "data/prices.csv.gz",index_col="date",parse_dates=True).loc[START:END].index
    if list(prices.columns) != list(CONF["ciks"]) or not prices.index.equals(expected):
        raise ValueError("Bank roster or session calendar changed")
    for sym in prices:
        o = checks[checks.symbol == sym]
        if not o.index.equals(expected) or not np.allclose(o.adjclose,prices[sym],rtol=1e-10):
            raise ValueError("Price validation table mismatch")
        err = (o.adjclose / o.adjclose.shift() - o.close / (o.close.shift() - o.dividend)).abs()
        if err.max()*10000 > 1:
            raise ValueError("Distribution validation failed")
    f = pd.read_csv(dest / "fundamentals.csv.gz")
    for sym in prices:
        part = f[f.symbol == sym]
        if not {f"{y}-12-31" for y in range(2014,2025)}.issubset(set(part.fiscal_end)):
            raise ValueError(f"Missing fiscal year for {sym}")
    return j


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fetch",type=Path, help="Download to a fresh directory. Default uses the frozen offline snapshot")
    args = parser.parse_args()
    if args.fetch:
        fetch(args.fetch)
    snapshot = verify(args.fetch or HERE / "data")
    print("Verified", len(snapshot["source_urls"]), "sources")
