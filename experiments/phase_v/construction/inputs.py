"""Archive the observed stock opens and corroborate the Phase III closing marks."""

import argparse
import hashlib
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
STOCKS = HERE.parents[1] / "phase_iii/stocks"
P2 = HERE.parents[1] / "phase_ii/data"
DATA = HERE / "data"
RESULT = HERE / "results"
sys.path.insert(0, str(STOCKS))
from sources import dump, get


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def archive_one(item):
    symbol, meta = item
    url = meta["url"]
    if symbol == "WBA":
        import requests

        r = requests.get(url, timeout=40, headers={"User-Agent": "Mozilla/5.0"})
        r.raise_for_status()
        raw = r.content
        frame = pd.DataFrame(json.loads(raw)["data"]).rename(
            columns={"t": "date", "o": "open", "c": "reference_close"}
        )
    else:
        raw = get(url)
        result = json.loads(raw)["chart"]["result"][0]
        assert result["meta"]["symbol"] == symbol
        quote = result["indicators"]["quote"][0]
        dates = (
            pd.to_datetime(result["timestamp"], unit="s", utc=True)
            .tz_convert("America/New_York")
            .normalize()
            .tz_localize(None)
        )
        frame = pd.DataFrame(
            {"date": dates, "open": quote["open"], "reference_close": quote["close"]}
        )
    frame["date"] = pd.to_datetime(frame.date)
    frame = frame[["date", "open", "reference_close"]].assign(symbol=symbol)
    return frame, {
        "symbol": symbol,
        "url": url,
        "response_sha256": hashlib.sha256(raw).hexdigest(),
    }


def fetch():
    DATA.mkdir(exist_ok=True)
    quotes = pd.read_csv(STOCKS / "data/quote.csv.gz", parse_dates=["date"])
    sources = json.loads((STOCKS / "data/manifest.json").read_text())["sources"]
    items = [(s, sources["quote." + s]) for s in sorted(quotes.symbol.unique())]
    responses = []
    frames = []
    with ThreadPoolExecutor(max_workers=5) as pool:
        for frame, source in pool.map(archive_one, items):
            frames.append(frame)
            responses.append(source)
    merged = quotes.merge(
        pd.concat(frames), on=["symbol", "date"], how="left", validate="1:1"
    )
    relative = (merged.reference_close / merged.close - 1).abs()
    # A changed denomination is harmless to within-day open / close ratio, but
    # a changed historical print requires disclosure and exclusion.
    merged["verified"] = (relative < 0.0003) & (merged.open > 0)
    merged["open"] = (merged.open / merged.reference_close * merged.close).where(
        merged.verified
    )
    checks = (
        merged.assign(close_difference_bp=relative * 10000)
        .groupby("symbol")
        .agg(
            rows=("date", "size"),
            verified_rows=("verified", "sum"),
            max_close_difference_bp=("close_difference_bp", "max"),
        )
    )
    dump(
        merged[["date", "symbol", "open", "reference_close", "verified"]],
        DATA / "opens.csv.gz",
    )
    dump(checks, DATA / "open_checks.csv", index=True)
    inherited = [
        STOCKS / f
        for f in [
            "data/quote.csv.gz",
            "data/corporate_actions.csv.gz",
            "results/signals.csv.gz",
            "results/valuation_signals.csv.gz",
        ]
    ] + [
        P2 / "source/SH.json.gz",
        P2 / "source/SPY.json.gz",
        P2 / "rates.csv.gz",
        STOCKS / "sources.py",
    ]
    files = {
        str(p.relative_to(HERE.parents[2])): digest(p)
        for p in inherited + [DATA / "opens.csv.gz", DATA / "open_checks.csv"]
    }
    (DATA / "manifest.json").write_text(
        json.dumps(
            dict(
                utc=datetime.now(timezone.utc).isoformat(),
                files=files,
                sources=responses,
            ),
            indent=2,
        )
        + "\n"
    )


def verify():
    manifest = json.loads((DATA / "manifest.json").read_text())
    for name, expected in manifest["files"].items():
        if digest(HERE.parents[2] / name) != expected:
            raise ValueError(f"input digest changed: {name}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--fetch", action="store_true")
    if parser.parse_args().fetch:
        fetch()
    verify()
