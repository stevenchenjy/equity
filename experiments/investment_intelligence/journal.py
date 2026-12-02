"""Track initial dispositions and material revisions in the existing private publisher database."""

from collections import Counter
from datetime import datetime, timedelta
from hashlib import sha256
import json
from pathlib import Path

from experiments.phase_vi.execution.calendar_clock import NY, EARLY, session, stamp

PROTOCOL = Path(__file__).with_name("registration.json")
REGISTRATION_SHA = "8d08c92f703869ea825e6ab8e7ed02432d4987c1d5d66743a48d9becf98c9379"
REGISTRATION_COMMIT = "10e9a1324be75f343fadf95f6f8e6c8170fc5792"


def protocol():
    raw = PROTOCOL.read_bytes()
    if sha256(raw).hexdigest() != REGISTRATION_SHA:
        raise ValueError("observational registration differs from its sealed version")
    return json.loads(raw)


def slot(at):
    at = stamp(at)
    if at <= stamp(protocol()["registered_at"]):
        return None
    local = at.astimezone(NY)
    day = local.date()
    if not session(day) or not 7 <= local.hour < 20:
        return None
    minute = local.hour * 60 + local.minute
    close = (13 if day.isoformat() in EARLY else 16) * 60
    phase = (
        "premarket" if minute < 570 else "regular" if minute < close else "postmarket"
    )
    return f"intelligence/{day}/{phase}-{local.hour:02d}{30 if local.minute >= 30 else 0:02d}"


def initialize(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS research_observations(
            seq INTEGER PRIMARY KEY, slot TEXT NOT NULL, subject TEXT NOT NULL,
            state TEXT NOT NULL, decision TEXT NOT NULL, observed TEXT NOT NULL,
            disposition TEXT NOT NULL, kind TEXT NOT NULL,
            UNIQUE(slot,subject));
        CREATE INDEX IF NOT EXISTS research_subject ON research_observations(subject,seq);
        CREATE TRIGGER IF NOT EXISTS research_keep BEFORE DELETE ON research_observations
            BEGIN SELECT RAISE(ABORT,'immutable'); END;
        CREATE TRIGGER IF NOT EXISTS research_lock BEFORE UPDATE ON research_observations
            BEGIN SELECT RAISE(ABORT,'immutable'); END;
    """)


def key(fields):
    data = json.dumps(
        fields,
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    return sha256(data).hexdigest()


def cases(packet):
    allocations = {
        r["decision_key"]: r for r in packet["allocation"].get("alternatives", [])
    }
    seen = set()
    for row in packet["research"].get("opportunities", []):
        cutoff = row.get("source_cutoff")
        if not cutoff or stamp(cutoff) > stamp(packet["sealed_at"]):
            raise ValueError("decision source cutoff missing or later than the seal")
        if any(
            c.get("available_at")
            and stamp(c["available_at"]) > stamp(packet["sealed_at"])
            for c in row.get("citations", [])
            if isinstance(c, dict)
        ):
            raise ValueError("decision citation later than the seal")
        identity = row["decision_key"]
        symbol = row["symbol"]
        horizon = row["horizon"]
        if not identity or not symbol or not horizon or not row.get("citations"):
            raise ValueError("missing research case identity or evidence")
        subject = key(
            [symbol, horizon, row.get("case_family", row.get("category", ""))]
        )
        if subject in seen:
            raise ValueError("ambiguous case family within one research packet")
        seen.add(subject)
        a = allocations.get(identity, {})
        allocation = a.get("decision") or "defer"
        # Prices, observation time, and packet digests may change on a monitoring update.
        state = key([identity, row["status"], allocation])
        yield subject, state, identity, symbol, row["status"], allocation


def record(db, packet, observed):
    """The caller commits these rows and their full source report in one transaction."""
    result = []
    when = stamp(observed).isoformat()
    for subject, state, identity, symbol, disposition, allocation in cases(packet):
        last = db.execute(
            "SELECT state, decision FROM research_observations WHERE subject=? ORDER BY seq DESC LIMIT 1",
            (subject,),
        ).fetchone()
        if last and last[0] == state:
            kind, decision = "monitor", last[1]
        else:
            kind = "revision" if last else "initial"
            decision = key([REGISTRATION_SHA, subject, state, when, packet["slot"]])
        db.execute(
            "INSERT INTO research_observations(slot, subject, state, decision, observed, disposition, kind) "
            "VALUES(?,?,?,?,?,?,?)",
            (packet["slot"], subject, state, decision, when, disposition, kind),
        )
        result.append(
            dict(
                symbol=symbol,
                source_case=identity,
                subject=subject,
                state=state,
                research_status=disposition,
                allocation_status=allocation,
                observation=kind,
                decision_id=decision,
                sealed_at=when,
            )
        )
    return result


def periods(db, observed):
    now = stamp(observed).astimezone(NY)
    starts = {
        "week": now.date() - timedelta(days=now.weekday()),
        "month": now.date().replace(day=1),
    }
    summaries = {}
    for label, day in starts.items():
        start = datetime.combine(day, datetime.min.time(), NY).astimezone(
            stamp(observed).tzinfo
        )
        rows = db.execute(
            "SELECT kind,disposition,COUNT(*) FROM research_observations WHERE observed>=? "
            "AND observed<=? GROUP BY kind,disposition",
            (start.isoformat(), stamp(observed).isoformat()),
        ).fetchall()
        kinds = Counter()
        decisions = Counter()
        for kind, disposition, n in rows:
            kinds[kind] += n
            if kind != "monitor":
                decisions[disposition] += n
        summaries[label] = {
            "from": str(day),
            "counts": dict(kinds),
            "decision_states": dict(decisions),
        }
    return summaries
