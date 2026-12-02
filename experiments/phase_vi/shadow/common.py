"""Shared Phase VI clocks, identifiers and frozen research policy."""

from datetime import date, datetime, time, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
from zoneinfo import ZoneInfo
from ..execution.calendar_clock import session, EARLY

ROOT = Path(__file__).resolve().parents[1]
POLICY = json.loads((ROOT / "configs/shadow.json").read_bytes())
HOME = Path.home() / "Library/Application Support/EquityMultiHorizonResearch"
REGISTRY = (
    Path.home() / "Library/Application Support/EquityDecisionResearch/ledger.sqlite3"
)
NY = ZoneInfo("America/New_York")
UTC = timezone.utc
BOOKS = tuple(POLICY["portfolios"])
ANCHOR = date.fromisoformat(POLICY["anchor"])


def encode(value):
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode()


def digest(value):
    return hashlib.sha256(encode(value)).hexdigest()


def stamp(value):
    t = datetime.fromisoformat(value) if isinstance(value, str) else value
    if t.utcoffset() is None:
        raise ValueError("offset-aware timestamp required")
    return t.astimezone(UTC)


def clock(day, hour, minute=0):
    return datetime.combine(day, time(hour, minute), NY)


def close(day):
    if not session(day):
        raise ValueError("not a registered US session")
    return clock(day, 13 if str(day) in EARLY else 16)


def next_session(day):
    day += timedelta(days=1)
    while not session(day):
        day += timedelta(days=1)
    return day


def previous_session(day):
    day -= timedelta(days=1)
    while not session(day):
        day -= timedelta(days=1)
    return day


def last_due(wall):
    local = stamp(wall).astimezone(NY)
    day = local.date()
    if session(day) and local.hour >= 18:
        return day
    return previous_session(day)


def timely(day, wall):
    return stamp(wall) < clock(next_session(day), 9, 30)


def written(path, raw):
    """Atomic replace for disposable status only."""
    import tempfile

    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        f.write(raw)
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name, path)
