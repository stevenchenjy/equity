"""Build a date-bounded Phase II panel from frozen public source extracts."""

import argparse
import csv
import gzip
import json
import math
import sys
import tempfile
from datetime import UTC, date, datetime
from hashlib import sha256
from io import StringIO
from itertools import pairwise
from pathlib import Path
from urllib.parse import urlencode

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from experiments.multi_strategy import market_data as previous

SYMBOLS = (
    "SPY",
    "QQQ",
    "IEF",
    "GLD",
    "TQQQ",
    "SQQQ",
    "SH",
    "IWD",
    "IWF",
    "TLT",
    "IWM",
    "EFA",
    "EEM",
)
GEARED = {"TQQQ", "SQQQ", "SH"}
START = "2005-01-01"
END = "2026-11-30"
CALENDAR = "78632e6b47a17aafe3e2075d4ca2f734c6a0f486454e6ff93d0ff243d7600107"
SPLITS_URL = "https://accounts.profunds.com/etfdata/etf_splits.csv"
PRICE_HEADER = ["date", "close", "adjclose", "volume"]


def urls():
    query = urlencode(
        dict(
            period1=1104537600,
            period2=1796083200,
            interval="1d",
            events="div,splits,capitalGains",
        )
    )
    check_query = urlencode(
        dict(assetclass="etf", fromdate="2004-12-01", todate="2025-12-31", limit=10000)
    )
    return {
        **{
            s: f"https://query1.finance.yahoo.com/v8/finance/chart/{s}?{query}"
            for s in SYMBOLS
        },
        **{
            f"Nasdaq-{s}": f"https://api.nasdaq.com/api/quote/{s}/historical?{check_query}"
            for s in SYMBOLS
        },
        "H15": previous.FED,
        "ProShares": SPLITS_URL,
    }


def json_bytes(value):
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode()


def extract(name, raw):
    """Retain relevant original fields only. Exclude live quotes and every post-cutoff row."""
    if name.startswith("Nasdaq-"):
        info = json.loads(raw)["data"]
        if info["symbol"] != name.removeprefix("Nasdaq-"):
            raise ValueError(f"{name} wrong instrument")
        rows = {}
        for row in info["tradesTable"]["rows"]:
            if row["date"].startswith("11/") and row["date"].endswith("/2025"):
                day = datetime.strptime(row["date"], "%m/%d/%Y").date().isoformat()
                if day in rows:
                    raise ValueError(f"{name} duplicate observation")
                rows[day] = float(row["close"].replace("$", "").replace(",", ""))
        return json_bytes(rows)
    if name == "H15":
        rows = csv.reader(StringIO(raw.decode("utf-8-sig")))
        for row in rows:
            if row and row[0] == "Time Period":
                index = row.index(previous.FED_SERIES)
                break
        else:
            raise ValueError("H.15 missing series code")
        return json_bytes(
            [
                ["date", previous.FED_SERIES],
                *(
                    [r[0], r[index]]
                    for r in rows
                    if r and previous.RATE_START <= r[0] <= END
                ),
            ]
        )
    if name == "ProShares":
        rows = csv.DictReader(StringIO(raw.decode("utf-8-sig")))
        records = []
        for row in rows:
            if row["Symbol"] not in GEARED:
                continue
            day = datetime.strptime(row["Date of Split"], "%m/%d/%Y").date().isoformat()
            if START <= day <= END:
                records.append({**row, "date": day})
        return json_bytes(records)
    chart = json.loads(raw)["chart"]
    if chart["error"] is not None or len(chart["result"]) != 1:
        raise ValueError(f"{name} invalid chart")
    item = chart["result"][0]
    meta = item["meta"]
    meta = {
        k: meta[k]
        for k in (
            "symbol",
            "currency",
            "instrumentType",
            "exchangeTimezoneName",
            "firstTradeDate",
        )
    }
    quote = item["indicators"]["quote"][0]
    dates = [previous.ny_date(t) for t in item["timestamp"]]
    if not all(START <= day <= END for day in dates):
        raise ValueError(f"{name} unexpected quote outside requested history")
    bars = list(
        zip(
            dates,
            quote["close"],
            item["indicators"]["adjclose"][0]["adjclose"],
            quote["volume"],
            strict=True,
        )
    )
    actions = [
        [previous.ny_date(e["date"]), k, e]
        for k, events in item.get("events", {}).items()
        for e in events.values()
        if START <= previous.ny_date(e["date"]) <= END
    ]
    return json_bytes(
        {"meta": meta, "bar_fields": PRICE_HEADER, "bars": bars, "actions": actions}
    )


