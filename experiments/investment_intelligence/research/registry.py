"""Forensic read of the original prospective ledger. Only aggregates leave the registry."""

import hashlib
import json
import math
import shutil
import sqlite3
import tempfile
from collections import Counter
from contextlib import closing
from datetime import date, datetime, time as clock_time, timedelta
from pathlib import Path

from experiments.phase_v.registry.engine import HORIZONS, canonical
from experiments.phase_vi.shadow.common import NY, next_session, stamp
from experiments.operational_integration.operations.sources import read_lock
from experiments.phase_vi_hardening.reporting import custody

REG = Path.home() / "Library/Application Support/EquityDecisionResearch"
BASELINE = "2026-12-02T21:37:12.436155+00:00"
BASE_COUNT = 681


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def material(record):
    """Within-source comparison only. Exclude generation, market marks and ingestion clocks."""
    raw = record["raw"]
    keys = {
        "snapshot": (
            "plan_id",
            "plan_version",
            "thesis_id",
            "thesis_version",
            "holding_horizon",
            "classification",
            "invalidation",
            "gate_blockers",
            "valuation_bear_price",
            "valuation_base_price",
            "valuation_bull_price",
        ),
        "capital_opportunity": (
            "strategy_source",
            "thesis_summary",
            "blockers",
            "reasons",
            "key_evidence",
            "shares",
            "order_draft",
        ),
        "capital_generation": ("action",),
        "published_opportunity": (
            "holding_horizon",
            "plan_id",
            "plan_version",
            "thesis_id",
            "thesis_version",
            "invalidation",
            "gate_blockers",
            "valuation_bear_price",
            "valuation_base_price",
            "valuation_bull_price",
            "strongest_positive_evidence",
            "strongest_negative_evidence",
        ),
        "journal": ("opportunity_id", "state", "reason", "thesis", "invalidation"),
    }.get(record["origin"])
    if keys is None:
        # Publication envelopes have their own delivery identity; they are not new forecasts.
        keys = (
            ("decision_code",)
            if record["origin"] == "publication"
            else tuple(sorted(raw))
        )
    return digest(
        [
            record["origin"],
            record.get("ticker"),
            record["action"],
            {k: raw.get(k) for k in keys},
        ]
    )


def schedule(sealed):
    anchor = next_session(stamp(sealed).astimezone(NY).date())
    end = anchor
    checkpoints = {}
    for n in range(1, max(HORIZONS) + 1):
        end = next_session(end)
        if n in HORIZONS:
            checkpoints[n] = str(end)
    return str(anchor), checkpoints


