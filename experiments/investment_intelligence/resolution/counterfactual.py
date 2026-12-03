"""Immutable counterfactual outcomes for distinct sealed abstention decisions."""

from collections import Counter, defaultdict
from datetime import date
from functools import lru_cache
import hashlib
import json
from pathlib import Path

from experiments.phase_vi.shadow.common import next_session, stamp
from ..journal import key
from ..research.prices import valid
from ..research.registry import HORIZONS, REG, schedule
from . import counterfactual_marks as marks
from .versions import decision_terms

PROTOCOL_SHA = "b8acb5f3b7916585c453a9d4b94909736e13816162968e542c58ee9b5ccdb5d7"
REGISTERED_COMMIT = "c0ad5c0a9f3d0f6c9b2b30751b3247ca4bfdf386"
STATUSES = {"deferred", "rejected", "no_action"}


@lru_cache(maxsize=1)
def protocol():
    b = Path(__file__).with_name("counterfactual_protocol.json").read_bytes()
    if hashlib.sha256(b).hexdigest() != PROTOCOL_SHA:
        raise ValueError("counterfactual specification differs")
    v = json.loads(b)
    if tuple(v["horizons"]) != tuple(HORIZONS):
        raise ValueError("frozen measurement horizons differ")
    return v


@lru_cache(maxsize=1)
def sector_map():
    base = Path(__file__).resolve().parents[2] / "phase_v/registry"
    out = {}
    for name, h in (
        (
            "sectors.json",
            "7e9ca0ab94010e67a72b9bf76e8072640b9f6b32d4915e0a61a2008de9965543",
        ),
        (
            "sector_baskets.json",
            "59fbd073c3609ee675ab4e6de10b18ddb4b813b697a17e78be87ee73f1d55a46",
        ),
    ):
        raw = (base / name).read_bytes()
        if hashlib.sha256(raw).hexdigest() != h:
            raise ValueError("formation sector mapping differs from registration")
        out.update(json.loads(raw))
    return out


def initialize(db):
    db.executescript("""
    CREATE TABLE IF NOT EXISTS cf_cases(id TEXT PRIMARY KEY, subject TEXT NOT NULL, enrolled TEXT NOT NULL, body TEXT NOT NULL);
    CREATE INDEX IF NOT EXISTS cf_cases_subject ON cf_cases(subject);
    CREATE TABLE IF NOT EXISTS cf_marks(id TEXT PRIMARY KEY, stored TEXT NOT NULL, body TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS cf_outcomes(id TEXT NOT NULL, horizon INTEGER NOT NULL, component TEXT NOT NULL, stored TEXT NOT NULL, body TEXT NOT NULL,
        PRIMARY KEY(id,horizon,component), FOREIGN KEY(id) REFERENCES cf_cases(id));
    CREATE TABLE IF NOT EXISTS cf_checks(slot TEXT PRIMARY KEY, sealed TEXT NOT NULL, body TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS cf_packets(slot TEXT PRIMARY KEY, enrolled TEXT NOT NULL);
    """)
    for table in ("cf_cases", "cf_marks", "cf_outcomes", "cf_packets", "cf_checks"):
        for action in ("DELETE", "UPDATE"):
            db.execute(f"""CREATE TRIGGER IF NOT EXISTS {table}_no_{action} BEFORE {action} ON {table}
                    BEGIN SELECT RAISE(ABORT,'immutable counterfactual evidence'); END""")


