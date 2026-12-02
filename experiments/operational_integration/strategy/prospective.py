"""Registered QQQ spread diagnostic. The scheduler has no trading capability."""

import fcntl
import json
import os
from datetime import UTC, date, datetime, timedelta
from hashlib import sha256
from pathlib import Path

from experiments.operational_integration.broker.adapter import Reader, venue_books
from experiments.operational_integration.broker.transport import BrokerError, CodexMCP
from experiments.phase_vi.execution.calendar_clock import NY, session, stamp
from experiments.phase_vi.execution.simulator import execution_price, transaction_fee
from experiments.phase_vi.shadow.common import HOME, close, previous_session
from experiments.phase_vi_hardening.controls.source import (
    common_opportunity,
    read_prefix,
)
from experiments.phase_vi_hardening.reporting import custody
from experiments.phase_vi_hardening.reporting.evidence import fixed_source

RAW = Path(__file__).with_name("quote_cost_registration.json").read_bytes()
SPEC_SHA = "21f0969e7728a0bbbb015e3e816d892f9a66fae3d836f17332c8adcc7703497e"
if sha256(RAW).hexdigest() != SPEC_SHA:
    raise ValueError("QQQ cost registration has changed")
SPEC = json.loads(RAW)
REGISTERED = stamp(SPEC["registered_at_utc"])
HOME_COST = Path.home() / "Library/Application Support/EquityQQQQuoteDiagnostic"
# A future independently reviewed artifact must cover the named market, venue, purpose
# and numeric derived-data retention. Technical availability of a quote cannot grant this right.
REVIEWED_GRANT = None


def retention_verified(at):
    grant = REVIEWED_GRANT
    if not grant:
        return False
    if (
        grant["scope"]
        != "authenticated US.QQQ NASDAQ venue research use and private derived-cost retention"
    ):
        return False
    if not stamp(grant["starts_at"]) <= at < stamp(grant["expires_at"]):
        return False
    root = Path.home() / "Library/Application Support/EquityBrokerResearch"
    custody.private_directory(root)
    raw = custody.read(root / "quote-cost-grant", private=True, missing=True)
    return (
        raw is not None and sha256(raw).hexdigest() == grant["reviewed_original_sha256"]
    )


def source_at(at):
    day = at.astimezone(NY).date()
    prior = previous_session(day)
    with fixed_source(HOME, prospective=True) as (db, inception):
        mirror = next(
            Path(r[2]) for r in db.execute("PRAGMA database_list") if r[1] == "main"
        )
        reg, _, days = read_prefix(mirror, at)
    if (
        reg["mode"] != "prospective"
        or reg["registered_at"] != inception["registered_at"]
    ):
        return "wrong_registration", None
    packet = days.get(prior)
    if not packet:
        return "previous_source_packet_missing", None
    status, op = common_opportunity(prior, packet, reg["registered_at"])
    if not op or status != "eligible":
        return status, None
    sealed = stamp(packet["wall"])
    if not REGISTERED < sealed < at or stamp(op["created_at"]) != sealed:
        return "source_outside_registration", None
    return "eligible", {"id": op["version_id"], "sealed": sealed.isoformat()}


def fresh_record():
    with CodexMCP() as conn:
        return Reader(conn, provenance="authenticated_mcp").read(
            "quote_order_book", {"code": "US.QQQ", "num": 1}
        )


def bounds(day):
    end = stamp(close(day))
    return end - timedelta(minutes=15), end - timedelta(minutes=10)


