"""Pin a read-only journal prefix and its eligible local operating receipt."""

from collections import defaultdict
from contextlib import closing, contextmanager
from datetime import date, datetime, time, timedelta
import fcntl
import hashlib
import json
import re
import shutil
import subprocess
import sys
import time as monotonic_clock
from tempfile import TemporaryDirectory
from pathlib import Path

from experiments.phase_vi.engines.schema import SPEC
from experiments.phase_vi.shadow.common import digest
from experiments.phase_v.registry.engine import canonical, inspect_db
from experiments.phase_vi.shadow.common import ANCHOR, NY, POLICY, UTC, stamp
from experiments.phase_vi.shadow.journal import registered_hashes
from experiments.phase_vi.shadow.collector import REGISTER_COMMIT
from . import custody


def window(frequency, period, session_number, as_of):
    local_day = as_of.astimezone(NY).date()
    if frequency == "checkpoint":
        if period or session_number not in POLICY["checkpoints"]:
            raise ValueError("choose one registered checkpoint with --session")
        return ANCHOR, None, as_of
    if session_number is not None:
        raise ValueError("--session belongs to checkpoint reports")
    if frequency == "weekly":
        if period and "-W" in period:
            year, week = period.split("-W")
            start = date.fromisocalendar(int(year), int(week), 1)
        else:
            day = date.fromisoformat(period) if period else local_day
            start = day - timedelta(days=day.weekday())
        end = start + timedelta(days=6)
    elif frequency == "monthly":
        start = (
            date.fromisoformat(period + "-01") if period else local_day.replace(day=1)
        )
        end = (start.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(
            days=1
        )
    else:
        raise ValueError("unknown report frequency")
    if start > local_day:
        raise ValueError("report period starts after the as-of time")
    period_close = datetime.combine(end, time.max, NY).astimezone(UTC)
    return start, end, min(as_of, period_close)


def receipt_digest(receipt):
    return hashlib.sha256(canonical(receipt).encode()).hexdigest()


def health_history(home, extra, prospective=False):
    """Read existing job stdout and atomic operating receipts without invoking the job."""
    archive = None
    if prospective:
        if custody.private_directory(home) is None:
            raise ValueError("private source ledger directory is missing")
        archive = custody.private_directory(
            custody.PRIVATE, custody.PRIVATE / "health-receipts"
        )
    saved = home / "diagnostic-archives"
    logs = [home / "health.log"]
    if saved.is_dir() and not saved.is_symlink():
        logs.extend(
            sorted(
                p
                for p in saved.glob("health.log.*")
                if re.fullmatch(r"health\.log\.\d{8}T\d{6}Z\.[0-9a-f]{32}", p.name)
            )
        )
    for log in logs:
        if not log.is_file() or log.is_symlink():
            continue
        decoder = json.JSONDecoder()
        buf = ""
        with log.open(encoding="utf-8") as handle:
            for line in handle:
                buf += line
                try:
                    receipt, offset = decoder.raw_decode(buf.lstrip())
                except json.JSONDecodeError:
                    continue
                yield receipt
                buf = buf.lstrip()[offset:].strip()
    if (home / "health.json").is_file() and not (home / "health.json").is_symlink():
        yield json.loads((home / "health.json").read_bytes())
    if archive:
        for kept in archive.glob("*.json"):
            record = json.loads(custody.read(kept, private=True))
            if receipt_digest(record) != kept.stem:
                raise ValueError("archived collector receipt digest mismatch")
            yield record
    if extra:
        extra = Path(extra).expanduser().absolute()
        custody.private_directory(custody.PRIVATE, extra.parent)
        record = json.loads(custody.read(extra, private=True))
        archive = custody.private_directory(
            custody.PRIVATE, custody.PRIVATE / "health-receipts"
        )
        original = (
            custody.read(
                archive / (receipt_digest(record) + ".json"), private=True, missing=True
            )
            if archive
            else None
        )
        if original is None or json.loads(original) != record:
            raise ValueError(
                "supplemental receipt was not previously retained from the local collector output"
            )
        yield record


def collector_health(home, cutoff, heads, registration, extra=None, prospective=False):
    candidates = []
    for receipt in health_history(home, extra, prospective):
        if not isinstance(receipt, dict) or not receipt.get("checked_at"):
            continue
        at = stamp(receipt["checked_at"])
        if at <= cutoff:
            candidates.append((at, receipt))
    if not candidates:
        return dict(
            status="unavailable_as_of", checked_at=None, issues=[], receipt=None
        )
    at, selected = max(candidates, key=lambda p: (p[0], canonical(p[1])))
    head = selected.get("head")
    linked = bool(
        head
        and head in heads
        and heads[head] == selected.get("verified_events")
        and registration
        and stamp(selected["registered_at"]) == stamp(registration["registered_at"])
    )
    if selected.get("status") == "ok" and not linked:
        raise ValueError(
            "healthy status receipt is not bound to the as-of journal prefix"
        )
    return dict(
        status=selected.get("status"),
        checked_at=at.isoformat(),
        age_seconds=(cutoff - at).total_seconds(),
        last_collector_attempt=selected.get("last_collector_attempt"),
        last_success=selected.get("last_success"),
        reported_sessions=selected.get("sessions"),
        replay_mode=selected.get("replay_mode"),
        replay_checked_at=(selected.get("replay") or {}).get("checked_at"),
        head_is_latest_as_of=head == next(reversed(heads), None),
        stale_as_of=cutoff - at > timedelta(minutes=90),
        head_verified=linked,
        issues=selected.get("issues", []),
        receipt_sha256=receipt_digest(selected),
        receipt=selected,
    )


def compact(kind, r):
    if kind == "input":
        lookbacks = {1, *[SPEC[k].get("lookback", 1) for k in ("A", "C", "D")]}
        market = {}
        for symbol, facts in r["market"].items():
            bars = facts["bars"]
            market[symbol] = {
                k: facts[k] for k in ("sha256", "mark", "mark_asof", "available_at")
            }
            market[symbol]["windows"] = {
                n: digest(bars[-n:])
                for n in lookbacks
                if symbol in ("SPY", "QQQ", "SH") and len(bars) >= n
            }
        native = {
            e["id"]: {
                k: e[k]
                for k in ("origin", "sha256", "source_id", "sealed_at", "source_time")
            }
            for e in r["registry"]["events"]
        }
        return dict(
            day=r["day"],
            market=market,
            source_events=native,
            phase=r["phase"],
            timely=r["timely"],
            wall=r["wall"],
            symbols=sorted(r["market"]),
            unavailable_quotes=sorted(r.get("optional_quote_errors", {})),
            registry_status=r["registry"]["status"],
            preclose_status=(r.get("preclose_registry") or {}).get("status"),
        )
    if kind == "opportunity":
        return {
            key: r[key]
            for key in (
                "version_id",
                "opportunity_id",
                "engine",
                "underlying",
                "session",
                "status",
                "reason",
                "source_link",
                "sources",
                "created_at",
            )
        }
    if kind == "comparison":
        return {
            key: r[key]
            for key in (
                "book",
                "decision_id",
                "opportunity_id",
                "version",
                "chosen_method",
            )
        }
    if kind == "state":
        return {b: r["books"][b]["instruments"] for b in r["books"]}
    return r


@contextmanager
def fixed_source(home, prospective=False):
    # Copy the main SQLite file and any committed WAL from the same writer-locked
    # instant. SQLite builds shared-memory sidecars only inside the temporary copy.
    with TemporaryDirectory() as temp:
        mirror = Path(temp)
        if prospective:
            custody.regular(home / "run.lock", private=True)
        with (home / "run.lock").open("rb") as lock:
            deadline = monotonic_clock.monotonic() + 20
            while True:
                try:
                    fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if monotonic_clock.monotonic() >= deadline:
                        raise TimeoutError("writer is busy; retry the read-only report")
                    monotonic_clock.sleep(0.1)
            if prospective:
                for name in (
                    "ledger.sqlite3",
                    "ledger.sqlite3-wal",
                    "inception.json",
                    "head.json",
                ):
                    custody.regular(
                        home / name, private=True, missing=name.endswith("-wal")
                    )
            for name in ("ledger.sqlite3", "ledger.sqlite3-wal"):
                src = home / name
                if name.endswith("-wal") and not src.is_file():
                    continue
                dest = mirror / name
                if sys.platform == "darwin":
                    cp = subprocess.run(
                        ["/bin/cp", "-c", str(src), str(dest)], capture_output=True
                    )
                    if cp.returncode == 0:
                        continue
                shutil.copyfile(src, dest)
            witness = json.loads((home / "head.json").read_bytes())
            inception = json.loads((home / "inception.json").read_bytes())
        with closing(inspect_db(mirror)) as db:
            db.execute("PRAGMA query_only=ON")
            db.execute("BEGIN")
            head = db.execute(
                "SELECT seq,hash FROM ledger ORDER BY seq DESC LIMIT 1"
            ).fetchone()
            if head is None or dict(head) != witness:
                raise ValueError("source journal and head witness differ")
            yield db, inception


def evidence(home, as_of, *, session_number=None, fixture=False, extra_health=None):
    if not fixture:
        custody.private_directory(custody.PRIVATE)
        if custody.private_directory(home) is None:
            raise ValueError("private source ledger directory is missing")
    trail = defaultdict(list)
    heads = {}
    registration = None
    checkpoint = None
    current_day = None
    instruments = {}
    prefix = "0" * 64
    count = 0
    cutoff = as_of
    with fixed_source(home, prospective=not fixture) as (db, inception):
        prev_at = None
        for row in db.execute(
            "SELECT seq,kind,id,sealed,body,prev,hash FROM ledger ORDER BY seq"
        ):
            at = stamp(row["sealed"])
            if at > cutoff:
                break
            if prev_at and at < prev_at:
                raise ValueError("nonmonotone journal seals")
            prev_at = at
            kind, key = row["kind"], row["id"]
            check = hashlib.sha256(
                canonical([prefix, kind, key, row["sealed"], row["body"]]).encode()
            ).hexdigest()
            if row["seq"] != count + 1 or row["prev"] != prefix or check != row["hash"]:
                raise ValueError("invalid immutable journal prefix")
            count += 1
            prefix = check
            heads[prefix] = count
            body = compact(kind, json.loads(row["body"]))
            if kind == "registration":
                if (
                    body != inception
                    or body["configuration"] != registered_hashes()
                    or body["mode"] != ("synthetic" if fixture else "prospective")
                    or (not fixture and body["spec_commit"] != REGISTER_COMMIT)
                ):
                    raise ValueError(
                        "source registration, policy, or evidence class mismatch"
                    )
                registration = body
            elif kind == "input":
                current_day = body["day"]
            elif kind == "state":
                instruments = body
                continue
            elif (
                kind == "checkpoint"
                and session_number is not None
                and key == str(session_number)
            ):
                checkpoint = dict(sealed_at=at.isoformat(), payload=body)
                # Include the remainder of this same-seal transaction.
                cutoff = at
            trail[kind].append(
                dict(day=current_day, key=key, sealed_at=row["sealed"], body=body)
            )
        receipt = collector_health(
            home, cutoff, heads, registration, extra_health, prospective=not fixture
        )
    return dict(
        trail=trail,
        registration=registration,
        instruments=instruments,
        cutoff=cutoff,
        head=prefix if count else None,
        events=count,
        checkpoint=checkpoint,
        collector=receipt,
    )
