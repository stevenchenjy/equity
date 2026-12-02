"""Read-only predecessor evidence and isolated public-market receipt checks."""

import argparse
import gzip
import hashlib
import json
import os
import plistlib
import sqlite3
import stat
import subprocess
import sys
from datetime import UTC, date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
EXP = ROOT / "experiments"
BASE = "fb12ff5e"
PHASES = ("multi_strategy", "phase_ii", "phase_iii", "phase_iv", "phase_v")
ACCOUNT_JOB = "org.equity.research.local-account-evidence-v1"
SYMBOLS = ("GLD", "IEF", "QQQ", "SH", "SPY", "TQQQ")


def utc():
    return datetime.now(UTC).isoformat()


def run(*args, cwd=ROOT):
    return subprocess.check_output(args, cwd=cwd)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def trees():
    revision = run("git", "rev-parse", BASE).decode().strip()
    summary = {}
    for phase in PHASES:
        directory = "experiments/" + phase
        reference = run("git", "rev-parse", revision + ":" + directory).decode().strip()
        current = run("git", "rev-parse", "HEAD:" + directory).decode().strip()
        if reference != current:
            raise ValueError("Changed committed predecessor: " + directory)
        dirty = run(
            "git", "status", "--porcelain=v1", "--untracked-files=all", "--", directory
        )
        if dirty.strip():
            raise ValueError("Changed worktree predecessor: " + directory)
        manifest = []
        records = run("git", "ls-tree", "-r", "-z", revision, "--", directory)
        for entry in records.split(b"\0"):
            if not entry:
                continue
            header, rawpath = entry.split(b"\t", 1)
            mode, kind, blob = header.decode().split(" ")
            rel = os.fsdecode(rawpath)
            p = ROOT / rel
            if kind != "blob" or mode not in ("100644", "100755", "120000"):
                raise ValueError("Unexpected inherited tree object")
            flags = p.lstat().st_mode
            actual_mode = (
                "120000"
                if stat.S_ISLNK(flags)
                else "100755"
                if flags & stat.S_IXUSR
                else "100644"
            )
            data = os.fsencode(os.readlink(p)) if mode == "120000" else p.read_bytes()
            digest = hashlib.sha1(
                b"blob " + str(len(data)).encode() + b"\0" + data
            ).hexdigest()
            if (actual_mode, digest) != (mode, blob):
                raise ValueError("Predecessor bytes or mode changed: " + rel)
            manifest.append((mode, rel, sha(data)))
        summary[phase] = dict(
            tree=reference,
            tracked_blobs=len(manifest),
            path_mode_content_sha256=sha(
                json.dumps(manifest, separators=(",", ":")).encode()
            ),
        )
    forward = EXP / "phase_iii/forward"
    original = json.loads((forward / "receipts/activation.json").read_bytes())
    spec = json.loads((forward / "specification.json").read_bytes())
    frozen = {
        **spec["source_sha256"],
        "phase_iii/forward/specification.json": original["spec_sha256"],
        "phase_iii/forward/shadow.py": sha((forward / "shadow.py").read_bytes()),
    }
    for rel, expected in frozen.items():
        if sha((EXP / rel).read_bytes()) != expected:
            raise ValueError("Frozen Nasdaq dependency mismatch: " + rel)
    bundle = sha(json.dumps(frozen, sort_keys=True).encode())
    if bundle != original["bundle_sha256"]:
        raise ValueError("Frozen Nasdaq release identity changed")
    return dict(
        checked_utc=utc(),
        base_commit=revision,
        phases=summary,
        Nasdaq_release_sha256=bundle,
        Nasdaq_registration_commit=original["registration"],
        Nasdaq_bundle_members_sha256=frozen,
    )


def services():
    # Both subprocesses use the maintained readers. Never invoke a collection or retention command.
    q = json.loads(
        run(sys.executable, "-B", "run.py", "verify", cwd=EXP / "phase_v/registry")
    )
    n = json.loads(run(sys.executable, "-B", "audit.py", cwd=EXP / "phase_iv/forward"))
    label = ACCOUNT_JOB
    raw = (Path.home() / "Library/LaunchAgents" / (label + ".plist")).read_bytes()
    p = plistlib.loads(raw)
    job = run("/bin/launchctl", "print", f"gui/{os.getuid()}/{label}").decode()
    exit_code = next(
        (
            l.strip().split(" = ")[-1]
            for l in job.splitlines()
            if l.strip().startswith("last exit code = ")
        ),
        None,
    )
    registry = {
        k: q[k]
        for k in (
            "inception_utc",
            "verified_rows",
            "verified_head",
            "decisions",
            "checkpoint_outcomes",
            "frozen_market_marks",
        )
    }
    attempt = q.get("latest_attempt") or {}
    registry["latest_attempt"] = {
        k: attempt.get(k) for k in ("finished_utc", "status", "input_and_price_errors")
    }
    nasdaq = {
        k: n[k]
        for k in (
            "checked_utc",
            "primary_ledger",
            "frozen_specification_sha256",
            "current_witness_version_seen_in_scheduled_run",
            "original_plist_matches_activation",
            "registered_commit",
            "anchor_envelope_sha256",
            "original_collector_sha256",
            "last_record_seal_utc",
            "primary_horizon_sessions",
            "calendar",
            "next_planned",
            "sealed_public_sources",
            "mirror_identical",
        )
    }
    return dict(
        read_finished_utc=utc(),
        registry=registry,
        nasdaq=nasdaq,
        account_scheduler=dict(
            label=label,
            loaded=True,
            plist_sha256=sha(raw),
            daily_local=p["StartCalendarInterval"],
            run_at_load=p["RunAtLoad"],
            last_exit=exit_code,
        ),
    )


