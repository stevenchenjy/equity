"""Pin public Cboe benchmark observations to the declared observed-history cutoff."""

import argparse
from datetime import datetime, timezone
import hashlib
import io
import json
from pathlib import Path
import sys
from urllib.request import Request, urlopen

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from shared import save

DATA = Path(__file__).resolve().parent / "data"
URLS = {
    s: f"https://cdn.cboe.com/api/global/us_indices/daily_prices/{s}_History.csv"
    for s in ["PUT", "VIX", "BXM"]
}
CUTOFF = "2026-11-30"


def fetch(path):
    path.mkdir(exist_ok=True, parents=True)
    if any(path.iterdir()):
        raise ValueError("A new vintage requires an empty destination")
    refs = {}
    for name, url in URLS.items():
        with urlopen(
            Request(url, headers={"User-Agent": "Mozilla/5.0 Equity offline study"}),
            timeout=35,
        ) as response:
            raw = response.read()
        src = pd.read_csv(io.BytesIO(raw))
        src.columns = src.columns.str.strip().str.upper()
        date = pd.to_datetime(src["DATE"], format="mixed")
        value = "CLOSE" if "CLOSE" in src else name
        series = pd.to_numeric(src[value], errors="raise").set_axis(date).sort_index()
        series = series.loc["2004-12-01":CUTOFF].rename(name).rename_axis("date")
        if series.index.has_duplicates or series.isna().any() or (series <= 0).any():
            raise ValueError(f"invalid {name} feed")
        target = path / f"{name}.csv.gz"
        save(series.to_frame(), target, index=True)
        refs[name] = dict(
            url=url,
            columns=list(src),
            source_sha256=hashlib.sha256(raw).hexdigest(),
            pinned_sha256=hashlib.sha256(target.read_bytes()).hexdigest(),
            rows=len(series),
            first=str(series.index.min().date()),
            last=str(series.index.max().date()),
            retrieved_utc=datetime.now(timezone.utc).isoformat(),
        )
    (path / "manifest.json").write_text(
        json.dumps(refs, indent=2, sort_keys=True) + "\n"
    )


def load(path=DATA):
    manifest = json.loads((path / "manifest.json").read_text())
    values = {}
    for name, info in manifest.items():
        f = path / f"{name}.csv.gz"
        if hashlib.sha256(f.read_bytes()).hexdigest() != info["pinned_sha256"]:
            raise ValueError("source identity mismatch")
        values[name] = pd.read_csv(f, index_col="date", parse_dates=True)[name]
    return pd.DataFrame(values)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fetch", type=Path)
    args = parser.parse_args()
    if args.fetch:
        fetch(args.fetch)
    print(load(args.fetch or DATA).count())
