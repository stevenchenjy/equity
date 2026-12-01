"""Opt-in acquisition of public reference data, separate from the offline experiment."""

import argparse
import gzip
import hashlib
import io
import json
import re
import zipfile
from pathlib import Path
from urllib.request import Request, urlopen

import numpy as np
import pandas as pd

START = "2004-12-01"
END = "2025-12-31"
URLS = {
    "PPUT": "https://cdn.cboe.com/api/global/us_indices/daily_prices/PPUT_History.csv",
    "BXM": "https://cdn.cboe.com/api/global/us_indices/daily_prices/BXM_History.csv",
    "five": "https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/F-F_Research_Data_5_Factors_2x3_daily_CSV.zip",
    "mom": "https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/F-F_Momentum_Factor_daily_CSV.zip",
}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def french(raw, columns):
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        if len(archive.namelist()) != 1:
            raise ValueError("Ambiguous French archive")
        lines = archive.read(archive.namelist()[0]).decode("ascii").splitlines()
    header = "," + ",".join(columns)
    if sum(line.strip() == header for line in lines) != 1:
        raise ValueError(f"Unexpected factor layout: {header}")
    rows = [line for line in lines if re.match(r"^\d{8},", line)]
    frame = pd.read_csv(io.StringIO("\n".join(rows)), names=["date", *columns], dtype={"date": str})
    frame["date"] = pd.to_datetime(frame["date"], format="%Y%m%d")
    return frame.set_index("date"), lines[0]


def valid(frame):
    if not frame.index.is_monotonic_increasing or frame.index.has_duplicates:
        raise ValueError("Reference dates must be strictly ordered and unique")
    if frame.empty or not np.isfinite(frame.to_numpy(dtype=float)).all():
        raise ValueError("Non-finite or missing publication values")


def prepare(output):
    output.mkdir(parents=True, exist_ok=True)
    if any(output.iterdir()):
        raise FileExistsError("Choose a new, empty directory to compare current publications")
    manifest = {"window": [START, END], "source_sha256": {}, "files": {}}
    tables = {}
    for name, url in URLS.items():
        req = Request(url, headers={"User-Agent": "Equity historical research/1.0"})
        with urlopen(req, timeout=45) as response:
            raw = response.read()
        manifest["source_sha256"][name] = {"url": url, "sha256": sha(raw)}
        if name in ("five", "mom"):
            columns = ["Mkt-RF", "SMB", "HML", "RMW", "CMA", "RF"] if name == "five" else ["Mom"]
            frame, note = french(raw, columns)
            manifest["source_sha256"][name]["vintage"] = note
        else:
            frame = pd.read_csv(io.BytesIO(raw))
            if frame.columns.tolist() != ["DATE", name]:
                raise ValueError("Unexpected index layout")
            frame["DATE"] = pd.to_datetime(frame["DATE"], format="%m/%d/%Y")
            frame = frame.set_index("DATE")
        valid(frame)
        frame = frame.loc[START:END]
        if name in ("five", "mom"):
            # The publisher uses these sentinels for missing observations.
            if frame.isin([-99.99, -999]).any().any():
                raise ValueError("Missing published factor return")
            frame = frame / 100
        elif (frame <= 0).any().any():
            raise ValueError("Index level must be positive")
        tables[name] = frame
    for names, filename in [(("five", "mom"), "factors.csv.gz"), (("PPUT", "BXM"), "option_indices.csv.gz")]:
        first, second = [tables[name] for name in names]
        if not first.index.equals(second.index):
            raise ValueError(f"Calendar mismatch within {names}")
        table = first.join(second)
        valid(table)
        text = table.to_csv(index_label="date", float_format="%.7f", lineterminator="\n").encode("ascii")
        # Explicit gzip header avoids embedding a local path or wall clock.
        compressed = io.BytesIO()
        with gzip.GzipFile(fileobj=compressed, mode="wb", filename="", mtime=0) as stream:
            stream.write(text)
        data = compressed.getvalue()
        (output / filename).write_bytes(data)
        manifest["files"][filename] = {"rows": len(table), "first": str(table.index[0].date()),
                                       "last": str(table.index[-1].date()), "sha256": sha(data)}
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path, help="New directory for downloaded reference snapshot")
    prepare(parser.parse_args().output)