def fetch(folder):
    from curl_cffi import requests

    extracts = folder / "source"
    extracts.mkdir(parents=True)
    receipts = {}
    for name, url in urls().items():
        response = requests.get(url, impersonate="chrome", timeout=45)
        response.raise_for_status()
        payload = extract(name, response.content)
        (extracts / f"{name}.json.gz").write_bytes(gzip.compress(payload, mtime=0))
        receipts[name] = {
            "url": url,
            "retrieved_utc": datetime.now(UTC).isoformat(),
            "response_sha256": sha256(response.content).hexdigest(),
            "extract_sha256": sha256(payload).hexdigest(),
        }
    (folder / "receipts.json").write_text(json.dumps(receipts, indent=2) + "\n")


def read_extracts(folder):
    receipts = json.loads((folder / "receipts.json").read_text())
    inputs = {}
    for name, url in urls().items():
        b = gzip.decompress((folder / "source" / f"{name}.json.gz").read_bytes())
        if (
            receipts[name]["url"] != url
            or receipts[name]["extract_sha256"] != sha256(b).hexdigest()
        ):
            raise ValueError(f"{name} source extract identity mismatch")
        inputs[name] = json.loads(b)
    return inputs


def build(folder):
    inputs = read_extracts(folder)
    calendar = [r[0] for r in inputs["SPY"]["bars"]]
    if sha256(("\n".join(calendar) + "\n").encode()).hexdigest() != CALENDAR:
        raise ValueError("SPY differs from external XNYS calendar")
    issuer_splits = {s: {} for s in GEARED}
    for row in inputs["ProShares"]:
        kind, ratio = row["Split Type"], float(row["Ratio"])
        if kind not in ("Forward", "Reverse") or ratio <= 0:
            raise ValueError("invalid issuer split")
        issuer_splits[row["Symbol"]][row["date"]] = (
            1 / ratio if kind == "Reverse" else ratio
        )
    prices, coverage = {}, {}
    for name in SYMBOLS:
        item = inputs[name]
        meta = item["meta"]
        if (
            meta["symbol"],
            meta["currency"],
            meta["instrumentType"],
            meta["exchangeTimezoneName"],
            item["bar_fields"],
        ) != (name, "USD", "ETF", "America/New_York", PRICE_HEADER):
            raise ValueError(f"{name} identity mismatch")
        listing = previous.ny_date(meta["firstTradeDate"])
        bars = item["bars"]
        dates = [r[0] for r in bars]
        if dates != [d for d in calendar if d >= listing]:
            raise ValueError(f"{name} missing or extra market sessions")
        cash_actions = {}
        vendor_splits = {}
        for day, kind, action in item["actions"]:
            if day not in dates or previous.ny_date(action["date"]) != day:
                raise ValueError(f"{name} off-session action")
            if kind == "splits":
                vendor_splits[day] = action["numerator"] / action["denominator"]
            elif kind in ("dividends", "capitalGains"):
                cash_actions[day] = cash_actions.get(day, 0) + action["amount"]
            else:
                raise ValueError(f"{name} unexpected action type")
        if name in GEARED and vendor_splits != issuer_splits[name]:
            raise ValueError(
                f"{name} split dates or ratios differ from issuer: {vendor_splits} vs {issuer_splits[name]}"
            )
        zero_volume = []
        for day, close, adj, volume in bars:
            if not all(
                x is not None and math.isfinite(x) and x > 0 for x in (close, adj)
            ):
                raise ValueError(f"{name} invalid close on {day}")
            if volume is None or not math.isfinite(volume) or volume < 0:
                raise ValueError(f"{name} invalid volume on {day}")
            if volume == 0:
                zero_volume.append(day)
        errors = [
            (
                abs(now[2] / prev[2] - now[1] / (prev[1] - cash_actions.get(now[0], 0)))
                * 10000,
                now[0],
            )
            for prev, now in pairwise(bars)
        ]
        max_error, worst_date = max(errors)
        if any(name != "SQQQ" or day > "2010-04-12" for day in zero_volume):
            raise ValueError(f"{name} unexpected zero-volume observation")
        nasdaq = inputs["Nasdaq-" + name]
        check = {day: close for day, close, _, _ in bars if day.startswith("2025-11-")}
        if set(check) != set(nasdaq):
            raise ValueError(f"{name} Nasdaq spot-check date mismatch")
        cross = max(
            abs(nasdaq[day] / value - 1) * 10000 for day, value in check.items()
        )
        if cross > 1:
            raise ValueError(
                f"{name} Nasdaq November 2025 split-adjusted close mismatch"
            )
        if max_error > 1:
            raise ValueError(
                f"{name} payout reconciliation over one basis point: {max_error:.6f} bp {worst_date}"
            )
        prices[name] = {day: adj for day, _, adj, _ in bars}
        coverage[name] = {
            "first": dates[0],
            "last": dates[-1],
            "sessions": len(dates),
            "cash_distribution_dates": len(cash_actions),
            "nasdaq_2025_11_sessions": len(check),
            "max_nasdaq_close_delta_bps": round(cross, 5),
            "split_ratios": vendor_splits,
            "issuer_split_log_verified": name in GEARED,
            "zero_volume_dates": zero_volume,
            "max_payout_error_bps": round(max_error, 5),
            "worst_reconciliation_date": worst_date,
            "unchanged_adj_close_count": sum(a[2] == b[2] for a, b in pairwise(bars)),
        }
    src_rates = inputs["H15"]
    rates = []
    if src_rates[0] != ["date", previous.FED_SERIES]:
        raise ValueError("wrong H.15 series")
    for day, value in src_rates[1:]:
        if not previous.RATE_START <= day <= END:
            raise ValueError("out-of-bound Fed rate")
        if value in ("", "ND"):
            continue
        rate = float(value) / 100
        if not math.isfinite(rate) or not -0.05 <= rate <= 0.25:
            raise ValueError("unexpected Fed rate")
        rates.append((day, format(rate, ".6f")))
    rate_dates = [x[0] for x in rates]
    gaps = [
        (date.fromisoformat(b) - date.fromisoformat(a)).days
        for a, b in pairwise(rate_dates)
    ]
    if (
        rate_dates != sorted(set(rate_dates))
        or rate_dates[0] != previous.RATE_START
        or rate_dates[-1] != END
        or max(gaps) > 7
    ):
        raise ValueError("incomplete or unordered Fed rates")
    files = {
        "prices.csv.gz": previous.csv_bytes(
            ["date", *SYMBOLS],
            ([d, *[prices[s].get(d, "") for s in SYMBOLS]] for d in calendar),
        ),
        "rates.csv.gz": previous.csv_bytes(["date", "annual_rate"], rates),
    }
    manifest = {
        "calendar_sha256": CALENDAR,
        "sessions": len(calendar),
        "prices": coverage,
        "rates": {
            "first": rate_dates[0],
            "last": rate_dates[-1],
            "observations": len(rates),
            "max_calendar_gap": max(gaps),
        },
        "sha256_uncompressed": {
            name: sha256(raw).hexdigest() for name, raw in files.items()
        },
    }
    manifest["phase_i_overlap"] = overlap(prices, rates)
    return files, manifest


