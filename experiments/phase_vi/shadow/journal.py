"""Transactional research evidence storage and independent input replay."""

from collections import Counter
from datetime import date, datetime, timedelta
import json
from pathlib import Path
import sqlite3
from experiments.phase_v.registry.engine import (
    open_db,
    inspect_db,
    append,
    verify,
    canonical,
)
from .common import (
    ANCHOR,
    HOME,
    POLICY,
    ROOT,
    UTC,
    digest,
    encode,
    stamp,
    written,
    next_session,
    clock,
    close,
    timely,
)
from .attribution import checkpoint


def registered_hashes():
    import hashlib

    return {
        p: hashlib.sha256((ROOT / p).read_bytes()).hexdigest()
        for p in (
            "configs/shadow.json",
            "engines/protocol.json",
            "execution/config.json",
            "risk/protocol.json",
        )
    }


def latest(db, kind):
    r = db.execute(
        "SELECT body FROM ledger WHERE kind=? ORDER BY seq DESC LIMIT 1", (kind,)
    ).fetchone()
    return json.loads(r[0]) if r else None


def row(db, kind, key):
    r = db.execute(
        "SELECT body FROM ledger WHERE kind=? AND id=?", (kind, key)
    ).fetchone()
    return json.loads(r[0]) if r else None


def record(db, kind, key, body, wall):
    old = row(db, kind, key)
    if old is not None:
        if old != body:
            raise ValueError("immutable version conflict: " + kind)
        return
    append(db, kind, key, body, wall)


def start(home, wall, mode, register_commit):
    if mode not in ("prospective", "synthetic"):
        raise ValueError("unknown evidence class")
    path = home / "ledger.sqlite3"
    if not path.is_file() and any(
        (home / k).exists() for k in ("inception.json", "head.json")
    ):
        raise ValueError("recover original research database before restarting")
    db = open_db(home)
    from .outcomes import schema

    schema(db)
    with db:
        db.execute("BEGIN IMMEDIATE")
        inception = latest(db, "registration")
        if inception is None:
            if mode == "prospective" and stamp(wall) >= close(ANCHOR):
                raise ValueError(
                    "registration window closed; restore the original inception or register a new future experiment"
                )
            inception = dict(
                mode=mode,
                registered_at=wall,
                configuration=registered_hashes(),
                spec_commit=register_commit,
                portfolios={b: r["id"] for b, r in POLICY["portfolios"].items()},
            )
            record(db, "registration", "initial", inception, wall)
        elif (
            inception["mode"] != mode
            or inception["configuration"] != registered_hashes()
            or inception["spec_commit"] != register_commit
        ):
            raise ValueError(
                "registered implementation scope or experimental policy mismatch"
            )
        if (home / "inception.json").exists():
            if json.loads((home / "inception.json").read_bytes()) != inception:
                raise ValueError("local inception mismatch")
        verify(db)
        if (home / "head.json").exists():
            witness = json.loads((home / "head.json").read_bytes())
            if not db.execute(
                "SELECT 1 FROM ledger WHERE seq=? AND hash=?",
                tuple(witness[k] for k in ("seq", "hash")),
            ).fetchone():
                raise ValueError("local head witness does not exist in ledger")
    from .market import atomic

    atomic(home / "inception.json", encode(inception))
    return db, inception


def head(db, home):
    r = db.execute("SELECT seq,hash FROM ledger ORDER BY seq DESC LIMIT 1").fetchone()
    written(home / "head.json", encode(dict(seq=r[0], hash=r[1])))


def sectors():
    base = ROOT.parent / "phase_v/registry"
    return {
        **json.loads((base / "sectors.json").read_bytes()),
        **json.loads((base / "sector_baskets.json").read_bytes()),
    }


