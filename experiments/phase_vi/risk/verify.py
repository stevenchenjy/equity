"""Regenerate every frozen risk table in isolation and check reproducibility."""

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent


def verify():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        for name in ["profiles", "funding", "stress"]:
            subprocess.run(
                [sys.executable, str(HERE / (name + ".py")), "--out", str(root)],
                check=True,
            )
        actual = {p.name for p in root.iterdir()}
        expected = {p.name for p in (HERE / "results").iterdir()}
        if actual != expected:
            raise ValueError("Different output membership")
        reports = {}
        for name in sorted(expected):
            raw = (root / name).read_bytes()
            if raw != (HERE / "results" / name).read_bytes():
                raise ValueError("Different replay: " + name)
            reports[name] = hashlib.sha256(raw).hexdigest()
    repo = HERE.parents[2]
    names = [
        "experiments/phase_ii/data/prices.csv.gz",
        "experiments/phase_ii/data/rates.csv.gz",
        "experiments/phase_v/construction/data/manifest.json",
        "experiments/phase_v/construction/results/allocation_summary.csv",
    ]
    inputs = {k: hashlib.sha256((repo / k).read_bytes()).hexdigest() for k in names}
    return {
        "primary_inputs_sha256": inputs,
        "artifacts_checked": len(reports),
        "sha256": reports,
        "profile_protocol_sha256": hashlib.sha256(
            (HERE / "protocol.json").read_bytes()
        ).hexdigest(),
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--receipt", type=Path)
    args = p.parse_args()
    s = json.dumps(verify(), sort_keys=True, indent=2) + "\n"
    if args.receipt:
        args.receipt.write_text(s)
    else:
        print(s, end="")