def overlap(prices, rates):
    with gzip.open(previous.BASE / "prices.csv.gz", "rt") as f:
        historical = list(csv.DictReader(f))
    out = {}
    for s in previous.SYMBOLS:
        old = {r["date"]: float(r[s]) for r in historical if r[s]}
        recent = {d: v for d, v in prices[s].items() if d <= previous.END}
        if list(old) != list(recent):
            raise ValueError(f"{s} differs from Phase I coverage")
        err = max(
            abs(recent[b] / recent[a] - old[b] / old[a]) * 10000
            for a, b in pairwise(old)
        )
        if err > 1:
            raise ValueError(f"{s} Phase I returns revised by {err:.6f} bp")
        out[s] = dict(returns=len(old) - 1, max_daily_return_delta_bps=round(err, 5))
    with gzip.open(previous.BASE / "rates.csv.gz", "rt") as f:
        old = [(r["date"], r["annual_rate"]) for r in csv.DictReader(f)]
    if old != [(d, v) for d, v in rates if d <= previous.END]:
        raise ValueError("Phase I rate observations revised")
    return {"prices": out, "matching_rates": len(old)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=HERE / "data")
    parser.add_argument(
        "--fetch",
        action="store_true",
        help="capture a fresh vintage in a new directory",
    )
    args = parser.parse_args()
    if args.fetch:
        if args.data.exists():
            raise ValueError("choose a new --data directory for a fresh vintage")
        args.data.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=args.data.parent) as temp:
            folder = Path(temp) / "snapshot"
            fetch(folder)
            files, manifest = build(folder)
            previous.export(folder, files, manifest)
            folder.rename(args.data)
    else:
        files, manifest = build(args.data)
        for n, b in files.items():
            if gzip.decompress((args.data / n).read_bytes()) != b:
                raise ValueError(f"{n} offline rebuild mismatch")
        if manifest != json.loads((args.data / "manifest.json").read_text()):
            raise ValueError("manifest mismatch")
    print(
        f"Verified {len(SYMBOLS)} ETFs across {manifest['sessions']} sessions and {manifest['rates']['observations']} Treasury observations."
    )


if __name__ == "__main__":
    main()