def source_rows(packet):
    research = packet["research"]["opportunities"]
    obs = packet["observations"]
    allocs = {
        x["decision_key"]: x for x in packet["allocation"].get("alternatives", [])
    }
    v2 = (packet.get("resolution_registry") or {}).get("events")
    notes = (packet.get("resolution") or {}).get("cases", [])
    for i, (c, o) in enumerate(zip(research, obs, strict=True)):
        v = v2[i] if v2 is not None else None
        if v is not None and (not v["new_decision"]):
            continue
        if v is None and o["observation"] == "monitor":
            continue
        if v is not None and (
            v["opportunity_id"] != o["subject"] or v["symbol"] != c["symbol"]
        ):
            raise ValueError("counterfactual source identities differ")
        status = c["status"]
        family = c["case_family"]
        sym = c["symbol"]
        seal = stamp(packet["sealed_at"])
        if status not in STATUSES or not valid(sym):
            continue
        if c.get("source_cutoff") and stamp(c["source_cutoff"]) > seal:
            raise ValueError("research from after decision")
        a = allocs.get(c["decision_key"], {})
        n = notes[i] if i < len(notes) else {}
        native_terms = c.get("native_terms") or {}
        short = family == "tactical_directional_short" or c.get("direction") == "short"
        if short:
            mode = "short_directional_proxy"
        elif family == "portfolio_hedge":
            mode = "hedge_instrument_only"
        elif family == "strategic_beta":
            mode = "maintain_benchmark"
        elif native_terms.get("side") == "sell":
            mode = "reduction_opportunity"
        elif family in (
            "fundamental_compounder",
            "earnings_event",
            "operating_conversion",
            "market_swing",
        ):
            mode = "long_increment"
        else:
            mode = "security_only"
        anchor, ends = schedule(seal)
        explicit = c.get("sector_etf")
        sector = explicit if valid(explicit) else sector_map().get(sym)
        yield {
            "id": v["decision_id"] if v else o["decision_id"],
            "subject": o["subject"],
            "symbol": sym,
            "family": family,
            "holding_period": c["horizon"],
            "formation_sealed_at": seal.isoformat(),
            "formation_slot": packet["slot"],
            "original_source_cutoff": c.get("source_cutoff"),
            "source_decision": o["decision_id"],
            "thesis_version": v["version_id"]
            if v
            else key(["original-thesis", o["subject"], c["decision_key"]]),
            "decision_state": decision_terms(c, a),
            "from_legacy": v is None,
            "status": status,
            "directional_basis": mode,
            "original_reason": c.get("uncertainty")
            or c.get("native_reason")
            or c.get("thesis"),
            "missing": n.get("missing") or c.get("uncertainty"),
            "trigger": n.get("trigger") or c.get("invalidation"),
            "sector": sector,
            "anchor": anchor,
            "ends": {str(k): v for k, v in ends.items()},
            "cohort": "pre_registration"
            if seal <= stamp(protocol()["registered_at"])
            else "prospective",
        }


def existing_packets(db, cutoff):
    for raw, sha in db.execute(
        """SELECT body,sha FROM bundles WHERE slot LIKE 'intelligence/%'
                AND asof<=? AND slot NOT IN (SELECT slot FROM cf_packets) ORDER BY rowid""",
        (stamp(cutoff).isoformat(),),
    ):
        if (
            hashlib.sha256(raw if isinstance(raw, bytes) else raw.encode()).hexdigest()
            != sha
        ):
            raise ValueError("source decision report checksum mismatch")
        yield json.loads(raw)


@lru_cache(maxsize=2048)
def dates(anchor, last):
    day = date.fromisoformat(anchor)
    out = []
    while str(day) <= last and len(out) <= max(HORIZONS):
        out.append(str(day))
        day = next_session(day)
    return tuple(out)


def requirements(rows, asof):
    wanted = {}
    last = marks.cutoff_day(asof)
    for c in rows:
        seq = dates(c["anchor"], last)
        for sym in (c["symbol"], "SPY", c["sector"]):
            if sym:
                for req in marks.chain_links(sym, seq):
                    wanted[req[0]] = req
    return wanted


def prepare(db, home, start, *, registry_home=REG, quote_loader=marks.fetch):
    """Perform read-only and public market retrievals before the publisher's writing transaction."""
    at = stamp(start)
    if at <= stamp(protocol()["registered_at"]):
        return {"marks": {}, "errors": {}}
    cases = [json.loads(row[0]) for row in db.execute("SELECT body FROM cf_cases")]
    for p in existing_packets(db, at):
        cases.extend(source_rows(p))
    wanted = requirements(cases, at)
    if wanted:
        for row in db.execute("SELECT id FROM cf_marks"):
            wanted.pop(row[0], None)
    return marks.stage(wanted, registry_home, Path(home), at, loader=quote_loader)


