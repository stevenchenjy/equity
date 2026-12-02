"""Independent research identities derived from original point-in-time records."""

from hashlib import sha256
import json
from pathlib import Path

from ..journal import key, stamp

PROTOCOL_SHA = "12a4b4f4ac63edc3893bd7c8f24b53572e0a41ed720caa7cfeabbfff805aa2cf"
REGISTERED_COMMIT = "ec4bb9a745094d7666cbd76da930db8a7a7c6780"


def eligible(start):
    raw = Path(__file__).with_name("protocol.json").read_bytes()
    if sha256(raw).hexdigest() != PROTOCOL_SHA:
        raise ValueError("resolution registration hash differs")
    return stamp(start) > stamp(json.loads(raw)["registered_at"])


def initialize(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS opportunity_events(
            seq INTEGER PRIMARY KEY, slot TEXT NOT NULL, subject TEXT NOT NULL,
            event_id TEXT NOT NULL UNIQUE, body TEXT NOT NULL, UNIQUE(slot,subject));
        CREATE INDEX IF NOT EXISTS opportunity_history ON opportunity_events(subject,seq);
        CREATE TRIGGER IF NOT EXISTS keep_events BEFORE DELETE ON opportunity_events
            BEGIN SELECT RAISE(ABORT,'immutable'); END;
        CREATE TRIGGER IF NOT EXISTS seal_events BEFORE UPDATE ON opportunity_events
            BEGIN SELECT RAISE(ABORT,'immutable'); END;
        CREATE TABLE IF NOT EXISTS discovery_events(
            seq INTEGER PRIMARY KEY, slot TEXT NOT NULL, stream TEXT NOT NULL,
            evidence_key TEXT NOT NULL, event_id TEXT NOT NULL UNIQUE);
        CREATE INDEX IF NOT EXISTS discovery_stream ON discovery_events(stream,seq);
        CREATE TRIGGER IF NOT EXISTS seal_discovery BEFORE UPDATE ON discovery_events
            BEGIN SELECT RAISE(ABORT,'immutable'); END;
        CREATE TRIGGER IF NOT EXISTS keep_discovery BEFORE DELETE ON discovery_events
            BEGIN SELECT RAISE(ABORT,'immutable'); END;
    """)


def decision_terms(case, allocation):
    paper = allocation.get("paper") or {}
    active = case.get("eligible_for_simulated_entry") or case.get(
        "eligible_for_simulated_reduction"
    )
    return key(
        [
            case["status"],
            case.get("native_action"),
            allocation.get("decision", "defer"),
            case.get("native_terms") if active else None,
            paper.get("decision"),
            paper.get("selected_instrument"),
            paper.get("conditional_units") if active else None,
        ]
    )


def prior_event(db, packet, subject):
    row = db.execute(
        """SELECT body FROM opportunity_events WHERE subject=? AND seq <
           COALESCE((SELECT seq FROM opportunity_events WHERE slot=? AND subject=?),9223372036854775807)
           ORDER BY seq DESC LIMIT 1""",
        (subject, packet["slot"], subject),
    ).fetchone()
    if row:
        return json.loads(row[0])
    # Cross the installation boundary using the last immutable v1 observation.
    row = db.execute(
        """SELECT r.decision,b.body FROM research_observations r JOIN bundles b ON b.slot=r.slot
           WHERE r.subject=? AND r.seq < (SELECT seq FROM research_observations WHERE slot=? AND subject=?)
           ORDER BY r.seq DESC LIMIT 1""",
        (subject, packet["slot"], subject),
    ).fetchone()
    if not row:
        return {}
    prior = json.loads(row[1])
    for case, obs in zip(
        prior["research"]["opportunities"], prior["observations"], strict=True
    ):
        if obs["subject"] == subject:
            a = next(
                (
                    a
                    for a in prior["allocation"]["alternatives"]
                    if a["decision_key"] == case["decision_key"]
                ),
                {},
            )
            return dict(
                legacy=True,
                decision_id=row[0],
                decision_state=decision_terms(case, a),
                version_id=key(["original-thesis", subject, case["decision_key"]]),
                thesis_state=case["decision_key"],
                version=0,
            )
    raise ValueError("previous opportunity source is missing")


def transitions(db, packet):
    notes = packet["resolution"]["cases"]
    allocations = {a["decision_key"]: a for a in packet["allocation"]["alternatives"]}
    validation = packet["instruments"].get("market_hours_validation") or {}
    subjects = validation.get("subjects") or []
    economics = {s["symbol"]: s.get("material_economics_state") for s in subjects}
    rows = []
    for case, obs, note in zip(
        packet["research"]["opportunities"], packet["observations"], notes, strict=True
    ):
        if (case["symbol"], case["case_family"], case["horizon"]) != (
            note["symbol"],
            note["case_family"],
            note["horizon"],
        ):
            raise ValueError("resolution refers to a different opportunity")
        if stamp(note["as_of_utc"]) > stamp(packet["sealed_at"]):
            raise ValueError("resolution evidence arrived after observation")
        subject = obs["subject"]
        prev = prior_event(db, packet, subject)
        event_id = key(["raw-monitor", subject, packet["slot"], packet["sealed_at"]])
        # Retain last comparable economics over after-hours and unavailable observations.
        econ = economics.get(case["symbol"]) or prev.get("economics")
        filings = sorted(case.get("material_filing_accessions") or [])
        thesis = key([case["decision_key"], note["evidence_key"], filings, econ])
        decision = decision_terms(case, allocations.get(case["decision_key"], {}))
        revised = thesis != prev.get("thesis_state")
        if prev.get("legacy") and not note.get("has_new_evidence", True):
            revised = case["decision_key"] != prev["thesis_state"] or econ is not None
        decided = decision != prev.get("decision_state")
        reasons = []
        if not prev:
            reasons.append("new_opportunity")
        elif revised:
            if prev.get("legacy"):
                reasons.append("first_followup")
            elif filings != prev.get("filings"):
                reasons.append("material_filing")
            elif econ != prev.get("economics"):
                reasons.append("instrument_economics")
            else:
                reasons.append("thesis_evidence")
        if decided and prev:
            reasons.append("decision_change")
        version_id = (
            key(["thesis", subject, event_id, thesis])
            if revised
            else prev["version_id"]
        )
        decision_id = (
            key(["decision", subject, event_id, decision])
            if decided
            else prev["decision_id"]
        )
        rows.append(
            dict(
                event_id=event_id,
                opportunity_id=subject,
                symbol=case["symbol"],
                version=prev.get("version", 0) + int(revised),
                version_id=version_id,
                predecessor_version_id=prev.get("version_id")
                if revised
                else prev.get("predecessor_version_id"),
                decision_id=decision_id,
                previous_decision_id=prev.get("decision_id") if decided else None,
                decision_state=decision,
                thesis_state=thesis,
                filings=filings,
                economics=econ,
                new_opportunity=not bool(prev),
                revised=bool(prev and revised),
                new_decision=decided,
                reasons=reasons,
                sealed_at=packet["sealed_at"],
                original_decision_id=obs["decision_id"],
            )
        )
    return rows


def record(db, packet):
    rows = transitions(db, packet)
    for r in rows:
        db.execute(
            "INSERT INTO opportunity_events(slot,subject,event_id,body) VALUES(?,?,?,?)",
            (
                packet["slot"],
                r["opportunity_id"],
                r["event_id"],
                json.dumps(r, sort_keys=True),
            ),
        )
    new = {}
    for lead in packet["resolution"]["discovery"].get("leads", []):
        source_key = lead["evidence_key"]
        # A leadership change can recur. An SEC accession can only be new once.
        stream = (
            lead["kind"]
            if lead["kind"] in ("sector_comparison", "ranked_stock", "ranked_etf")
            else source_key
        )
        prior = db.execute(
            "SELECT evidence_key FROM discovery_events WHERE stream=? ORDER BY seq DESC LIMIT 1",
            (stream,),
        ).fetchone()
        if prior and prior[0] == source_key:
            continue
        event_id = key(
            ["discovery", stream, source_key, packet["slot"], packet["sealed_at"]]
        )
        db.execute(
            "INSERT INTO discovery_events(slot,stream,evidence_key,event_id) VALUES(?,?,?,?)",
            (packet["slot"], stream, source_key, event_id),
        )
        new[source_key] = event_id
    # Cutoff-bounded distinct IDs. The current slice and the cumulative population
    # answer different questions when a subject appears in many half-hour reports.
    population = db.execute("""SELECT COUNT(*), COUNT(DISTINCT subject),
               COUNT(DISTINCT json_extract(body,'$.decision_id')),
               SUM(json_extract(body,'$.revised')),
               SUM(json_array_length(json_extract(body,'$.reasons'))=0)
               FROM opportunity_events""").fetchone()
    return dict(
        cumulative=dict(
            zip(
                (
                    "raw_events",
                    "unique_opportunities",
                    "distinct_decisions",
                    "thesis_revisions",
                    "unchanged_monitoring",
                ),
                population,
            )
        ),
        protocol=PROTOCOL_SHA,
        registration_commit=REGISTERED_COMMIT,
        events=rows,
        discovery_events=list(new),
        discovery_event_ids=new,
        raw_events=len(rows),
        unique_opportunities=len({r["opportunity_id"] for r in rows}),
        new_opportunities=sum(r["new_opportunity"] for r in rows),
        thesis_revisions=sum(r["revised"] for r in rows),
        new_decisions=sum(r["new_decision"] for r in rows),
        unchanged_monitoring=sum(not r["reasons"] for r in rows),
        observer_orders=0,
        observer_fills=0,
        observer_outcomes=0,
    )


def verify(db, packet):
    stored = [
        json.loads(r[0])
        for r in db.execute(
            "SELECT body FROM opportunity_events WHERE slot=? ORDER BY seq",
            (packet["slot"],),
        )
    ]
    actual = packet["resolution_registry"]
    leads = [
        r[0]
        for r in db.execute(
            "SELECT evidence_key FROM discovery_events WHERE slot=? ORDER BY seq",
            (packet["slot"],),
        )
    ]
    if (
        actual["protocol"] != PROTOCOL_SHA
        or stored != actual["events"]
        or transitions(db, packet) != stored
        or leads != actual["discovery_events"]
        or dict(
            db.execute(
                "SELECT evidence_key,event_id FROM discovery_events WHERE slot=?",
                (packet["slot"],),
            )
        )
        != actual["discovery_event_ids"]
    ):
        raise ValueError(
            "resolution event differs from registered point-in-time evidence"
        )