def summarize(events, cutoff):
    source = [(ident, seal, r) for kind, ident, seal, r in events if kind == "decision"]
    marks = {
        key: (stamp(sealed), r)
        for kind, key, sealed, r in events
        if kind == "market_mark"
    }
    by_id = {ident: (seal, r) for ident, seal, r in source}
    horizons = {}
    material_keys = set()
    orig = Counter()
    stat = Counter()
    by_clock = Counter()
    by_status = Counter()
    for ident, seal, r in source:
        time, save = stamp(r["source_time"]), stamp(seal)
        if time > save or save > cutoff:
            raise ValueError("registry clocks out of order")
        lag = (save - time).total_seconds()
        expected = "timely" if lag <= 86400 else "late"
        if (
            r["origin"] == "published_opportunity"
            and r["raw"].get("origin_clock") == "publication_only"
        ):
            expected = "publication_time_only"
        if r["capture_cohort"] != expected:
            raise ValueError("capture cohort mismatch")
        fields = [r["origin"], r["source_id"]]
        if r["origin"] != "capital_opportunity":
            fields.append(r["raw"])
        if digest(fields) != ident:
            raise ValueError("decision ID differs from frozen origin identity")
        if str(time.astimezone(NY).date()) != r["origin_session"]:
            raise ValueError("native origin date differs")
        raw = r["raw"]
        fields = r["fields"]
        origin = r["origin"]
        orig[origin] += 1
        by_status[r["action"]] += 1
        ref = {
            "snapshot": "created_at",
            "capital_opportunity": "decision_timestamp",
            "capital_generation": "member_time",
            "journal": "recorded_at",
            "publication": None,
            "published_opportunity": "generated_at",
        }.get(origin)
        raw_time = raw.get(ref) if ref else None
        if origin == "publication":
            raw_time = (raw.get("receipt") or {}).get("timestamp")
        by_clock[
            "matches_native_clock"
            if raw_time and stamp(raw_time) == time
            else "source_time_only_or_different_native_clock"
        ] += 1
        stat["late_captures"] += int(lag > 86400)
        stat["publication_only_clocks"] += int(
            raw.get("origin_clock") == "publication_only"
        )
        stat["explicit_forecast_horizon"] += int(bool(fields.get("forecast")))
        stat["explicit_forecast_probability"] += int(
            (fields.get("forecast") or {}).get("probability_positive") is not None
        )
        stat["missing_explicit_information_cutoff"] += int(
            not raw.get("information_cutoff")
        )
        if r.get("ticker"):
            stat["security_markout_eligible"] += 1
            stat["mapped_sector"] += int(bool(fields.get("sector_etf")))
        if raw.get("market_session"):
            stat["dated_source_market_sessions"] += 1
            stat["market_session_before_generation_date"] += int(
                raw["market_session"] < str(time.astimezone(NY).date())
            )
        material_keys.add(material(r))
        d = save.astimezone(NY).date()
        if d not in horizons:
            horizons[d] = schedule(seal)
    if len(by_id) != len(source):
        raise ValueError("duplicate decision identity")
    due = Counter()
    recorded = Counter()
    date_pairs = Counter()
    identity = set()
    last = cutoff.astimezone(NY)
    through = last.date() if last.hour >= 18 else last.date() - timedelta(days=1)
    for _, seal, r in source:
        if not r.get("ticker"):
            continue
        anchor, dates = horizons[stamp(seal).astimezone(NY).date()]
        for n, end in dates.items():
            due[n] += end <= str(through)
            date_pairs[anchor, n, end] += 1
    for kind, key, seal, r in events:
        if kind != "outcome":
            continue
        dec = r["decision_id"]
        n = r["sessions"]
        if (
            dec not in by_id
            or n not in HORIZONS
            or key != dec + "/" + str(n)
            or (dec, n) in identity
        ):
            raise ValueError("invalid outcome identity")
        identity.add((dec, n))
        source_seal, op = by_id[dec]
        anchor, ends = horizons[stamp(source_seal).astimezone(NY).date()]
        if (
            not op.get("ticker")
            or r["origin_close"] != anchor
            or r["end_close"] != ends[n]
        ):
            raise ValueError("outcome differs from registered mark dates")
        previous = date.fromisoformat(anchor)
        days = [anchor]
        for _ in range(n):
            previous = next_session(previous)
            days.append(str(previous))
        # The original evaluator uses its standalone registry import path.
        from experiments.phase_vi.shadow import market as _frozen_market  # noqa: F401
        from experiments.phase_v.registry.evaluate import markout

        outcome_seal = stamp(seal)
        end_gate = datetime.combine(date.fromisoformat(ends[n]), clock_time(18), NY)
        if outcome_seal < end_gate or outcome_seal > cutoff:
            raise ValueError("outcome predates registered 18:00 NY gate")

        def frozen(sym):
            keys = [sym + "/" + anchor] + [
                sym + "/" + a + "/" + b for a, b in zip(days, days[1:])
            ]
            path = {}
            level = 1.0
            terminal = None
            for i, (id_, day) in enumerate(zip(keys, days)):
                if id_ not in marks:
                    raise ValueError("incomplete frozen price path")
                observed, m = marks[id_]
                if (
                    m["symbol"] != sym
                    or m["date"] != day
                    or m["previous"] != (days[i - 1] if i else None)
                    or observed > outcome_seal
                    or observed
                    < datetime.combine(date.fromisoformat(day), clock_time(18), NY)
                ):
                    raise ValueError("wrong market mark identity or clock")
                if (
                    not math.isfinite(m["gross"])
                    or not math.isfinite(m["nominal_close"])
                    or min(m["gross"], m["nominal_close"]) <= 0
                    or (i == 0 and m["gross"] != 1)
                ):
                    raise ValueError("invalid frozen link")
                level *= m["gross"]
                path[day] = (level, m["nominal_close"])
                terminal = m
            return path, terminal["known_splits"], terminal["source_sha256"]

        expected = markout(
            op, days, frozen, str(stamp(source_seal).astimezone(NY).date())
        )
        for key, value in expected.items():
            actual = r[key]
            match = (
                math.isclose(value, actual, rel_tol=1e-10, abs_tol=1e-10)
                if isinstance(value, float) and isinstance(actual, (int, float))
                else value == actual
            )
            if not match:
                raise ValueError("frozen markout differs: " + key)
        recorded[n] += 1

    native_groups = len({r["decision_group"] for _, _, r in source})
    source_days = {r["origin_session"] for _, _, r in source}
    return {
        "decision_records": len(source),
        "unique_event_ids": len(by_id),
        "duplicate_event_ids": len(source) - len(by_id),
        "source_clock": dict(by_clock),
        "origins": dict(orig),
        "actions": dict(by_status),
        "capture_and_forecast": dict(stat),
        "native_decision_groups": native_groups,
        "repeat_events_within_native_groups": len(source) - native_groups,
        "origin_specific_material_signatures": len(material_keys),
        "repeat_material_snapshots_within_same_origin": len(source)
        - len(material_keys),
        "origin_sessions": len(source_days),
        "seal_sessions": len(horizons),
        "observed_outcomes": len(identity),
        "outcomes_due": sum(due.values()),
        "due_missing": sum(due.values()) - len(identity),
        "frozen_mark_records": len(marks),
        "checkpoints": [
            {"anchor": a, "horizon": h, "eligible_end": b, "security_records": v}
            for (a, h, b), v in sorted(date_pairs.items())
        ],
        "outcomes_by_horizon": {
            str(n): {"due": due[n], "observed": recorded[n]} for n in HORIZONS
        },
        "independent_forecasts": None,
        "interpretation": "A source-generation clock establishes when a record existed. A field-level information cutoff requires dated inputs. Within-origin material signatures do not prove economic independence across capital, snapshot and publication sources. No-action outcomes describe omitted security exposure.",
    }


