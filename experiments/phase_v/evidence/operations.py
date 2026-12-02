"""Read-only audit of the installed private recommendation collector."""

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import plistlib
import re
import sqlite3
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "registry"))
from engine import HOME, canonical, verify
from install import LABEL, FILES


def receipt():
    path = Path.home() / "Library/LaunchAgents" / (LABEL + ".plist")
    plist = plistlib.loads(path.read_bytes())
    proc = subprocess.run(
        ["/bin/launchctl", "print", f"gui/{os.getuid()}/{LABEL}"],
        capture_output=True,
        text=True,
        check=True,
    )
    data = proc.stdout

    def number(key):
        m = re.search(r"^\s*" + key + r" = (\d+)", data, re.M)
        if not m:
            raise ValueError("unavailable service field " + key)
        return int(m[1])

    program = Path(plist["ProgramArguments"][1])
    expected = {
        p: hashlib.sha256((HERE.parent / "registry" / p).read_bytes()).hexdigest()
        for p in FILES
    }
    installed = {
        p: hashlib.sha256((program.parent / p).read_bytes()).hexdigest() for p in FILES
    }
    current = hashlib.sha256(canonical(expected).encode()).hexdigest()
    if not (
        expected == installed
        and program.parent == HOME / "releases" / current
        and str(program) in data
    ):
        raise ValueError("installed and audited code differ")
    db = sqlite3.connect((HOME / "ledger.sqlite3").as_uri() + "?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    try:
        count, head = verify(db)
        original = db.execute(
            "SELECT sealed,body,hash FROM ledger WHERE kind='inception'"
        ).fetchone()
    finally:
        db.close()
    recent = json.loads((HOME / "last_run.json").read_bytes())
    if (
        head != recent["chain_head"]
        or json.loads(original["body"])["protocol_sha256"] != expected["protocol.json"]
    ):
        raise ValueError("receipt differs from verified evidence")
    attempt = json.loads((HOME / "last_attempt.json").read_bytes())
    if attempt["status"] != "ok" or attempt["finished_utc"] != recent["finished_utc"]:
        raise ValueError("latest service attempt is partial or failed")
    checked = datetime.now(timezone.utc)
    age = (checked - datetime.fromisoformat(recent["finished_utc"])).total_seconds()
    if (
        age < 0
        or age > 2 * plist["StartInterval"]
        or recent["input_and_price_errors"]
        or number("last exit code")
    ):
        raise ValueError("service has no recent successful cycle")
    return dict(
        checked_utc=checked.isoformat(),
        label=LABEL,
        release_id=current,
        release_verified=True,
        run_interval_seconds=plist["StartInterval"],
        runs_in_this_load=number("runs"),
        last_exit_code=number("last exit code"),
        last_completed_utc=recent["finished_utc"],
        source_and_price_errors=recent["input_and_price_errors"],
        chain_verified=True,
        verified_rows=count,
        head=head,
        inception_utc=original["sealed"],
        inception_digest=original["hash"],
        decisions=recent["decisions"],
        checkpoint_outcomes=recent["checkpoint_outcomes"],
        source_cohorts=recent["source_cohorts"],
        capture_cohorts=recent["capture_cohorts"],
        custody="local private user account",
        requires_logged_in_user=True,
    )


if __name__ == "__main__":
    print(json.dumps(receipt(), indent=2))
