"""Read-only boundary audit. Publish only counts, equality flags, and public code identifiers."""

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

PROD = Path.home() / "LocalRuntime/equity"
AGENTS = Path.home() / "Library/LaunchAgents"
HOLDINGS = [
    "05_risk_and_positions/current_positions.local.csv",
    "05_risk_and_positions/manual_account_snapshot.local.json",
    "06_execution_records/manual_executions.local.csv",
    "06_execution_records/chase_transactions.local.csv",
]


def command(*args):
    return subprocess.run(args, capture_output=True, text=True)


def snap():
    def sha(path):
        return hashlib.sha256(path.read_bytes()).hexdigest()

    jobs = {
        p.stem: sha(p)
        for p in AGENTS.glob("*.plist")
        if "equity" in p.name.lower() and "phase-vi" not in p.name
    }
    loaded = {
        label: command(
            "/bin/launchctl", "print", f"gui/{os.getuid()}/{label}"
        ).returncode
        == 0
        for label in jobs
    }
    cron = command("/usr/bin/crontab", "-l")
    return dict(
        utc=datetime.now(timezone.utc).isoformat(),
        production_head=command(
            "git", "-C", str(PROD), "rev-parse", "HEAD"
        ).stdout.strip(),
        production_clean=not command(
            "git", "-C", str(PROD), "status", "--porcelain"
        ).stdout.strip(),
        protected_files={n: sha(PROD / n) for n in HOLDINGS},
        services=jobs,
        loaded=loaded,
        cron=hashlib.sha256((str(cron.returncode) + cron.stdout).encode()).hexdigest(),
    )


def compare(before, after):
    return dict(
        before_utc=before["utc"],
        after_utc=after["utc"],
        production_head=after["production_head"],
        production_head_unchanged=before["production_head"]
        == after["production_head"]
        == "0b68725d34e807b675cc9238f5659153eb0aed22",
        production_clean=before["production_clean"] and after["production_clean"],
        existing_job_count=len(before["services"]),
        existing_job_files_unchanged=before["services"] == after["services"],
        existing_jobs_loaded_unchanged=before["loaded"] == after["loaded"],
        crontab_unchanged=before["cron"] == after["cron"],
        protected_file_count=len(before["protected_files"]),
        recorded_positions_and_execution_inputs_unchanged=before["protected_files"]
        == after["protected_files"],
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--baseline", type=Path, required=True)
    p.add_argument("--compare", action="store_true")
    args = p.parse_args()
    if args.compare:
        print(
            json.dumps(compare(json.loads(args.baseline.read_text()), snap()), indent=2)
        )
    else:
        with open(
            args.baseline, "x", opener=lambda path, flags: os.open(path, flags, 0o600)
        ) as f:
            json.dump(snap(), f)