def audit(as_of, home=REG, *, native_member=None):
    cutoff = stamp(as_of)
    cached = []
    head = "0" * 64
    with tempfile.TemporaryDirectory() as temp:
        target = Path(temp) / "ledger.sqlite3"
        with (home / "cycle.lock").open("rb") as lock:
            read_lock(lock)
            for suffix in ("", "-wal"):
                p = home / ("ledger.sqlite3" + suffix)
                if custody.regular(p, missing=bool(suffix)):
                    shutil.copyfile(p, Path(str(target) + suffix))
        with closing(sqlite3.connect(target.as_uri() + "?mode=ro", uri=True)) as db:
            prev_time = None
            for seq, kind, ident, seal, raw, prev, hexdigest in db.execute(
                "SELECT seq,kind,id,sealed,body,prev,hash FROM ledger ORDER BY seq"
            ):
                at = stamp(seal)
                if at > cutoff:
                    break
                if prev_time and at < prev_time:
                    raise ValueError("seal moved backward")
                if (
                    seq != len(cached) + 1
                    or prev != head
                    or digest([head, kind, ident, seal, raw]) != hexdigest
                ):
                    raise ValueError("source chain failed")
                cached.append((kind, ident, seal, json.loads(raw)))
                head = hexdigest
                prev_time = at
        native = {}
        if native_member:
            from experiments.phase_vi.engines.source_adapter import read_registry
            from .native import INCEPTION, canonical_events

            if cutoff >= stamp(INCEPTION):
                snap = read_registry(target, cutoff, registered_at=INCEPTION)
                native = canonical_events(snap, native_member, cutoff)
    baseline_time = stamp(BASELINE)
    historical = [r for r in cached if stamp(r[2]) <= baseline_time]
    baseline = summarize(historical, min(cutoff, baseline_time))
    if cutoff >= baseline_time and baseline["decision_records"] != BASE_COUNT:
        raise ValueError("original 681 decision prefix differs")
    result = {
        "status": "verified",
        "original_cutoff": BASELINE,
        "original": baseline,
        "live": summarize(cached, cutoff),
        "as_of": cutoff.isoformat(),
        "registered_checkpoints": list(HORIZONS),
        "source": "Phase V verified read-only ledger prefix",
        "outcome_origin": "Next regular US session strictly after NY seal date. Endpoint is 1/5/10/20/60/126 sessions later; prices eligible from 18:00 NY.",
    }

    return (result, native) if native_member is not None else result
