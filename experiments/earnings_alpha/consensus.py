"""Nasdaq dated results, joined independently to forecasts received before the release."""

import gzip, json, time, threading
from concurrent.futures import ThreadPoolExecutor
import requests, pandas as pd
from paths import CACHE, OUT, csv, dump
from disclosures import numeric

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Origin": "https://www.nasdaq.com",
    "Referer": "https://www.nasdaq.com/",
}


def collect():
    panel = pd.read_csv(CACHE / "panel.csv.gz")
    panel["report_day"] = (
        pd.to_datetime(panel.accepted, utc=True)
        .dt.tz_convert("America/New_York")
        .dt.strftime("%Y-%m-%d")
    )
    days = sorted(set(panel.report_day))
    folder = CACHE / "nasdaq_dates"
    folder.mkdir(exist_ok=True)
    lock = threading.Lock()
    clock = [0.0]
    stop = threading.Event()

    def fetch(d):
        path = folder / (d + ".gz")
        if not path.exists():
            if stop.is_set():
                return d, "rate limit", []
            with lock:
                time.sleep(max(0, 0.27 - (time.monotonic() - clock[0])))
                clock[0] = time.monotonic()
            try:
                r = requests.get(
                    "https://api.nasdaq.com/api/calendar/earnings",
                    params={"date": d},
                    headers=HEADERS,
                    timeout=7,
                )
                if r.status_code == 429:
                    stop.set()
                r.raise_for_status()
                obj = r.json()
                data = obj.get("data") or {}
                if not data.get("asOf") or str(pd.Timestamp(data["asOf"]).date()) != d:
                    return d, "date mismatch", []
                path.write_bytes(gzip.compress(r.content, mtime=0))
            except (requests.RequestException, ValueError):
                return d, "unavailable", []
        data = json.loads(gzip.decompress(path.read_bytes()))["data"]
        rows = []
        for v in data.get("rows") or []:
            if (eps := numeric(v.get("eps"))) is None:
                continue
            rows.append(
                dict(
                    symbol=v["symbol"],
                    report_day=d,
                    actual_vendor_eps=eps,
                    vendor_est=numeric(v.get("epsForecast")),
                    fiscal=v.get("fiscalQuarterEnding"),
                    date_file=path.name,
                )
            )
        return d, "available", rows

    allrows = []
    stats = {}
    with ThreadPoolExecutor(max_workers=8) as pool:
        for d, status, rows in pool.map(fetch, days):
            allrows.extend(rows)
            stats[d] = status
    outcomes = pd.DataFrame(allrows).drop_duplicates(["symbol", "report_day", "fiscal"])
    x = panel.merge(outcomes, on=["symbol", "report_day"])
    x["retrospective_eps_surprise"] = (x.actual_vendor_eps - x.vendor_est) / x.price
    prior = pd.read_csv(CACHE / "estimates.csv.gz")
    y = x[
        [
            "accession",
            "symbol",
            "report_day",
            "accepted",
            "price",
            "actual_vendor_eps",
            "fiscal",
        ]
    ].merge(
        prior,
        left_on=["symbol", "report_day", "fiscal"],
        right_on=["symbol", "day", "fiscal"],
    )
    y = y[pd.to_datetime(y["at"], utc=True) < pd.to_datetime(y.accepted, utc=True)]
    y = y.sort_values("at").drop_duplicates(["accession", "symbol"], keep="last")
    y["vintage_eps_surprise"] = (y.actual_vendor_eps - y.estimate) / y.price
    f = (
        x[
            [
                "accession",
                "symbol",
                "retrospective_eps_surprise",
                "date_file",
                "actual_vendor_eps",
                "vendor_est",
            ]
        ]
        .merge(
            y[
                [
                    "accession",
                    "symbol",
                    "estimate",
                    "vintage_eps_surprise",
                    "analysts",
                    "at",
                    "source",
                ]
            ],
            how="left",
            on=["accession", "symbol"],
        )
        .drop_duplicates(["accession", "symbol"])
    )
    csv(CACHE / "consensus.csv.gz", f)
    dump(
        OUT / "consensus_coverage.json",
        dict(
            requested_dates=len(days),
            available_dates=sum(v == "available" for v in stats.values()),
            historical_vendor_matches=len(f),
            timestamped_estimates=len(y),
            source="https://api.nasdaq.com/api/calendar/earnings",
            unavailable_dates=[k for k, v in stats.items() if v != "available"],
        ),
    )


if __name__ == "__main__":
    collect()
