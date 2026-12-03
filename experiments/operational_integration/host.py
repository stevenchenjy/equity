"""Audit the six original roles and the separately deployed report service against Git."""

import argparse
from datetime import datetime, UTC
from hashlib import sha256
import json
from pathlib import Path
import plistlib
import subprocess
import os

from experiments.phase_vi.evidence import baseline, isolation
from experiments.phase_vi_hardening.operations import audit as inherited
from experiments.phase_vi_hardening.operations.boundary import (
    frozen_trees,
    registered_prefix,
)
from .operations import deploy


class BoundaryDifference(ValueError):
    def __init__(self, checks):
        self.checks = checks
        failed = [key for key, value in checks.items() if value is False]
        super().__init__("Before/after checks failed: " + ", ".join(failed))


def production_and_neighbors(before, after, new_label):
    if (
        new_label in before["services"]
        or new_label not in after["services"]
        or not after["loaded"].get(new_label)
    ):
        raise ValueError("expected one newly loaded research report service")
    reduced = dict(after)
    for field in ("services", "loaded"):
        reduced[field] = {k: v for k, v in after[field].items() if k != new_label}
    checks = isolation.compare(before, reduced)
    if not all(v for v in checks.values() if isinstance(v, bool)):
        raise BoundaryDifference(checks)
    return checks


def report_service():
    label = deploy.LABEL
    path = Path.home() / "Library/LaunchAgents" / (label + ".plist")
    cfg = plistlib.loads(path.read_bytes())
    release = Path(cfg["WorkingDirectory"])
    m = deploy.verify(release)
    if cfg != deploy.job(deploy.HOME, release, m["files"][deploy.ENTRY]):
        raise ValueError("report service config differs from release")
    proc = subprocess.run(
        ["launchctl", "print", f"gui/{os.getuid()}/{label}"],
        capture_output=True,
        text=True,
        check=True,
    )
    if (
        inherited.loaded_arguments(proc.stdout) != cfg["ProgramArguments"]
        or "run interval = 1800 seconds" not in proc.stdout
        or deploy.loaded_clocks(proc.stdout)
        != tuple((c["Hour"], c["Minute"]) for c in cfg.get("StartCalendarInterval", []))
    ):
        raise ValueError("loaded reporter command or clock differs")
    for name, expected in m["files"].items():
        ref = subprocess.check_output(
            ["git", "show", m["source_commit"] + ":" + name], cwd=inherited.REPO
        )
        if sha256(ref).hexdigest() != expected:
            raise ValueError("report runtime member differs from committed source")
    # File membership belongs to the installed version, including during a staged upgrade.
    listing = subprocess.check_output(
        [
            deploy.PYTHON,
            "-I",
            "-B",
            "-c",
            "import json,sys; sys.path.insert(0,sys.argv[1]); from experiments.operational_integration.operations.deploy import files; print(json.dumps(files()))",
            str(release),
        ],
        cwd=release,
        text=True,
    )
    if set(m["files"]) != set(json.loads(listing)):
        raise ValueError("unexpected report service release membership")
    return {
        "label": label,
        "release_id": release.name,
        "source_commit": m["source_commit"],
        "files_checked": len(m["files"]),
        "cadence_seconds": cfg["StartInterval"],
        "daily_local_triggers": cfg["StartCalendarInterval"],
        "loaded": True,
    }


def run(before=None):
    report = report_service()
    proof = inherited.audit([report["label"]])
    if proof["issues"]:
        raise ValueError("original collector issues: " + str(proof["issues"]))
    result = {
        "checked_utc": datetime.now(UTC).isoformat(),
        "original_collectors": proof,
        "report_service": report,
        "frozen_trees": frozen_trees(),
    }
    if before:
        prod, old, vi = (json.loads(Path(f).read_bytes()) for f in before)
        try:
            result["production"] = production_and_neighbors(
                prod, isolation.snap(), report["label"]
            )
        except BoundaryDifference as exc:
            # Keep the observed facts in stdout even when the CLI must exit nonzero.
            result["production"] = exc.checks
        result["prior_service_continuity"] = baseline.continuity(
            old, baseline.services()
        )
        result["original_vi_registration_and_head"] = list(registered_prefix(vi))
        if not all(
            [
                *result["prior_service_continuity"].values(),
                *result["original_vi_registration_and_head"],
            ]
        ):
            raise ValueError("lost prior registration or record")
    return result


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument(
        "--starting-witnesses", nargs=3, metavar=("PRODUCTION", "SERVICES", "PHASE_VI")
    )
    receipt = run(p.parse_args().starting_witnesses)
    print(json.dumps(receipt, indent=2, sort_keys=True))
    raise SystemExit(
        int(any(v is False for v in receipt.get("production", {}).values()))
    )
