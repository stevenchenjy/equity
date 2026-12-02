"""Read a consistent, verified portfolio ledger prefix and retain only control inputs."""

import hashlib
import json
import sqlite3
from datetime import date
from pathlib import Path

from experiments.phase_v.registry.engine import canonical
from experiments.phase_vi.engines.schema import RULE_HASH, validate
from experiments.phase_vi.shadow.common import POLICY, close, digest, stamp, timely
from experiments.phase_vi.shadow.journal import registered_hashes
from experiments.phase_vi.shadow.market import quote_map

HERE = Path(__file__).resolve().parent
RULE_SHA = "c03ad79d476afc8580dcf9ad96324fa0425b2f4720d88a4b2e5f821ae3b0a014"
REGISTRATION_COMMIT = "d7b14ecb873076cf513788fbcdb4752cf5646376"
RULE_BYTES = (HERE / "protocol.json").read_bytes()
if hashlib.sha256(RULE_BYTES).hexdigest() != RULE_SHA:
    raise ValueError("Matched-control registration digest changed")
SPEC = json.loads(RULE_BYTES)
SYMBOLS = ("QQQ", "TQQQ")


def market_packet(raw, day, sealed):
    wall = stamp(raw["wall"])
    if raw["day"] != day.isoformat() or wall != sealed:
        raise ValueError("Market day or source receipt differs from input seal")
    if raw["timely"] is not timely(day, wall):
        raise ValueError("Incorrect source timeliness flag")
    p = {s: raw["market"][s] for s in SYMBOLS if s in raw["market"]}
    if set(p) != set(SYMBOLS):
        return None
    for s, m in p.items():
        if (
            m["session"] != str(day)
            or stamp(m["mark_asof"]) != close(day)
            or not close(day) <= stamp(m["available_at"]) <= wall
        ):
            raise ValueError("Invalid time or identity in matched mark")
        if len(m["sha256"]) != 64 or any(
            c not in "0123456789abcdef" for c in m["sha256"]
        ):
            raise ValueError("Invalid market receipt")
        if any(
            a.get("symbol") != s
            or a.get("effective_date") != str(day)
            or stamp(a["known_at"]) > wall
            for a in m["actions"]
        ):
            raise ValueError("Invalid action in matched market")
    return dict(
        quotes=quote_map(p),
        actions=[a for s in SYMBOLS for a in p[s]["actions"]],
        receipts={s: p[s]["sha256"] for s in SYMBOLS},
    )


def read_prefix(path, as_of):
    db = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)
    head = "0" * 64
    rows = 0
    reg = active = None
    latest = None
    by_date = {}
    try:
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        sql = "SELECT seq,kind,id,sealed,body,prev,hash FROM ledger ORDER BY seq"
        for seq, kind, key, at, body, prev, actual in db.execute(sql):
            time = stamp(at)
            if time > as_of:
                break
            if latest is not None and time < latest:
                raise ValueError("Source seal moved backward")
            expected = hashlib.sha256(
                canonical([head, kind, key, at, body]).encode()
            ).hexdigest()
            if seq != rows + 1 or prev != head or expected != actual:
                raise ValueError("Broken portfolio source chain")
            head, rows, latest = actual, seq, time
            if kind == "registration":
                if reg or rows != 1:
                    raise ValueError("Unrecognized source registration")
                reg = json.loads(body)
                if (
                    reg["configuration"] != registered_hashes()
                    or reg["registered_at"] != at
                    or reg["mode"] not in ("prospective", "synthetic")
                ):
                    raise ValueError("Unexpected source policy or inception")
                if reg["mode"] == "prospective" and reg["spec_commit"] != "04d84957":
                    raise ValueError("Unexpected prospective registration commit")
            elif kind == "input":
                raw = json.loads(body)
                if raw["phase"] != "close":
                    active = None
                    continue
                d = date.fromisoformat(raw["day"])
                if not reg or raw["mode"] != reg["mode"] or d in by_date:
                    raise ValueError("Duplicate or mismatched source packet")
                active = by_date[d] = dict(
                    wall=at,
                    input_hash=head,
                    timely=raw["timely"],
                    market=market_packet(raw, d, time),
                    opportunities={},
                    assessments={},
                    valuation=None,
                )
            elif (
                kind in ("opportunity", "assessment", "valuation")
                and active is not None
            ):
                if stamp(active["wall"]) != time:
                    raise ValueError("Parent event seal differs from packet")
                b = json.loads(body)
                if kind == "valuation":
                    if b["day"] != str(d) or active["valuation"] is not None:
                        raise ValueError("Source valuation mismatch")
                    active["valuation"] = {
                        k: b[k]
                        for k in (
                            "anchor",
                            "session_number",
                            "timely",
                            "performance",
                            "sleeve_dollars",
                        )
                    }
                elif kind == "opportunity" and b["engine"] == "C":
                    validate(b)
                    if (
                        b["rule_sha256"] != RULE_HASH
                        or b["phase"] != "close"
                        or b["session"] != str(d)
                        or key != digest(["opportunity", b["version_id"]])
                        or stamp(b["created_at"]) != time
                    ):
                        raise ValueError("Invalid tactical opportunity linkage")
                    active["opportunities"][b["version_id"]] = b
                elif kind == "assessment" and b["book"] in ("C", "D"):
                    if b["decision_id"] != key or key != digest(
                        ["assessment", [b["book"], b["version"]]]
                    ):
                        raise ValueError("Invalid assessment linkage")
                    active["assessments"][(b["book"], b["version"])] = b
    finally:
        db.close()
    if not reg:
        raise ValueError("No verified source registration by this cutoff")
    if any(a["valuation"] is None for a in by_date.values()):
        raise ValueError("Incomplete source transaction")
    return reg, dict(rows=rows, head=head, last_seal=latest.isoformat()), by_date


def common_opportunity(d, packet, inception):
    if (
        close(d) <= max(stamp(SPEC["registered_utc"]), stamp(inception))
        or packet["valuation"]["session_number"] >= POLICY["primary_at"]
    ):
        return "outside_registration", None
    if not packet["timely"]:
        return "late_signal", None
    market = packet["market"]
    if not market:
        return "signal_market_gap", None
    ops = list(packet["opportunities"].values())
    active = [
        o
        for o in ops
        if o["status"] == "PROPOSED"
        and o["underlying"] == "QQQ"
        and o["direction"] == "bullish"
        and o["implementation"]["symbol"] == "QQQ"
        and o["implementation"]["side"] == "buy"
        and o["implementation"]["target_weight"] == 1.0
    ]
    if not active:
        return ("no_positive_signal" if ops else "no_tactical_assessment"), None
    if len(active) != 1:
        return "ambiguous_signal", None
    op = active[0]
    cutoff = stamp(op["information_cutoff"])
    if (
        not close(d) <= cutoff <= stamp(packet["wall"])
        or any(stamp(q["available_at"]) > cutoff for q in market["quotes"].values())
        or not any(
            s.get("symbol") == "QQQ" and s["sha256"] == market["receipts"]["QQQ"]
            for s in op["sources"]
        )
    ):
        return "signal_source_unavailable", None
    for b in ("C", "D"):
        a = packet["assessments"].get((b, op["version_id"]))
        if (
            not a
            or a["opportunity_id"] != op["opportunity_id"]
            or a["status"] != "PROPOSED"
        ):
            return "no_common_assessment", None
    return "eligible", op
