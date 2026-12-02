"""Independent read-only verification of the prospective ledger and its source receipts."""

import argparse
import contextlib
from datetime import date, datetime, timedelta
import fcntl
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import time

from experiments.phase_v.registry.engine import inspect_db, verify
from . import journal
from .collector import REGISTER_COMMIT
from .common import (
    ANCHOR,
    HOME,
    NY,
    UTC,
    clock,
    close,
    encode,
    last_due,
    next_session,
    stamp,
    timely,
    written,
)
from .market import facts

HEARTBEAT_LIMIT = timedelta(minutes=60)
REPLAY_LIMIT = timedelta(hours=24)


def read(path):
    return json.loads(path.read_bytes())


def witnesses(db, home, now):
    witness = read(home / "head.json")
    head = db.execute(
        "SELECT seq,hash FROM ledger ORDER BY seq DESC LIMIT 1"
    ).fetchone()
    if head is None or witness != dict(head):
        raise ValueError("head witness differs from the committed ledger")
    registration = journal.latest(db, "registration")
    if (
        not registration
        or registration != read(home / "inception.json")
        or registration["mode"] != "prospective"
        or registration["spec_commit"] != REGISTER_COMMIT
        or registration["configuration"] != journal.registered_hashes()
        or stamp(registration["registered_at"]) > now
    ):
        raise ValueError("inception witness or registered policy mismatch")
    return head, registration


def check_receipts(db, home):
    count = 0
    for (body,) in db.execute(
        "SELECT body FROM ledger WHERE kind='input' ORDER BY seq"
    ):
        packet = json.loads(body)
        for symbol, record in packet["market"].items():
            digest = record["sha256"]
            if not re.fullmatch(r"[0-9a-f]{64}", digest):
                raise ValueError("malformed source digest")
            with gzip.open(home / "public_sources" / (digest + ".json.gz"), "rb") as f:
                raw = f.read()
            if hashlib.sha256(raw).hexdigest() != digest:
                raise ValueError("source receipt hash mismatch")
            parsed = facts(
                raw,
                symbol,
                date.fromisoformat(record["session"]),
                record["available_at"],
            )
            if parsed != record:
                raise ValueError(
                    "sealed market facts differ from their archived public source"
                )
            count += 1
    return count


def schedule(db, now, registered, result):
    due = last_due(now)
    expected = ANCHOR
    prior_wall = stamp(registered)
    late = 0
    close_count = 0
    for phase, day, at, was_timely, mode in db.execute("""
        SELECT json_extract(body,'$.phase'), json_extract(body,'$.day'),
               json_extract(body,'$.wall'), json_extract(body,'$.timely'),
               json_extract(body,'$.mode') FROM ledger WHERE kind='input' ORDER BY seq
    """):
        d, wall = date.fromisoformat(day), stamp(at)
        if wall <= prior_wall or wall > now or mode != "prospective" or d != expected:
            raise ValueError(
                "input timestamps, session sequence or evidence class differ"
            )
        if phase == "close":
            if last_due(wall) < d or was_timely != timely(d, wall):
                raise ValueError(
                    "close timing classification differs from its actual seal"
                )
            close_count += 1
            late += int(not was_timely)
            expected = next_session(d)
        elif phase == "intraday":
            if not (
                clock(d, 9, 30) <= wall <= close(d) - timedelta(minutes=30)
                and wall.astimezone(NY).date() == d
                and was_timely
            ):
                raise ValueError(
                    "intraday decision timestamp falls outside the intake window"
                )
        else:
            raise ValueError("unknown input phase")
        prior_wall = wall
    result.update(
        due_through=str(due),
        next_required_close=str(expected),
        recorded_closes=close_count,
        late_reconstructed_closes=late,
    )
    # A 15-minute collector can start shortly after 18:00. Retain pending sessions in the
    # report immediately and escalate when the first half hour has elapsed.
    missing, pending = [], []
    while expected <= due:
        (missing if now >= clock(expected, 18, 30) else pending).append(str(expected))
        expected = next_session(expected)
    result.update(missed_sessions=missing, pending_sessions=pending)
    if missing:
        result["issues"].append("missed_session")


@contextlib.contextmanager
def fixed_snapshot(home, sample_time):
    # Briefly align the SQLite read snapshot and the writer's adjacent on-disk witnesses.
    # Close the shared lock before potentially expensive source or strategy replay.
    with (home / "run.lock").open("rb") as lock:
        deadline = time.monotonic() + 15
        while True:
            try:
                fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise TimeoutError("collector lock stayed busy")
                time.sleep(0.1)
        db = inspect_db(home)
        try:
            db.execute("PRAGMA query_only=ON")
            db.execute("BEGIN")
            now = sample_time()
            head, inception = witnesses(db, home, now)
            attempt = read(home / "last_attempt.json")
            success = read(home / "last_ok.json")
            fcntl.flock(lock, fcntl.LOCK_UN)
            yield db, head, inception, attempt, success, now
        finally:
            db.close()