def enroll(db, packet, observed):
    if db.execute(
        "SELECT 1 FROM cf_packets WHERE slot=?", (packet["slot"],)
    ).fetchone():
        return
    for c in source_rows(packet):
        prior = db.execute(
            "SELECT body FROM cf_cases WHERE subject=? ORDER BY rowid DESC LIMIT 1",
            (c["subject"],),
        ).fetchone()
        if (
            c["from_legacy"]
            and prior
            and json.loads(prior[0])["decision_state"] == c["decision_state"]
        ):
            continue
        if db.execute("SELECT 1 FROM cf_cases WHERE id=?", (c["id"],)).fetchone():
            continue
        db.execute(
            "INSERT INTO cf_cases VALUES(?,?,?,?)",
            (c["id"], c["subject"], observed, json.dumps(c, sort_keys=True)),
        )
    db.execute("INSERT INTO cf_packets VALUES(?,?)", (packet["slot"], observed))


def curve(sym, window, available):
    levels = []
    gross = 1.0
    ids = []
    for ident, _, _, _ in marks.chain_links(sym, window):
        if ident not in available:
            return None
        gross *= available[ident]["gross"]
        levels.append(gross - 1)
        ids.append(ident)
    return levels, ids


def measure(c, n, window, available, component):
    symbol = curve(c["symbol"], window, available)
    other = c["sector"] if component == "sector" else "SPY"
    if not symbol or not other:
        return None
    bench = curve(other, window, available)
    if not bench:
        return None
    returns, refs = symbol
    end = returns[-1]
    benchmark = bench[0][-1]
    # A reduction or short is measured against equal initial notional. Hedge ETF already embeds its inverse exposure.
    mode = c["directional_basis"]
    sign = -1 if mode in {"short_directional_proxy", "reduction_opportunity"} else 1
    directional = mode in {
        "short_directional_proxy",
        "long_increment",
        "reduction_opportunity",
    }
    move = sign * end if directional else None
    direction_excess = sign * (end - benchmark) if directional else None
    result = {
        "decision_id": c["id"],
        "symbol": c["symbol"],
        "component": component,
        "sessions": n,
        "origin_close": window[0],
        "end_close": window[-1],
        "comparator": other,
        "security_return": end,
        "benchmark_return": benchmark,
        "excess": end - benchmark,
        "directional_excess": direction_excess,
        "source_link_ids": list(dict.fromkeys([*refs, *bench[1]])),
        "decision_status": c["status"],
        "cohort": c["cohort"],
    }
    if component == "core":
        result.update(
            directional_basis=mode,
            notional_directional_return=move,
            missed_upside=max(move, 0) if directional else None,
            avoided_loss=max(-move, 0) if directional else None,
            missed_relative_upside=max(direction_excess, 0) if directional else None,
            avoided_relative_loss=max(-direction_excess, 0) if directional else None,
            favorable_close_excursion=max(sign * r for r in returns),
            adverse_close_excursion=min(sign * r for r in returns),
            net_execution_return=None,
            actual_portfolio_impact=None,
        )
    return result


def as_of_rows(db, table, column, t):
    return [
        json.loads(r[0])
        for r in db.execute(
            f"SELECT body FROM {table} WHERE {column}<=? ORDER BY rowid", (t,)
        )
    ]