def economic_result(record, op, at):
    """In-memory caller must have verified rights. Use exactly the registered single venue."""
    left, right = bounds(at.astimezone(NY).date())
    if record.get("provenance") != "authenticated_mcp":
        raise ValueError("unauthenticated quote")
    if not left <= stamp(record["received_at"]) <= at < right:
        raise ValueError("receipt outside eligible slot")
    book = [
        q
        for q in venue_books(
            record, "US.QQQ", decision_at=at.isoformat(), max_age_seconds=5
        )
        if q["venue"] == "NASDAQ"
    ]
    if len(book) != 1:
        raise ValueError("missing or ambiguous NASDAQ venue")
    q = book[0]
    if not left <= stamp(q["asof"]) < right or stamp(q["asof"]) <= stamp(op["sealed"]):
        raise ValueError("quote source outside eligible window")
    if min(q["bid_size"], q["ask_size"]) < 1:
        raise ValueError("insufficient displayed size")
    mid = (q["bid"] + q["ask"]) / 2

    def cost(ask):
        px = execution_price(ask, 1)
        return px + transaction_fee(1, px) - mid

    observed, modeled = cost(q["ask"]), cost(mid * 1.0005)
    if mid + max(observed, modeled) > 25000:
        raise ValueError("simulated funding insufficient")
    return {
        "observed_minus_modeled_usd": observed - modeled,
        "difference_bps_of_midpoint": (observed - modeled) / mid * 10000,
    }


def _attempt(start, clock, source, rights, broker):
    status, op = source(start)
    if status != "eligible":
        return {"status": status, "economic_observations": 0}
    header = {"decision_version": op["id"], "prior_sealed_at": op["sealed"]}
    now = stamp(clock())
    left, right = bounds(start.astimezone(NY).date())
    if not left <= start <= now < right:
        return {**header, "status": "missed_slot", "economic_observations": 0}
    if not rights(now):
        return {
            **header,
            "status": "numeric_retention_rights_unverified",
            "economic_observations": 0,
        }
    record = broker()
    observed_at = stamp(clock())
    if not rights(observed_at):
        return {**header, "status": "rights_expired", "economic_observations": 0}
    data = economic_result(record, op, observed_at)
    return {
        **header,
        "status": "observed",
        "economic_observations": 1,
        "receipt_at": record["received_at"],
        "evaluated_at": observed_at.isoformat(),
        "private_derived": data,
    }


def _safe(result):
    return {
        k: result[k]
        for k in ("status", "economic_observations", "session", "registration_sha256")
        if k in result
    }


def _run(home, clock, source, rights, broker):
    at = stamp(clock())
    d = at.astimezone(NY).date()
    cell = {
        "session": d.isoformat(),
        "registration_sha256": SPEC_SHA,
        "economic_observations": 0,
    }
    if (
        at <= REGISTERED
        or d < date.fromisoformat(SPEC["first_possible_session"])
        or not session(d)
    ):
        return {**cell, "status": "outside_registered_sessions"}
    left, right = bounds(d)
    if at < left:
        return {**cell, "status": "not_due"}
    custody.private_directory(home, create=True)
    guard = os.open(home / "slot.lock", os.O_NOFOLLOW | os.O_CREAT | os.O_RDWR, 0o600)
    with os.fdopen(guard, "r+b") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        target = home / (d.isoformat() + ".json")
        reserve = home / (d.isoformat() + ".attempt.json")
        old = custody.read(target, private=True, missing=True)
        if old is not None:
            return _safe(json.loads(old))
        now = stamp(clock())
        if custody.read(reserve, private=True, missing=True) is not None:
            cell["status"] = "interrupted_attempt_no_backfill"
        elif not left <= at <= now < right:
            cell["status"] = "missed_slot"
        else:
            custody.publish(
                reserve,
                json.dumps({**cell, "attempt_at": now.isoformat()}).encode(),
                private=True,
            )
            try:
                cell.update(_attempt(now, clock, source, rights, broker))
            except (
                OSError,
                KeyError,
                ValueError,
                TypeError,
                BrokerError,
                TimeoutError,
            ) as exc:
                cell.update(
                    status="source_or_quote_unavailable", error_type=type(exc).__name__
                )
        custody.publish(
            target,
            json.dumps(cell, sort_keys=True, allow_nan=False).encode(),
            private=True,
        )
        return _safe(cell)


def scheduled_status():
    """Real current clock, verified shadow source, forced-private output, status-only public return."""
    return _run(
        HOME_COST,
        lambda: datetime.now(UTC),
        source_at,
        retention_verified,
        fresh_record,
    )
