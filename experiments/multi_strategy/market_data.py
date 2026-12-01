"""Build and verify the pinned ETF and Treasury inputs. Only --fetch uses the network."""

import argparse
import csv
import gzip
import itertools
import json
import math
import tempfile
from datetime import UTC, date, datetime
from hashlib import sha256
from io import StringIO
from pathlib import Path
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

BASE = Path(__file__).resolve().parent / "data"
SYMBOLS = ("SPY", "QQQ", "TQQQ", "IEF", "GLD", "SH", "IWD", "IWF")
START = "2005-01-01"
END = "2025-12-31"
RATE_START = "2004-12-01"
NY = ZoneInfo("America/New_York")
# Independent XNYS calendar, exchange_calendars 4.11.3. See DATA.md for the command.
CALENDAR_HASH = "c4c221d615bf825a36a375bc8481e42e4429623520e6b3257ffae56f820ffd77"
FED_SERIES = "RIFLGFCM03_N.B"
FED = (
    "https://www.federalreserve.gov/datadownload/Output.aspx?rel=H15&"
    "series=bf17364827e38702b42a58cf8eaa3f78&lastobs=&from=&to=&"
    "filetype=csv&label=include&layout=seriescolumn"
)


def source_urls():
    query = urlencode(
        {
            "period1": 1104537600,
            "period2": 1767225600,
            "interval": "1d",
            "events": "div,splits,capitalGains",
        }
    )
    return {
        **{
            f"{s}.json": f"https://query1.finance.yahoo.com/v8/finance/chart/{s}?{query}"
            for s in SYMBOLS
        },
        "H15.csv": FED,
    }


def fetch(folder):
    from curl_cffi import requests  # Only required when fetching a fresh vintage.

    if (folder / "manifest.json").exists() or (folder / "raw").exists():
        raise ValueError("Choose an empty destination for a new data vintage")
    (folder / "raw").mkdir(parents=True)
    receipts = {}
    for filename, url in source_urls().items():
        response = requests.get(url, impersonate="chrome", timeout=45)
        response.raise_for_status()
        raw = response.content
        (folder / "raw" / (filename + ".gz")).write_bytes(gzip.compress(raw, mtime=0))
        receipts[filename] = {
            "url": url,
            "sha256": sha256(raw).hexdigest(),
            "retrieved_utc": datetime.now(UTC).isoformat(),
        }
    (folder / "receipts.json").write_text(json.dumps(receipts, indent=2) + "\n")


def ny_date(timestamp):
    return datetime.fromtimestamp(timestamp, NY).date().isoformat()


def csv_bytes(columns, rows):
    buffer = StringIO(newline="")
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(columns)
    writer.writerows(rows)
    return buffer.getvalue().encode()


def parse_etf(raw, symbol):
    chart = json.loads(raw)["chart"]
    if chart["error"] is not None or len(chart["result"]) != 1:
        raise ValueError(f"{symbol} invalid chart response")
    chart = chart["result"][0]
    meta = chart["meta"]
    if (
        meta["symbol"],
        meta["currency"],
        meta["instrumentType"],
        meta["exchangeTimezoneName"],
    ) != (symbol, "USD", "ETF", "America/New_York"):
        raise ValueError(f"{symbol} wrong instrument or timezone")
    days = [ny_date(t) for t in chart["timestamp"]]
    q = chart["indicators"]["quote"][0]
    prices = chart["indicators"]["adjclose"][0]["adjclose"]
    if days != sorted(set(days)) or len(prices) != len(days):
        raise ValueError(f"{symbol} duplicate, unordered or missing dates")
    if not all(START <= day <= END for day in days):
        raise ValueError(f"{symbol} observation outside window")
    for field in [prices, q["close"]]:
        if len(field) != len(days) or not all(
            x is not None and math.isfinite(x) and x > 0 for x in field
        ):
            raise ValueError(f"{symbol} missing or invalid close")
    distributions = {}
    actions = {}
    outside = []
    for kind, records in chart.get("events", {}).items():
        if kind not in {"dividends", "splits", "capitalGains"}:
            raise ValueError(f"{symbol} unknown action {kind}")
        actions[kind] = 0
        for event in records.values():
            day = ny_date(event["date"])
            if day < START or day > END:
                outside.append({"kind": kind, "date": day})
                continue
            actions[kind] += 1
            if day not in days:
                raise ValueError(f"{symbol} off-session action {day}")
            if kind in {"dividends", "capitalGains"}:
                distributions[day] = distributions.get(day, 0) + event["amount"]
    if len(q["volume"]) != len(days) or any(
        volume is None or not math.isfinite(volume) or volume <= 0
        for volume in q["volume"]
    ):
        raise ValueError(f"{symbol} missing or zero volume on a quoted session")
    errors = []
    for i in range(1, len(days)):
        # Yahoo's close is already split-adjusted and its distribution adjustment is backward.
        expected = q["close"][i] / (q["close"][i - 1] - distributions.get(days[i], 0))
        observed = prices[i] / prices[i - 1]
        errors.append((abs(observed - expected) * 10000, days[i]))
    worst = max(errors)
    if worst[0] > 1:
        raise ValueError(
            f"{symbol} distribution reconciliation exceeded one basis point on {worst[1]}"
        )
    stats = {
        "first": days[0],
        "last": days[-1],
        "sessions": len(days),
        "provider_first_trade": ny_date(meta["firstTradeDate"]),
        "actions": actions,
        "excluded_outside_window": outside,
        "zero_volume_sessions": [
            day for day, vol in zip(days, q["volume"], strict=True) if not vol
        ],
        "max_distribution_check_bps": round(worst[0], 5),
        "worst_check_date": worst[1],
        "over_one_bp": [
            {"date": day, "error_bps": round(err, 5)} for err, day in errors if err > 1
        ],
        "unchanged_adjclose_sessions": sum(
            a == b for a, b in itertools.pairwise(prices)
        ),
    }
    return dict(zip(days, prices)), stats