def summary(db, asof):
    t = stamp(asof).isoformat()
    cases = as_of_rows(db, "cf_cases", "enrolled", t)
    evaluated = as_of_rows(db, "cf_outcomes", "stored", t)
    core = {
        (o["decision_id"], o["sessions"]): o
        for o in evaluated
        if o["component"] == "core"
    }
    sector = {
        (o["decision_id"], o["sessions"]): o
        for o in evaluated
        if o["component"] == "sector"
    }
    days = marks.cutoff_day(t)
    by = {}
    pending = []
    for n in HORIZONS:
        stats = {}
        for label in ("pre_registration", "prospective"):
            universe = [c for c in cases if c["cohort"] == label]
            mature = [c for c in universe if c["ends"][str(n)] <= days]
            scored = [core[(c["id"], n)] for c in mature if (c["id"], n) in core]
            signals = [s for s in scored if s["missed_upside"] is not None]
            stats[label] = {
                "decisions": len(universe),
                "calendar_matured": len(mature),
                "observed": len(scored),
                "awaiting_data": len(mature) - len(scored),
                "directional_comparisons": len(signals),
                "missed_upside_count": sum(s["missed_upside"] > 0 for s in signals),
                "avoided_loss_count": sum(s["avoided_loss"] > 0 for s in signals),
                "mean_missed_upside": sum(s["missed_upside"] for s in signals)
                / len(signals)
                if signals
                else None,
                "mean_avoided_loss": sum(s["avoided_loss"] for s in signals)
                / len(signals)
                if signals
                else None,
            }
        by[str(n)] = stats
        pending.extend(c["ends"][str(n)] for c in cases if (c["id"], n) not in core)
    results = []
    for c in cases:
        for n in HORIZONS:
            k = (c["id"], n)
            if k not in core:
                continue
            o = {k: v for k, v in core[k].items() if k != "source_link_ids"}
            s = sector.get(k)
            o.update(
                sector=c["sector"],
                sector_excess=s["excess"] if s else None,
                sector_status="observed"
                if s
                else "awaiting_bars"
                if c["sector"]
                else "unmapped",
                original_reason=c["original_reason"],
                trigger=c["trigger"],
                formation_slot=c["formation_slot"],
                holding_period=c["holding_period"],
            )
            results.append(o)
    check = db.execute(
        "SELECT body FROM cf_checks WHERE sealed<=? ORDER BY rowid DESC LIMIT 1", (t,)
    ).fetchone()
    return {
        "capture_status": json.loads(check[0]) if check else {},
        "protocol": PROTOCOL_SHA,
        "registration_commit": REGISTERED_COMMIT,
        "as_of": t,
        "unique_decisions": len(cases),
        "cohorts": dict(Counter(c["cohort"] for c in cases)),
        "dispositions": dict(Counter(c["status"] for c in cases)),
        "outcome_checkpoints": len(core),
        "next_unresolved_endpoint": min(pending, default=None),
        "by_horizon": by,
        "completed": results,
        "measurement": "Fractions of equal initial notional before costs. Only explicit directional alternatives receive missed-upside or avoided-loss estimates. Instrument and control returns alone do not measure household P&L.",
    }


def update(db, packet, asof, prepared=None):
    """Enroll decisions and seal matured outcomes inside the existing packet transaction."""
    at = stamp(asof)
    t = at.isoformat()
    if at <= stamp(protocol()["registered_at"]):
        raise ValueError("counterfactual measurement precedes registration")
    for p in existing_packets(db, at):
        enroll(db, p, t)
    enroll(db, packet, t)
    check = {
        "source_errors": (prepared or {}).get("errors", {}),
        "public_symbol_lookups": (prepared or {}).get(
            "public_requests_or_cache_reads", 0
        ),
        "staged_links": len((prepared or {}).get("marks", {})),
    }
    db.execute(
        "INSERT OR IGNORE INTO cf_checks VALUES(?,?,?)",
        (packet["slot"], t, json.dumps(check, sort_keys=True)),
    )
    available = {
        k: json.loads(body)
        for k, body in db.execute("SELECT id,body FROM cf_marks WHERE stored<=?", (t,))
    }
    for k, m in (prepared or {}).get("marks", {}).items():
        marks.check(k, m)
        if stamp(m["source_available_at"]) > at:
            continue
        if k not in available:
            db.execute(
                "INSERT INTO cf_marks VALUES(?,?,?)",
                (k, t, json.dumps(m, sort_keys=True)),
            )
            available[k] = m
    done = set(db.execute("SELECT id,horizon,component FROM cf_outcomes"))
    for c in as_of_rows(db, "cf_cases", "enrolled", t):
        path = dates(c["anchor"], marks.cutoff_day(at))
        for n in HORIZONS:
            if len(path) <= n:
                continue
            for component in ("core", "sector"):
                if (c["id"], n, component) in done:
                    continue
                o = measure(c, n, path[: n + 1], available, component)
                if o:
                    db.execute(
                        "INSERT INTO cf_outcomes VALUES(?,?,?,?,?)",
                        (c["id"], n, component, t, json.dumps(o, sort_keys=True)),
                    )
    return summary(db, at)


