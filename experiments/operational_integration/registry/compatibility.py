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


def prepare(root, *, compatible=True):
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
    if compatible:
        # A dependency update requires an explicit new, reproducible release.
        subprocess.run(
            ["git", "apply", "--whitespace=error-all", "-"],
            input=source("HEAD", PATCH),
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
        legacy_capture = source(BASE, "experiments/phase_v/registry/capture.py")
        legacy = (release / "capture.py").read_bytes() == legacy_capture
        build = prepare(root, compatible=(action == "install" or not legacy))
        if {f.name for f in release.iterdir() if f.is_file()} != set(FILES):
            raise ValueError("decision release has an unexpected member")
        for name in FILES:
            actual = (release / name).read_bytes()
            expected = (
                source(BASE, "experiments/phase_v/registry/" + name)
                if legacy
                else (build / name).read_bytes()
            )
            if actual != expected or (release / name).is_symlink():
                raise ValueError("installed decision release differs: " + name)
        if action == "install":
            subprocess.run(
                [sys.executable, "-B", str(build / "install.py")], check=True
            )
            return
        receipt = json.loads(
            subprocess.check_output(
                [sys.executable, "-B", str(root / "evidence/operations.py")]
            )
        )
        receipt["input_adapter"] = (
            "original" if legacy else "verified standalone risk notices"
        )
        receipt["baseline_commit"] = BASE
        receipt["files_verified"] = len(FILES)
        receipt["capture_sha256"] = hashlib.sha256(
            (release / "capture.py").read_bytes()
        ).hexdigest()
        if not legacy:
            receipt["adapter_commit"] = subprocess.check_output(
                ["git", "-C", str(ROOT), "log", "-1", "--format=%H", "--", PATCH],
                text=True,
            ).strip()
        return receipt


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("install", "verify"))
    os.umask(0o077)
    receipt = operate(parser.parse_args().action)
    if receipt:
        print(json.dumps(receipt, sort_keys=True))