def parse_rates(raw):
    rows = csv.reader(StringIO(raw.decode("utf-8-sig")))
    for row in rows:
        if row and row[0] == "Time Period":
            idx = row.index(FED_SERIES)
            break
    else:
        raise ValueError("Missing Federal Reserve series")
    output = []
    for row in rows:
        if not row or not RATE_START <= row[0] <= END or row[idx] in {"", "ND"}:
            continue
        date.fromisoformat(row[0])
        rate = float(row[idx]) / 100
        if not math.isfinite(rate) or not -0.05 <= rate <= 0.25:
            raise ValueError("Unexpected Treasury yield")
        output.append((row[0], format(rate, ".6f")))
    dates = [x[0] for x in output]
    if not dates or dates != sorted(set(dates)) or dates[0] > START or dates[-1] != END:
        raise ValueError("Incomplete or unordered Treasury series")
    gaps = [
        (date.fromisoformat(b) - date.fromisoformat(a)).days
        for a, b in itertools.pairwise(dates)
    ]
    if max(gaps) > 7:
        raise ValueError("Unexpected Treasury coverage gap")
    return output, {
        "first": dates[0],
        "last": dates[-1],
        "observations": len(dates),
        "max_calendar_gap": max(gaps),
    }


def build(folder):
    receipts = json.loads((folder / "receipts.json").read_text())

    def read(name):
        raw = gzip.decompress((folder / "raw" / (name + ".gz")).read_bytes())
        if (
            sha256(raw).hexdigest() != receipts[name]["sha256"]
            or receipts[name]["url"] != source_urls()[name]
        ):
            raise ValueError(f"{name} receipt mismatch")
        return raw

    series, audit = {}, {}
    for symbol in SYMBOLS:
        series[symbol], audit[symbol] = parse_etf(read(symbol + ".json"), symbol)
    calendar = list(series["SPY"])
    calendar_hash = sha256(("\n".join(calendar) + "\n").encode()).hexdigest()
    if calendar_hash != CALENDAR_HASH:
        raise ValueError("SPY dates disagree with independent XNYS calendar")
    for symbol, col in series.items():
        expected = [
            d
            for d in calendar
            if d >= max(START, audit[symbol]["provider_first_trade"])
        ]
        if list(col) != expected:
            raise ValueError(f"{symbol} missing or extra market session")
    rate_rows, rate_audit = parse_rates(read("H15.csv"))
    rows = ([day] + [series[s].get(day, "") for s in SYMBOLS] for day in calendar)
    files = {
        "prices.csv.gz": csv_bytes(["date", *SYMBOLS], rows),
        "rates.csv.gz": csv_bytes(["date", "annual_rate"], rate_rows),
    }
    hashes = {name: sha256(data).hexdigest() for name, data in files.items()}
    manifest = {
        "sha256_uncompressed": hashes,
        "sessions": len(calendar),
        "calendar_sha256": calendar_hash,
        "prices": audit,
        "rates": rate_audit,
    }
    return files, manifest


def export(folder, files, manifest):
    for name, payload in files.items():
        (folder / name).write_bytes(gzip.compress(payload, mtime=0))
    (folder / "manifest.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n"
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=BASE)
    parser.add_argument(
        "--fetch",
        action="store_true",
        help="Fetch a new vintage to a fresh --data directory",
    )
    parser.add_argument(
        "--rebuild",
        action="store_true",
        help="Rebuild normalized files from saved raw responses",
    )
    args = parser.parse_args()
    if args.fetch:
        destination = args.data.resolve()
        if destination.exists():
            raise ValueError("Choose a new directory for --fetch")
        destination.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=destination.parent) as temporary:
            staging = Path(temporary) / "vintage"
            fetch(staging)
            files, manifest = build(staging)
            export(staging, files, manifest)
            staging.rename(destination)
    else:
        files, manifest = build(args.data)
    if args.rebuild and not args.fetch:
        export(args.data, files, manifest)
    elif not args.fetch:
        for name, payload in files.items():
            if gzip.decompress((args.data / name).read_bytes()) != payload:
                raise ValueError(f"{name} failed offline rebuild")
        if manifest != json.loads((args.data / "manifest.json").read_text()):
            raise ValueError("Data quality manifest failed offline rebuild")
    print(
        f"Verified {len(SYMBOLS)} price series on {manifest['sessions']} sessions; "
        f"{manifest['rates']['observations']} Treasury observations."
    )


if __name__ == "__main__":
    main()
