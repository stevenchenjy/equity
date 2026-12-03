"""Read contemporaneously sealed market-hour samples even after later reporting windows."""

from datetime import date
from hashlib import sha256
import json

from experiments.phase_vi.shadow.common import NY, clock, close, stamp
from experiments.phase_vi.execution.calendar_clock import session
from ..journal import slot as registered_slot

FIRST_VALIDATION = date(2026, 12, 3)


def measurement(packet):
    """Return a compact diagnostic from the original receipt; never remeasure a historical book."""
    i = packet.get("instruments", {})
    v = i.get("market_hours_validation") or {}
    seal = stamp(packet["sealed_at"])
    start = stamp(packet["started_at"])
    day = start.astimezone(NY).date()
    if (
        registered_slot(start) != packet["slot"]
        or not session(day)
        or not clock(day, 9, 30) <= start < close(day)
    ):
        raise ValueError("regular observation outside its registered callback window")
    subjects = v.get("subjects", [])
    observed = bool(
        v.get("status") == "regular_sample_observed"
        and v.get("provenance") == "authenticated_mcp"
        and i.get("auth_status") == "authenticated"
        and v.get("sample_within_session")
        and i.get("request_telemetry", {}).get("successful_reads", 0) > 0
        and subjects
    )
    if observed:
        sample, end = stamp(i["sample_started_at"]), stamp(v["cutoff"])
        if not (
            start <= sample <= end <= seal
            and end == stamp(i["completed_at"])
            and sample.astimezone(NY).date() == day
            and end <= close(day)
        ):
            raise ValueError(
                "regular broker evidence crosses the source or publication cutoff"
            )
    summaries = []
    if observed:
        for row in subjects:
            fr = row.get("leg_books", {})
            summaries.append(
                {
                    "symbol": row["symbol"],
                    "missing_fields_by_leg": row.get("missing_fields_by_leg"),
                    "feedback": {k: x.get("status") for k, x in fr.items()},
                    "underlying_book": (row.get("underlying_book") or {}).get("status"),
                    "provider_state": row.get("provider_sessions", {})
                    .get("underlying", {})
                    .get("provider_state"),
                    "term_coverage": bool(row.get("complete_standard_contract_terms")),
                    "greeks_iv_volume_oi": bool(
                        row.get("greeks_iv_volume_open_interest")
                    ),
                    "complete_book_set": bool(row.get("complete_four_book_set")),
                    "synchronized_underlying_and_vertical": bool(
                        row.get("synchronized_underlying_and_vertical")
                    ),
                    "provider_confirmed_regular": bool(
                        row.get("vertical_regular_session_confirmed")
                    ),
                    "security_states_usable": bool(
                        row.get("vertical_reported_security_states_usable")
                    ),
                    "net_price_status": row.get("vertical_price_evidence"),
                    "firm_atomic_quote": bool(row.get("firm_atomic_quote_verified")),
                    "linked_margin_estimates": bool(
                        row.get("margin_initial_estimate")
                        and row.get("margin_maintenance_estimate")
                    ),
                    "short_fee_estimate": bool(row.get("short_fee_estimate")),
                }
            )
    return {
        "slot": packet["slot"],
        "sealed_at": packet["sealed_at"],
        "broker_checked_at": v.get("cutoff"),
        "authenticated_regular_sample": observed,
        "status": v.get("status") or "unavailable",
        "subjects": summaries,
        "denied_reads": v.get("entitlement_observations", {}).get("denied_reads", []),
    }


def session_day(db, packet, day):
    prefix = f"intelligence/{day}/regular-"
    seal = stamp(packet["sealed_at"])
    prior = db.execute(
        "SELECT slot,body,sha FROM bundles WHERE published=1 AND slot>=? AND slot<? ORDER BY rowid",
        (prefix, prefix + "~"),
    )
    reports = []
    for slot, body, digest in prior:
        if sha256(body).hexdigest() != digest:
            raise ValueError("sealed regular-session packet digest failed")
        saved = json.loads(body)
        if saved.get("slot") != slot:
            raise ValueError("sealed regular-session slot differs")
        if stamp(saved["sealed_at"]) <= seal:
            reports.append(measurement(saved))
    if packet["slot"].startswith(prefix) and not any(
        x["slot"] == packet["slot"] for x in reports
    ):
        reports.append(measurement(packet))
    samples = [r for r in reports if r["authenticated_regular_sample"]]
    if samples:
        status = "observed"
    elif not session(day):
        status = "no_scheduled_session"
    elif seal < clock(day, 9, 30):
        status = "pending_regular_open"
    elif seal >= close(day):
        status = "session_closed_without_verified_sample"
    elif reports:
        status = "regular_checks_without_verified_sample"
    else:
        status = "awaiting_first_regular_callback"
    pairs = [s for r in samples for s in r["subjects"]]
    return {
        "date": day.isoformat(),
        "status": status,
        "scheduled_open": clock(day, 9, 30).isoformat() if session(day) else None,
        "scheduled_close": close(day).isoformat() if session(day) else None,
        "regular_publications": len(reports),
        "authenticated_regular_samples": len(samples),
        "sample_index": [
            {
                "slot": r["slot"],
                "sealed_at": r["sealed_at"],
                "status": r["status"],
                "authenticated_regular_sample": r["authenticated_regular_sample"],
                "synchronized_verticals": sum(
                    x["synchronized_underlying_and_vertical"] for x in r["subjects"]
                ),
                "provider_confirmed_usable_verticals": sum(
                    x["synchronized_underlying_and_vertical"]
                    and x["provider_confirmed_regular"]
                    and x["security_states_usable"]
                    for x in r["subjects"]
                ),
                "firm_atomic_quotes": sum(
                    x["firm_atomic_quote"] for x in r["subjects"]
                ),
            }
            for r in reports
        ],
        "first_verified_slot": samples[0]["slot"] if samples else None,
        "latest_verified_sample": samples[-1] if samples else None,
        "latest_attempt": {k: reports[-1][k] for k in ("slot", "sealed_at", "status")}
        if reports
        else None,
        "complete_book_sets": sum(s["complete_book_set"] for s in pairs),
        "synchronized_verticals": sum(
            s["synchronized_underlying_and_vertical"] for s in pairs
        ),
        "provider_confirmed_usable_verticals": sum(
            s["synchronized_underlying_and_vertical"]
            and s["provider_confirmed_regular"]
            and s["security_states_usable"]
            for s in pairs
        ),
        "firm_atomic_quotes": sum(s["firm_atomic_quote"] for s in pairs),
    }


def daily(db, packet):
    day = stamp(packet["started_at"]).astimezone(NY).date()
    today = session_day(db, packet, day)
    return {
        "as_of": packet["sealed_at"],
        "current_session": today,
        "december_3_validation": today
        if day == FIRST_VALIDATION
        else session_day(db, packet, FIRST_VALIDATION),
    }