def heartbeat(report, attempt, success, now):
    checked, last_ok = stamp(attempt["at"]), stamp(success["finished_utc"])
    if checked > now or last_ok > now or last_ok > checked:
        raise ValueError("future or inconsistent collector heartbeat")
    age = now - last_ok
    report.update(
        last_collector_attempt=attempt["status"],
        last_success=last_ok.isoformat(),
        success_age_seconds=round(age.total_seconds()),
    )
    if attempt["status"] not in ("ok", "catching_up"):
        report["issues"].append("collector_last_attempt_failed")
    if age > HEARTBEAT_LIMIT:
        report["issues"].append("stale_collector")


def check(home, *, now=None, force=False):
    """The only persistent write made by health is the caller's independent health receipt."""
    fixed_time = now

    def sample_time():
        return stamp(fixed_time or datetime.now(UTC))

    now = sample_time()
    result = dict(checked_at=now.isoformat(), status="failed", issues=[])
    try:
        with fixed_snapshot(home, sample_time) as (
            db,
            head,
            inception,
            attempt,
            success,
            now,
        ):
            result["checked_at"] = now.isoformat()
            integrity = [r[0] for r in db.execute("PRAGMA quick_check")]
            if integrity != ["ok"]:
                raise ValueError("SQLite quick_check failed")
            n, chain = verify(db)
            if n != head["seq"] or chain != head["hash"]:
                raise ValueError("journal chain differs from witness")
            result.update(
                verified_events=n, head=chain, registered_at=inception["registered_at"]
            )
            heartbeat(result, attempt, success, now)
            schedule(db, now, inception["registered_at"], result)
            info = journal.status(db)
            if (
                info["last_market_session"] != success["last_market_session"]
                or info["sessions"] != success["sessions"]
            ):
                result["issues"].append("collector_status_behind_ledger")
            result.update(
                last_market_session=info["last_market_session"],
                sessions=info["sessions"],
                simulated_fills=info["simulated_fills"],
            )
            snapshot = db.execute("""SELECT json_extract(body,'$.registry.status')
                                      FROM ledger WHERE kind='input' ORDER BY seq DESC LIMIT 1""").fetchone()
            if snapshot and snapshot[0] != "ok":
                result["issues"].append("latest_decision_source_unavailable")
            prior_path = home / "health.json"
            prior = (
                (read(prior_path).get("replay") or {})
                if not force and prior_path.is_file()
                else {}
            )
            if (
                not force
                and prior.get("head") == chain
                and "checked_at" in prior
                and timedelta(0) <= now - stamp(prior["checked_at"]) < REPLAY_LIMIT
            ):
                result["replay"] = prior
                result["replay_mode"] = "same_head_previously_verified"
            else:
                replay = journal.audit_replay(db)
                if replay["head"] != chain:
                    raise ValueError("replay chain differs from snapshot")
                replay["market_receipt_references_verified"] = check_receipts(db, home)
                replay["checked_at"] = now.isoformat()
                result.update(replay=replay, replay_mode="fresh")
        result["status"] = "ok" if not result["issues"] else "attention"
    except TimeoutError:
        # A temporarily busy collector is observable. Escalate when a writer stops progressing.
        now = sample_time()
        result["checked_at"] = now.isoformat()
        result["issues"].append("collector_busy")
        try:
            success = read(home / "last_ok.json")
            heartbeat(result, read(home / "last_attempt.json"), success, now)
            if result["issues"] == ["collector_busy"]:
                result["status"] = "retry"
        except (OSError, ValueError, KeyError):
            pass
    except Exception as exc:
        result["issues"].append("verification_failed")
        result.update(error_type=type(exc).__name__, error=str(exc)[:240])
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--home", type=Path, default=HOME)
    parser.add_argument(
        "--full",
        action="store_true",
        help="always replay and re-derive each market receipt",
    )
    args = parser.parse_args()
    os.umask(0o077)
    args.home.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (args.home / "health.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        report = check(args.home, force=args.full)
        written(args.home / "health.json", encode(report))
    print(json.dumps(report, indent=2))
    return 0 if report["status"] == "ok" else 1


if __name__ == "__main__":
    raise SystemExit(main())
