"""Restore the registered Phase IV account vintage into an ephemeral, owner-only directory."""

import hashlib
import json
import os
import plistlib
import sqlite3
import subprocess
import tempfile
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
BASE = "0b63379f"
STATE = Path.home() / "Library/Application Support/EquityAccountResearch"
LABEL = "org.equity.research.local-account-evidence-v1"
VINTAGE = "2026-12-01"
TABLES = (
    "baseline",
    "blobs",
    "facts",
    "parsed",
    "pending_inputs",
    "runs",
    "snapshot_supplements",
    "sources",
)
OUTPUTS = (
    "ACCOUNT_REPORT.md",
    "additional_crosschecks.json",
    "combined.json",
    "combined_snapshots.json",
    "coverage.json",
    "intervals.json",
    "observations.json",
)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def git_bytes(relative):
    return subprocess.check_output(
        ["/usr/bin/git", "-C", str(ROOT), "show", BASE + ":" + relative]
    )


def check_restore():
    before = datetime.now(UTC).isoformat()
    plist = Path.home() / "Library/LaunchAgents" / (LABEL + ".plist")
    args = plistlib.loads(plist.read_bytes())["ProgramArguments"]
    executable, script = Path(args[0]), Path(args[1])
    if (
        script.name != "capture.py"
        or script.parent.parent.resolve() != (STATE / "releases").resolve()
    ):
        raise ValueError("Unexpected installed account executable")
    bundle = {}
    for name in ("capture.py", "measurement.py", "sources.py"):
        raw = (script.parent / name).read_bytes()
        if raw != git_bytes("experiments/phase_iv/account/" + name):
            raise ValueError("Prior account release differs from Git")
        bundle[name] = raw
    release = sha(b"".join(k.encode() + b"\0" + v for k, v in bundle.items()))
    if release != script.parent.name:
        raise ValueError("Account registration bundle mismatch")
    snapshot = STATE / "vintages" / (VINTAGE + ".sqlite3")
    checksum = snapshot.with_suffix(".sha256")
    initial = sha(snapshot.read_bytes())
    if initial != checksum.read_text().strip():
        raise ValueError("Original private vintage digest mismatch")
    live_before = sha((STATE / "performance.sqlite3").read_bytes())
    with tempfile.TemporaryDirectory(prefix="equity-private-restore-") as tmp:
        work = Path(tmp).resolve()
        target = work / "restored"
        empty_runtime = work / "empty-runtime"
        empty_runtime.mkdir(mode=0o700)
        if (
            any((p / ".git").exists() for p in [work, *work.parents])
            or work.stat().st_mode & 0o077
        ):
            raise ValueError("Private scratch location required")
        proc = subprocess.run(
            [
                str(executable),
                "-B",
                str(script),
                "--state",
                str(target),
                "--from-vintage",
                str(snapshot),
                "--runtime",
                str(empty_runtime),
            ],
            cwd=work,
            env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
            capture_output=True,
        )
        if proc.returncode:
            raise ValueError(
                "Isolated account restore failed; private stderr suppressed"
            )
        db = sqlite3.connect(
            (target / "performance.sqlite3").as_uri() + "?mode=ro", uri=True
        )
        try:
            db.execute("PRAGMA query_only=ON")
            db.execute(
                "ATTACH DATABASE ? AS archived",
                (snapshot.as_uri() + "?mode=ro&immutable=1",),
            )
            db.execute("BEGIN")
            for name in TABLES:
                if (
                    db.execute(
                        f"SELECT 1 FROM (SELECT * FROM main.{name} EXCEPT SELECT * FROM archived.{name}) LIMIT 1"
                    ).fetchone()
                    or db.execute(
                        f"SELECT 1 FROM (SELECT * FROM archived.{name} EXCEPT SELECT * FROM main.{name}) LIMIT 1"
                    ).fetchone()
                ):
                    raise ValueError("Restored table differs from frozen input")
            if db.execute("PRAGMA quick_check").fetchone() != ("ok",) or list(
                db.execute("PRAGMA foreign_key_check")
            ):
                raise ValueError("Restored database failed integrity checks")
            for digest, raw in db.execute("SELECT hash,body FROM blobs"):
                if sha(raw) != digest:
                    raise ValueError("Restored protected source hash mismatch")
            rebuilt = target / "phase_iii"
            expected = dict(db.execute("SELECT name,hash FROM baseline"))
            names = sorted(p.name for p in rebuilt.iterdir() if p.is_file())
            if any(
                name not in expected
                or sha((rebuilt / name).read_bytes()) != expected[name]
                for name in names
            ):
                raise ValueError(
                    "Restored predecessor artifact does not match original private bytes"
                )
        finally:
            db.close()
        counts = json.loads(git_bytes("experiments/phase_iv/account/coverage.json"))
        if (
            json.loads((target / "coverage.json").read_bytes()) != counts
            or len(names) != counts["phase_iii_full_outputs_preserved"]
        ):
            raise ValueError(
                "Restored public coverage differs from Phase IV closing evidence"
            )
        # Current material can legitimately differ after another collection. The pinned comparison above is authoritative.
        same = sum(
            (STATE / name).is_file()
            and (STATE / name).read_bytes() == (target / name).read_bytes()
            for name in OUTPUTS
        )
        if any(
            p.is_symlink() or p.stat().st_mode & 0o077
            for p in target.rglob("*")
            if p.is_file()
        ):
            raise ValueError("Restored artifact permissions are insufficient")
    if (
        work.exists()
        or sha(snapshot.read_bytes()) != initial
        or checksum.read_text().strip() != initial
    ):
        raise ValueError("Cleanup or source checkpoint verification failed")
    return dict(
        checked_from_utc=before,
        checked_through_utc=datetime.now(UTC).isoformat(),
        vintage_date=VINTAGE,
        installed_account_release_sha256=release,
        installed_source_matches_pinned_commit=BASE,
        sample="real authorized historical account checkpoint, restored offline",
        fresh_private_directory=True,
        temporary_copy_removed=True,
        collector_command="capture.py --state NEW_PRIVATE_DIR --from-vintage EXISTING_CHECKPOINT --runtime EMPTY_PRIVATE_DIR",
        no_collection_mode=True,
        source_vintage_digest_verified_before_and_after=True,
        original_live_db_bytes_same_at_both_checks=live_before
        == sha((STATE / "performance.sqlite3").read_bytes()),
        data_tables_compared_bidirectionally=len(TABLES),
        database_integrity_and_blob_digests_verified=True,
        outputs_with_owner_only_permissions=True,
        archived_prior_phase_outputs_verified=len(names),
        rebuilt_summary_matches_original_committed_redacted_coverage=True,
        private_reports_compared_to_current_copy=len(OUTPUTS),
        private_reports_identical_to_current_copy=same,
        interpretation="Local logical recovery and report regeneration for a single frozen vintage. Private records stayed on the host. External backup, lost-host recovery and continuous brokerage coverage remain untested.",
    )


if __name__ == "__main__":
    print(json.dumps(check_restore(), sort_keys=True, indent=2))
