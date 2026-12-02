"""Audit the existing collectors read-only. The optional output is an as-of receipt."""

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import plistlib
import subprocess

from witness import ANCHOR_HASH, LABEL, DEST, ROOT, SCRIPT_DIR, audit, registered

HERE = Path(__file__).resolve().parent
PARENT = HERE.parents[1] / "phase_iii/forward"
TAG = "# equity-research-phase-iv-nasdaq-witness"


def run():
    sh = registered(SCRIPT_DIR)
    now = sh.wall()
    records = sh.read_chain(ROOT / "state")
    archived = sh.read_chain(DEST)
    if records != archived:
        raise ValueError("live and independently copied ledger not yet synchronized")
    baseline = json.loads((PARENT / "receipts/activation.json").read_text())
    plist = Path(baseline["plist_path"]).read_bytes()
    cfg = plistlib.loads(plist)
    if (
        hashlib.sha256(plist).hexdigest() != baseline["plist_sha256"]
        or cfg["ProgramArguments"] != baseline["program"]
    ):
        raise ValueError("original scheduler or release changed")
    gui = subprocess.check_output(
        ["/bin/launchctl", "print", f"gui/{os.getuid()}/{LABEL}"], text=True
    )
    system = subprocess.check_output(
        ["/bin/launchctl", "print", "system/com.vix.cron"], text=True
    )
    cron = subprocess.check_output(["/usr/bin/crontab", "-l"], text=True)
    receipt = json.loads((DEST / "last_scheduled.json").read_text())
    implementation = hashlib.sha256((HERE / "witness.py").read_bytes()).hexdigest()
    scheduled_lines = [t for t in cron.splitlines() if t.endswith(TAG)]
    release_active = len(scheduled_lines) == 1 and implementation in scheduled_lines[0]

    def field(text, key):
        return next(
            (
                l.strip().split(" = ", 1)[1]
                for l in text.splitlines()
                if l.strip().startswith(key + " = ")
            ),
            None,
        )

    return {
        "checked_utc": now.isoformat(),
        "main_job_label": LABEL,
        "registered_commit": sh.COMMIT,
        "frozen_specification_sha256": sh.SPEC_HASH,
        "original_plist_matches_activation": True,
        "original_collector_sha256": hashlib.sha256(
            (SCRIPT_DIR / "shadow.py").read_bytes()
        ).hexdigest(),
        "anchor_envelope_sha256": ANCHOR_HASH,
        "primary_horizon_sessions": 126,
        "original_job_runs": int(field(gui, "runs")),
        "original_job_last_exit": field(gui, "last exit code"),
        "cron_domain": field(system, "domain"),
        "cron_state": field(system, "state"),
        "one_witness_entry_for_this_release": release_active,
        "system_scheduler_receipt": receipt,
        "current_witness_version_seen_in_scheduled_run": receipt.get("witness_sha256")
        == implementation,
        "calendar": sh.SPEC["checkpoints"],
        "next_planned": sh.summary(records, now)["next_record"],
        "primary_ledger": audit(records, sh, now),
        "mirror_identical": True,
        "sealed_public_sources": len(
            {r["sha256"] for env in records for r in env["record"]["sources"].values()}
        ),
        "earliest_source_utc": min(
            r["observed_utc"]
            for env in records
            for r in env["record"]["sources"].values()
        ),
        "last_record_seal_utc": records[-1]["record"]["sealed_utc"],
        "personal_account_or_broker_data": False,
        "physical_logout_tested": False,
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", type=Path)
    args = p.parse_args()
    data = json.dumps(run(), indent=2, sort_keys=True) + "\n"
    if args.out:
        args.out.write_text(data)
    else:
        print(data, end="")
