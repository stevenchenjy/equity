"""Inventory the tracked Phase I/II source, specification, evidence and outputs."""

import csv
import gzip
import hashlib
import io
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[3]
OUT = Path(__file__).with_name("parent_inventory.csv")


def inventory():
    scope = ["experiments/multi_strategy", "experiments/phase_ii"]
    files = subprocess.check_output(
        ["git", "ls-tree", "-rz", "--name-only", "60fa457c", "--", *scope], cwd=ROOT
    )
    rows = []
    for field in files.decode().split("\0"):
        if not field:
            continue
        path = ROOT / field
        raw = path.read_bytes()
        if field.endswith((".csv", ".csv.gz")):
            content = gzip.decompress(raw) if field.endswith(".gz") else raw
            data = csv.reader(io.StringIO(content.decode("utf-8-sig")))
            columns = next(data, [])
            rows.append(
                [
                    field,
                    hashlib.sha256(raw).hexdigest(),
                    sum(1 for _ in data),
                    "|".join(columns),
                ]
            )
        else:
            rows.append([field, hashlib.sha256(raw).hexdigest(), "", ""])
    with OUT.open("w") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(["parent_path", "sha256", "data_rows", "columns"])
        writer.writerows(rows)


if __name__ == "__main__":
    inventory()
