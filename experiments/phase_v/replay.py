"""Offline checks for all public study outputs and, optionally, authorized private aggregates."""

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
STUDIES = {
    "hybrid": ("study.py",),
    "construction": ("entry.py", "funded.py"),
    "instruments": ("compare.py",),
}


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run(private):
    counts = {}
    hashes = {}
    with tempfile.TemporaryDirectory() as tmp:
        for section, scripts in STUDIES.items():
            out = Path(tmp) / section
            for script in scripts:
                subprocess.run(
                    [sys.executable, script, "--out", str(out)],
                    cwd=HERE / section,
                    check=True,
                    stdout=sys.stderr,
                )
            saved = HERE / section / "results"
            expected = {f.name: digest(f) for f in saved.iterdir() if f.is_file()}
            actual = {f.name: digest(f) for f in out.iterdir() if f.is_file()}
            if actual != expected:
                differences = sorted(
                    k
                    for k in set(actual) | set(expected)
                    if actual.get(k) != expected.get(k)
                )
                raise ValueError(
                    section + " replay differences: " + ", ".join(differences)
                )
            counts[section] = len(actual)
            hashes[section] = actual
        if private:
            receipt = Path(tmp) / "private.json"
            subprocess.run(
                [sys.executable, "verify.py", "--receipt", str(receipt)],
                cwd=HERE / "history",
                check=True,
                stdout=sys.stderr,
            )
            verified = json.loads(receipt.read_bytes())
            hashes["history"] = verified["aggregate_artifacts_sha256"]
            counts["history"] = len(hashes["history"])
            if not verified["account_coverage_identical"]:
                raise ValueError("account replay differs")
            counts["account"] = 1
            hashes["account"] = {
                "coverage.json": digest(HERE / "account/coverage.json")
            }
    return dict(artifact_counts=counts, sha256=hashes)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--with-private", action="store_true")
    print(json.dumps(run(p.parse_args().with_private), indent=2, sort_keys=True))
