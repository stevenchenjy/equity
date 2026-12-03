"""Register an input-format fix on the existing recommendation job and verify its original ledger."""

import hashlib
import json
import os
from pathlib import Path
import plistlib
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[3]
BASE = "0b63379f3a26bc18a57a78ac2b30334ec5d53364"
LABEL = "local.equity.research.decision-evaluation-v1"
PATCH = "experiments/operational_integration/registry/risk-notice.patch"
FILES = (
    "capture.py",
    "engine.py",
    "evaluate.py",
    "run.py",
    "protocol.json",
    "sectors.json",
    "sector_baskets.json",
    "sector_sources.json",
)


def source(commit, path):
    return subprocess.check_output(
        ["git", "-C", str(ROOT), "show", commit + ":" + path]
    )


def prepare(root, *, revision="HEAD"):
    for folder, names in (
        ("registry", (*FILES, "install.py")),
        ("evidence", ("operations.py",)),
    ):
        dest = root / folder
        dest.mkdir()
        for name in names:
            (dest / name).write_bytes(
                source(BASE, f"experiments/phase_v/{folder}/{name}")
            )
    if revision:
        # A dependency update requires an explicit new, reproducible release.
        subprocess.run(
            ["git", "apply", "--whitespace=error-all", "-"],
            input=source(revision, PATCH),
            cwd=root,
            check=True,
        )
    return root / "registry"


def installed():
    cfg = plistlib.loads(
        (Path.home() / "Library/LaunchAgents" / (LABEL + ".plist")).read_bytes()
    )
    entry = Path(cfg["ProgramArguments"][1])
    expected = (
        Path.home() / "Library/Application Support/EquityDecisionResearch/releases"
    )
    if (
        cfg["Label"] != LABEL
        or entry.name != "run.py"
        or entry.parent.parent != expected
    ):
        raise ValueError("unexpected decision collector registration")
    return entry.parent


def operate(action):
    release = installed()
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp).resolve()
        current = root / "current"
        current.mkdir()
        latest = prepare(current)
        actual_capture = (release / "capture.py").read_bytes()
        tip = subprocess.check_output(
            ["git", "-C", str(ROOT), "log", "--format=%H", "--", PATCH], text=True
        ).splitlines()
        if actual_capture == (latest / "capture.py").read_bytes():
            revision, verified = tip[0], latest
        else:
            for revision in [None, *tip[1:]]:
                previous = root / (revision or "original")
                previous.mkdir()
                verified = prepare(previous, revision=revision)
                if actual_capture == (verified / "capture.py").read_bytes():
                    break
            else:
                raise ValueError("unknown registered decision reader")
        if {f.name for f in release.iterdir() if f.is_file()} != set(FILES):
            raise ValueError("decision release has an unexpected member")
        for name in FILES:
            actual = (release / name).read_bytes()
            expected = (verified / name).read_bytes()
            if actual != expected or (release / name).is_symlink():
                raise ValueError("installed decision release differs: " + name)
        if action == "install":
            subprocess.run(
                [sys.executable, "-B", str(latest / "install.py")], check=True
            )
            return
        receipt = json.loads(
            subprocess.check_output(
                [sys.executable, "-B", str(verified.parent / "evidence/operations.py")]
            )
        )
        receipt["input_adapter"] = (
            "verified non-decision notice adapter" if revision else "original"
        )
        receipt["baseline_commit"] = BASE
        receipt["files_verified"] = len(FILES)
        receipt["capture_sha256"] = hashlib.sha256(
            (release / "capture.py").read_bytes()
        ).hexdigest()
        if revision:
            receipt["adapter_commit"] = revision
        return receipt


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("install", "verify"))
    os.umask(0o077)
    receipt = operate(parser.parse_args().action)
    if receipt:
        print(json.dumps(receipt, sort_keys=True))