def take(db, key, packet, *, crash=None):
    """All stages and the new state commit together; a killed process can retry the same slot."""
    from .books import initial, step

    with db:
        db.execute("BEGIN IMMEDIATE")
        existing = row(db, "input", key)
        if existing is not None:
            if existing != packet:
                raise ValueError("conflicting sealed packet key")
            return False
        registration = latest(db, "registration")
        if packet["mode"] != registration["mode"] or stamp(packet["wall"]) <= stamp(
            registration["registered_at"]
        ):
            raise ValueError("lookback or evidence-class violation")
        previous = latest(db, "state") or initial()
        expected = (
            next_session(date.fromisoformat(previous["last_day"]))
            if previous["last_day"]
            else ANCHOR
        )
        day = date.fromisoformat(packet["day"])
        wall = stamp(packet["wall"])
        prior_input = latest(db, "input")
        if prior_input and wall <= stamp(prior_input["wall"]):
            raise ValueError("packet receipt moved backward")
        if day != expected:
            raise ValueError("missing or duplicate exchange session")
        if packet["phase"] == "intraday":
            if (
                not previous["last_day"]
                or not clock(day, 9, 30) <= wall <= close(day) - timedelta(minutes=30)
                or not packet["timely"]
            ):
                raise ValueError("invalid intraday capture window")
        elif packet["phase"] == "close":
            if wall < clock(day, 18) or packet["timely"] != timely(day, wall):
                raise ValueError("invalid close capture window")
        else:
            raise ValueError("unknown capture phase")
        record(db, "input", key, packet, packet["wall"])
        # Normalize key order so the first recording and every later SQLite replay
        # see the same sequence and floating-point accumulation order.
        packet = json.loads(encode(packet))
        state, events, summary = step(previous, packet, sectors())
        for (kind, eid), body in events.items():
            record(db, kind, eid, body, packet["wall"])
        from .outcomes import update

        update(db, state, packet, events)
        if crash:
            crash()
        if summary and summary["session_number"] in POLICY["checkpoints"]:
            vals = [
                json.loads(x[0])
                for x in db.execute(
                    "SELECT body FROM ledger WHERE kind='valuation' ORDER BY seq"
                )
            ]
            record(
                db,
                "checkpoint",
                str(summary["session_number"]),
                checkpoint([v for v in vals if not v["anchor"]]),
                packet["wall"],
            )
        record(db, "state", key, state, packet["wall"])
    return True


def compact_registry(snapshot, previous_time):
    """All new source events and the latest versioned capital generation/rows remain available."""
    events = snapshot["events"]
    gs = [e for e in events if e["origin"] == "capital_generation"]
    latest_time = max((e["source_time"] for e in gs), key=stamp, default=None)
    gens = {e["source_id"] for e in gs if e["source_time"] == latest_time}
    return {
        **snapshot,
        "events": [
            e
            for e in events
            if not previous_time
            or stamp(e["sealed_at"]) > stamp(previous_time)
            or e["source_id"] in gens
            or e["origin"] == "capital_opportunity"
            and (
                e["raw"].get("member_sha256") in gens
                or e["source_id"].split("/")[0] in gens
            )
        ],
    }


def audit_replay(db):
    import tempfile
    from .books import initial

    count, chain = verify(db)
    reg = latest(db, "registration")
    with tempfile.TemporaryDirectory() as tmp:
        replay, _ = start(
            Path(tmp), reg["registered_at"], reg["mode"], reg["spec_commit"]
        )
        n = 0
        try:
            for r in db.execute(
                "SELECT id,body FROM ledger WHERE kind='input' ORDER BY seq"
            ):
                take(replay, r[0], json.loads(r[1]))
                n += 1
            for table, fields, order in [
                ("ledger", "kind,id,sealed,body", "kind,id"),
                ("watches", "*", "id"),
                ("marks", "*", "session,symbol"),
            ]:
                import itertools

                query = f"SELECT {fields} FROM {table} ORDER BY {order}"
                for left, right in itertools.zip_longest(
                    db.execute(query), replay.execute(query)
                ):
                    if left is None or right is None or tuple(left) != tuple(right):
                        raise ValueError("independent replay differs: " + table)
            if verify(replay) != (count, chain):
                raise ValueError("reconstructed chain head differs")
            state = latest(replay, "state") or initial()
        finally:
            replay.close()
    return dict(
        verified_events=count,
        head=chain,
        replayed_packets=n,
        replayed_state_digest=digest(state),
    )


def status(db):
    state = latest(db, "state")
    counts = dict(
        db.execute("SELECT kind,count(*) FROM ledger GROUP BY kind").fetchall()
    )
    fills = Counter(
        json.loads(r[0])["book"]
        for r in db.execute("SELECT body FROM ledger WHERE kind='fill'")
    )
    return dict(
        mode=latest(db, "registration")["mode"],
        registered_at=latest(db, "registration")["registered_at"],
        last_market_session=state["last_day"] if state else None,
        sessions=state["sessions"] if state else 0,
        portfolios={
            b: dict(
                sessions=state["sessions"] if state else 0, simulated_fills=fills[b]
            )
            for b in POLICY["portfolios"]
        },
        simulated_fills=sum(fills.values()),
        counts=counts,
    )
