"""Read immutable archived US stock bars; fetch public supplemental bars only on request."""

from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import argparse
import os
import json
import time
import pandas as pd

HERE = Path(__file__).resolve().parent
EX = HERE.parent
BASE = Path(os.environ.get("EQUITY_RESEARCH_ARCHIVE", HERE.parents[2]))
OLD = BASE / ".research-data-private/phase-v-hybrid-20261202"
CACHE = BASE / ".research-data-private/active-stocks-20261203"
OUT = Path(
    os.environ.get("EQUITY_STOCK_RESULTS", BASE / "stock-trading-20261203/results")
)
DOW = EX / "phase_iii/stocks/data"
THEMES = ["AMD", "IONQ", "COIN", "RIOT"]
PRODUCTS = ["NVDL", "NVDD", "CONL", "CONI"]
BENCH = ["SPY", "QQQ"]
END = "2026-11-30"
INITIAL = pd.read_csv(DOW / "initial.csv").set_index("symbol").sector.to_dict()
CHANGES = pd.read_csv(DOW / "changes.csv")
NAMES = sorted(set(INITIAL) | set(CHANGES.added))


def members(day):
    group = INITIAL.copy()
    if day >= "2023-03-20":
        group["V"] = "XLF"
    for r in CHANGES.itertuples():
        if r.date <= day:
            group.pop(r.removed)
            group[r.added] = r.sector
    return group


def file_for(s, interval):
    if interval == "1d" and s in NAMES:
        return OLD / f"quotes_{s}.json"
    return CACHE / f"{interval}_{s}.json"


def url(s, interval):
    start = "2020-08-27" if interval == "1d" else "2026-10-09"
    a, b = [int(pd.Timestamp(x, tz="UTC").timestamp()) for x in (start, "2026-12-01")]
    return f"https://query1.finance.yahoo.com/v8/finance/chart/{s}?period1={a}&period2={b}&interval={interval}&events=div%2Csplits"


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def acquire():
    import requests

    CACHE.mkdir(parents=True, exist_ok=True)
    requests_list = [(s, "1d") for s in NAMES + THEMES + PRODUCTS + BENCH]
    requests_list += [(s, "5m") for s in sorted(set(members(END)) | set(BENCH))]
    old = {
        r["symbol"]: r
        for r in json.loads((EX / "phase_v/hybrid/data/manifest.json").read_text())[
            "sources"
        ]
        if r["source"] == "quotes"
    }

    def one(task):
        s, interval = task
        path = file_for(s, interval)
        if not path.exists():
            if path.parent == OLD:
                raise FileNotFoundError(path)
            for n in range(3):
                try:
                    res = requests.get(
                        url(s, interval),
                        headers={"User-Agent": "Mozilla/5.0"},
                        timeout=25,
                    )
                    res.raise_for_status()
                    assert res.json()["chart"]["result"][0]["meta"]["symbol"] == s
                    path.write_bytes(res.content)
                    break
                except Exception:
                    if n == 2:
                        raise
                    time.sleep(n + 1)
        h = digest(path)
        if path.parent == OLD and h != old[s]["sha256"]:
            raise ValueError(s)
        return dict(
            symbol=s,
            interval=interval,
            sha256=h,
            url=old[s]["url"] if path.parent == OLD else url(s, interval),
        )

    rows = list(ThreadPoolExecutor(max_workers=4).map(one, requests_list))
    manifest = HERE / "sources.json"
    if manifest.exists() and json.loads(manifest.read_text()) != rows:
        raise ValueError("The retrieved vintage differs from the saved source manifest")
    manifest.write_text(json.dumps(rows, indent=2) + "\n")


def bars(s, interval="1d"):
    j = json.loads(file_for(s, interval).read_text())
    if s == "WBA":
        d = (
            pd.DataFrame(j["data"])
            .rename(
                columns=dict(
                    t="date",
                    o="open",
                    h="high",
                    l="low",
                    c="close",
                    a="adj",
                    v="volume",
                )
            )
            .set_index("date")
            .sort_index()
        )
        d.index = pd.to_datetime(d.index)
        d["unit"] = 1.0
    else:
        r = j["chart"]["result"][0]
        assert r["meta"]["symbol"] == s and r["meta"]["currency"] == "USD"
        idx = pd.to_datetime(r["timestamp"], unit="s", utc=True).tz_convert(
            "America/New_York"
        )
        d = pd.DataFrame(r["indicators"]["quote"][0], index=idx)
        if interval == "5m":
            return d.between_time("09:30", "15:55").dropna().sort_index()
        d.index = idx.tz_localize(None).normalize()
        d["adj"] = r["indicators"]["adjclose"][0]["adjclose"]
        d["unit"] = 1.0
        for event in r.get("events", {}).get("splits", {}).values():
            effective = (
                pd.Timestamp(event["date"], unit="s", tz="UTC")
                .tz_convert("America/New_York")
                .tz_localize(None)
                .normalize()
            )
            d.loc[d.index < effective, "unit"] *= (
                event["numerator"] / event["denominator"]
            )
    d = d.loc[:END].copy()
    if not d.index.is_unique or not d.index.is_monotonic_increasing:
        raise ValueError(s)
    # Preserve total-return marks in one basis and historical share prices in another.
    d["raw"] = d.close * d.unit
    d["dollar_vol"] = d.close * d.volume
    d["raw_open"] = d.open * d.unit
    d["raw_close"] = d["raw"]
    factor = d.adj / d.close
    for col in ("open", "high", "low", "close"):
        d[col] *= factor
    return d


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--fetch", action="store_true", required=True)
    if parser.parse_args().fetch:
        acquire()
