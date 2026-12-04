"""Archive price responses. Use split-aware prices and total-return observation marks."""

import gzip, json, time
from concurrent.futures import ThreadPoolExecutor
import pandas as pd
import requests
from common import CACHE, OUT, write_json


def fetch(s, interval="1d"):
    key = s.replace("/", "-").replace(".", "-")
    path = CACHE / interval / (key + ".json.gz")
    if path.exists():
        return path
    start = "2020-12-01" if interval == "1d" else "2026-10-09"
    ts = [int(pd.Timestamp(a, tz="UTC").timestamp()) for a in (start, "2026-12-04")]
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{key}"
    for attempt in range(3):
        try:
            response = requests.get(
                url,
                params=dict(
                    period1=ts[0], period2=ts[1], interval=interval, events="div,splits"
                ),
                headers={"User-Agent": "Mozilla/5.0"},
                timeout=12,
            )
            if response.status_code == 404:
                return archived(key, path) if interval == "1d" else None
            response.raise_for_status()
            r = response.json()["chart"]["result"][0]
            if (
                r["meta"]["currency"] != "USD"
                or r["meta"]["symbol"] != key
                or not r.get("timestamp")
            ):
                return None
            path.parent.mkdir(exist_ok=True, parents=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_bytes(gzip.compress(response.content, compresslevel=1, mtime=0))
            tmp.replace(path)
            return path
        except (requests.RequestException, ValueError, IndexError, TypeError, KeyError):
            time.sleep(attempt + 0.1)
    return None


def archived(key, path):
    try:
        r = requests.get(
            "https://api.stockanalysis.com/api/symbol/s/" + key + "/history",
            params={"range": "10Y", "period": "Daily"},
            timeout=12,
        )
        r.raise_for_status()
        data = r.json().get("data")
        if (
            not isinstance(data, list)
            or not data
            or not {"t", "o", "c", "v"} <= set(data[0])
        ):
            return None
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_bytes(gzip.compress(r.content, compresslevel=1, mtime=0))
        return path
    except (ValueError, requests.RequestException):
        return None


def bars(s, interval="1d"):
    key = s.replace("/", "-").replace(".", "-")
    path = CACHE / interval / (key + ".json.gz")
    if not path.exists():
        return pd.DataFrame()
    obj = json.loads(gzip.decompress(path.read_bytes()))
    if "chart" not in obj:
        f = (
            pd.DataFrame(obj["data"])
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
        f.index = pd.to_datetime(f.index)
        f = f[~f.index.duplicated()].loc["2020-12-01":"2026-12-03"].copy()
        for c in ("open", "high", "low", "close", "volume"):
            f[c] = pd.to_numeric(f[c], errors="coerce")
        f["raw_open"] = f.open
        f["raw_close"] = f.close
        f["unit"] = 1.0
        f["move"] = f.close.pct_change(fill_method=None)
        f["dollar_vol"] = f.close * f.volume
        factor = (
            pd.to_numeric(f.get("adj", f.close), errors="coerce").fillna(f.close)
            / f.close
        )
        for c in ("open", "high", "low", "close"):
            f[c] *= factor
        return f
    r = obj["chart"]["result"][0]
    idx = pd.to_datetime(r["timestamp"], unit="s", utc=True).tz_convert(
        "America/New_York"
    )
    f = pd.DataFrame(r["indicators"]["quote"][0], index=idx)
    if interval != "1d":
        return f.between_time("09:30", "15:55").sort_index()
    f.index = idx.tz_localize(None).normalize()
    f = f[~f.index.duplicated(keep="last")].copy()
    unit = pd.Series(1.0, index=f.index)
    for event in r.get("events", {}).get("splits", {}).values():
        date = (
            pd.Timestamp(event["date"], unit="s", tz="UTC")
            .tz_convert("America/New_York")
            .tz_localize(None)
            .normalize()
        )
        unit.loc[unit.index < date] *= event["numerator"] / event["denominator"]
    f["unit"] = unit
    f["raw_open"] = f.open * unit
    f["raw_close"] = f.close * unit
    f["dollar_vol"] = f.close * f.volume
    f["move"] = f.close.pct_change(fill_method=None)
    adj = r["indicators"]["adjclose"][0]["adjclose"]
    factor = (
        pd.Series(adj, index=idx.tz_localize(None).normalize()).groupby(level=0).last()
        / f.close
    )
    for c in ("open", "high", "low", "close"):
        f[c] *= factor
    return f


def get_daily(s):
    fetch(s)
    return bars(s)


if __name__ == "__main__":
    f = pd.read_csv(OUT / "shortlists.csv.gz")
    for interval, names in [
        (
            "1d",
            set(f.symbol)
            | {"SPY", "QQQ", "NVDL", "NVDD", "TQQQ", "SQQQ", "CONL", "CONI"},
        ),
        ("5m", set(f[f.day >= "2026-10-08"].symbol) | {"SPY"}),
    ]:
        ordered = sorted(names)
        with ThreadPoolExecutor(8) as ex:
            result = list(ex.map(lambda s: bool(fetch(s, interval)), ordered))
        write_json(OUT / (interval + "_coverage.json"), dict(zip(ordered, result)))
        print(interval, len(ordered), sum(result), flush=True)