def continuity(before, after):
    """Allow normal appends while checking that the previous observed ledger prefix survives."""
    dbpath = (
        Path.home()
        / "Library/Application Support/EquityDecisionResearch/ledger.sqlite3"
    )
    db = sqlite3.connect(dbpath.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        seq = before["registry"]["verified_rows"]
        r = db.execute("SELECT hash FROM ledger WHERE seq=?", (seq,)).fetchone()
    finally:
        db.close()
    if (
        not r
        or r[0] != before["registry"]["verified_head"]
        or after["registry"]["verified_rows"] < seq
    ):
        raise ValueError("Previous verified Phase V prefix missing")
    shadow = Path.home() / "Library/Application Support/EquityNasdaqShadow/state/ledger"
    head = before["nasdaq"]["primary_ledger"]["head"]
    if not any(
        json.loads(p.read_bytes())["sha256"] == head for p in shadow.glob("*.json")
    ):
        raise ValueError("Previous verified Nasdaq prefix missing")
    if (
        before["account_scheduler"]["plist_sha256"]
        != after["account_scheduler"]["plist_sha256"]
    ):
        raise ValueError("Existing account scheduler changed")
    return dict(
        prior_phase_v_verified_prefix_present=True,
        prior_nasdaq_verified_prefix_present=True,
        account_scheduler_plist_unchanged=True,
    )


def quotes(day, cache, previous=None):
    from experiments.phase_vi.shadow.market import facts, fetch_market

    cache = cache.expanduser().resolve()
    if cache.is_relative_to(ROOT):
        raise ValueError("Use a private market-byte cache outside the checkout")
    if previous is None:
        from experiments.phase_vi.shadow.common import last_due

        if day > last_due(datetime.now(UTC)):
            raise ValueError("Use a completed, due session")
        os.umask(0o077)
        cache.mkdir(mode=0o700, parents=True, exist_ok=True)
        started = utc()
        found, errors = fetch_market(cache, set(SYMBOLS), day)
        if errors or set(found) != set(SYMBOLS):
            raise ValueError("Incomplete public smoke: " + ", ".join(sorted(errors)))
        previous = {
            s: {
                k: v[k]
                for k in (
                    "mark_asof",
                    "available_at",
                    "sha256",
                    "volume",
                    "mark",
                    "daily_return",
                    "session",
                )
            }
            for s, v in found.items()
        }
    else:
        started = utc()
    if set(previous) != set(SYMBOLS):
        raise ValueError("Missing identities from quote receipt")
    for symbol, sample in previous.items():
        raw = gzip.decompress(
            (cache / "public_sources" / (sample["sha256"] + ".json.gz")).read_bytes()
        )
        data = facts(raw, symbol, day, datetime.fromisoformat(sample["available_at"]))
        if any(data[k] != v for k, v in sample.items()):
            raise ValueError("Reparsed public source differs for " + symbol)
    return dict(
        read_started_utc=started,
        read_finished_utc=utc(),
        session=day.isoformat(),
        source_endpoint="https://query1.finance.yahoo.com/v8/finance/chart/{symbol}",
        observations=previous,
    )


def inherited_tests():
    """Run each predecessor section with the import root documented by that section."""
    import re
    from concurrent.futures import ThreadPoolExecutor

    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    env.setdefault(
        "EQUITY_YIELD_CACHE",
        str(
            Path.home()
            / "Documents/equity/.research-data-private/phase-iv-yield-20261201"
        ),
    )
    targets = [
        d
        for name in PHASES
        for d in sorted({p.parent for p in (EXP / name).rglob("test_*.py")})
    ]

    def section(directory):
        args = [
            sys.executable,
            "-B",
            "-m",
            "unittest",
            "discover",
            "-q",
            "-s",
            ".",
            "-p",
            "test_*.py",
        ]
        result = subprocess.run(
            args, cwd=directory, env=env, capture_output=True, text=True
        )
        if result.returncode:
            raise ValueError(
                "Predecessor tests failed: " + str(directory.relative_to(ROOT))
            )
        count = re.search(r"Ran (\d+) tests?", result.stderr)
        skipped = re.search(r"skipped=(\d+)", result.stderr)
        return dict(
            path=str(directory.relative_to(ROOT)),
            ran=int(count[1]),
            skipped=int(skipped[1]) if skipped else 0,
        )

    with ThreadPoolExecutor(max_workers=4) as pool:
        sections = list(pool.map(section, targets))
    return dict(
        checked_utc=utc(),
        sections=sections,
        total=sum(x["ran"] for x in sections),
        skipped=sum(x["skipped"] for x in sections),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("trees")
    commands.add_parser("test-phases")
    commands.add_parser("services")
    pair = commands.add_parser("continuity")
    pair.add_argument("before", type=Path)
    pair.add_argument("after", type=Path)
    for name in ("quotes", "verify-quotes"):
        sub = commands.add_parser(name)
        sub.add_argument("--cache", type=Path, required=True)
        if name == "quotes":
            sub.add_argument("--day", type=date.fromisoformat, required=True)
        else:
            sub.add_argument("receipt", type=Path)
    args = parser.parse_args()
    if args.command == "test-phases":
        output = inherited_tests()
    elif args.command == "trees":
        output = trees()
    elif args.command == "services":
        output = services()
    elif args.command == "continuity":
        output = continuity(
            json.loads(args.before.read_bytes()), json.loads(args.after.read_bytes())
        )
    elif args.command == "quotes":
        output = quotes(args.day, args.cache)
    else:
        item = json.loads(args.receipt.read_bytes())
        item = item.get("public_six_instrument_smoke", item)
        output = quotes(
            date.fromisoformat(item["session"]), args.cache, item["observations"]
        )
    print(json.dumps(output, sort_keys=True, indent=2))


if __name__ == "__main__":
    main()