def verify(db, packet):
    """Rebuild the issued as-of view and every price-derived result from immutable dated links."""
    original = packet.get("counterfactual")
    if original is None:
        return
    at = stamp(packet["sealed_at"]).isoformat()
    if summary(db, at) != original:
        raise ValueError(
            "historical counterfactual packet differs from its observation ledger"
        )
    origins = {c["id"]: c for c in as_of_rows(db, "cf_cases", "enrolled", at)}
    available = {}
    for k, body, stored in db.execute(
        "SELECT id,body,stored FROM cf_marks WHERE stored<=?", (at,)
    ):
        m = json.loads(body)
        marks.check(k, m)
        if stamp(m["source_available_at"]) > stamp(stored):
            raise ValueError("counterfactual mark was unavailable at commit")
        available[k] = m
    evidence = {}
    for c in origins.values():
        slot = c["formation_slot"]
        if slot not in evidence:
            src = db.execute(
                "SELECT body,sha FROM bundles WHERE slot=?", (slot,)
            ).fetchone()
            if not src or hashlib.sha256(src[0]).hexdigest() != src[1]:
                raise ValueError("original counterfactual formation packet unavailable")
            evidence[slot] = {x["id"]: x for x in source_rows(json.loads(src[0]))}
        if evidence[slot].get(c["id"]) != c:
            raise ValueError("counterfactual enrollment differs from original decision")
    for body, stored in db.execute(
        "SELECT body,stored FROM cf_outcomes WHERE stored<=?", (at,)
    ):
        o = json.loads(body)
        if stamp(stored) < marks.gate(o["end_close"]) or any(
            stamp(available[k]["source_available_at"]) > stamp(stored)
            for k in o["source_link_ids"]
        ):
            raise ValueError("counterfactual outcome predates source availability")
        c = origins[o["decision_id"]]
        n = o["sessions"]
        if o != measure(
            c, n, dates(c["anchor"], c["ends"][str(n)]), available, o["component"]
        ):
            raise ValueError("counterfactual outcome differs from original marks")


def verify_sources(db, home, asof, *, registry_home=REG):
    """Reopen original Phase V marks or retained independent raw bar files, once per full audit."""
    cutoff = stamp(asof)
    frozen = {}
    files = defaultdict(dict)
    for k, stored, raw in db.execute(
        "SELECT id,stored,body FROM cf_marks WHERE stored<=?", (cutoff.isoformat(),)
    ):
        m = json.loads(raw)
        marks.check(k, m)
        if stamp(m["source_available_at"]) > stamp(stored):
            raise ValueError("counterfactual source link arrived after custody")
        if m["source"] == "frozen_phase_v":
            frozen[k] = m
        elif m["source"] == "public_adjusted_bars":
            files[(m["symbol"], m["receipt_file"])][k] = m
        else:
            raise ValueError("unknown counterfactual mark provider")
    if frozen != marks.read_frozen(registry_home, frozen, cutoff):
        raise ValueError("counterfactual mark differs from original Phase V ledger")
    count = 0
    root = Path(home)
    for (sym, receipt), expected in files.items():
        p = Path(receipt)
        if (
            p.is_absolute()
            or len(p.parts) != 3
            or p.parts[0] != "counterfactual-prices"
            or ".." in p.parts
        ):
            raise ValueError("invalid counterfactual receipt location")
        from experiments.phase_vi_hardening.reporting import custody

        folder = custody.private_directory(root, root / p.parent)
        if folder is None:
            raise ValueError("counterfactual receipt directory missing")
        needs = [(k, sym, m["previous"], m["date"]) for k, m in expected.items()]
        if expected != marks.receipt_links(folder / p.name, sym, needs):
            raise ValueError(
                "counterfactual market link differs from archived quote bytes"
            )
        count += len(expected)
    return {
        "phase_v_links_verified": len(frozen),
        "public_links_verified": count,
        "public_payloads_verified": len(files),
    }
