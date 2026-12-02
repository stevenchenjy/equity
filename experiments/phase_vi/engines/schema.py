"""Versioned, source-bound observations for private research shadow portfolios."""

import json
import math
import re
from datetime import UTC, datetime, time, timedelta
from hashlib import sha256
from pathlib import Path
from ..execution.calendar_clock import EARLY, NY
from ..execution.calendar_clock import session as session

HERE = Path(__file__).resolve().parent
PROTOCOL_BYTES = (HERE / "protocol.json").read_bytes()
SPEC = json.loads(PROTOCOL_BYTES)
RULE_HASH = sha256(PROTOCOL_BYTES).hexdigest()
STATUSES = {"PROPOSED", "NO_ACTION", "DEFERRED", "REJECTED"}


def canonical(obj):
    return json.dumps(
        obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    )


def digest(obj):
    return sha256(canonical(obj).encode()).hexdigest()


def timestamp(s):
    value = s if isinstance(s, datetime) else datetime.fromisoformat(s)
    if value.utcoffset() is None:
        raise ValueError("Timestamp requires an explicit offset")
    return value.astimezone(UTC)


def stamp(dt):
    return dt.astimezone(UTC).isoformat()


def source_hash(s):
    return isinstance(s, str) and re.fullmatch(r"[0-9a-f]{64}", s) is not None


def number(x):
    return isinstance(x, (float, int)) and not isinstance(x, bool) and math.isfinite(x)


def close_at(day):
    return datetime.combine(day, time(13 if day.isoformat() in EARLY else 16), NY)


def move(day, count):
    direction = 1 if count > 0 else -1
    for _ in range(abs(count)):
        day += timedelta(days=direction)
        while not session(day):
            day += timedelta(days=direction)
    return day


def source(role, hash_value, observed, **extra):
    if not source_hash(hash_value):
        raise ValueError("Invalid source SHA-256")
    timestamp(observed)
    return dict(role=role, sha256=hash_value, available_at=observed, **extra)


def validate(record):
    if (
        record["schema_version"] != SPEC["schema_version"]
        or record["engine"] not in "ABCD"
        or len(record["engine"]) != 1
    ):
        raise ValueError("Unknown engine/schema")
    if record["status"] not in STATUSES:
        raise ValueError("Unknown opportunity disposition")
    if timestamp(record["created_at"]) < timestamp(record["information_cutoff"]):
        raise ValueError("Decision precedes its information cutoff")
    for ref in record["sources"]:
        if not source_hash(ref["sha256"]) or timestamp(ref["available_at"]) > timestamp(
            record["information_cutoff"]
        ):
            raise ValueError("Evidence receipt is missing or future-dated")
    impl = record["implementation"]
    if record["status"] == "PROPOSED":
        if (
            not isinstance(impl, dict)
            or impl.get("side") not in {"buy", "sell"}
            or not record["sources"]
        ):
            raise ValueError(
                "A proposal requires source evidence and a signed implementation"
            )
        target = impl.get("target_weight")
        if target is not None and (not number(target) or not 0 <= target <= 1):
            raise ValueError("Unfunded target")
        if impl.get("side") == "sell" and record["direction"] == "bullish":
            raise ValueError("Sell instructions cannot create bullish exposure")
    elif impl is not None:
        raise ValueError("Non-actionable record cannot authorize an order")
    if (
        digest({k: v for k, v in record.items() if k != "version_id"})
        != record["version_id"]
    ):
        raise ValueError("Opportunity digest mismatch")
    return record


def opportunity(
    engine,
    session_day,
    cutoff,
    created,
    phase,
    status,
    underlying,
    reason,
    *,
    key=None,
    implementation=None,
    direction="neutral",
    sources=(),
    observed=None,
    estimates=None,
    assumptions=None,
    missing=(),
    thesis=None,
    scenarios=None,
    downside=None,
    uncertainty=None,
    catalysts=None,
    invalidation=None,
    liquidity=None,
    instruments=(),
    portfolio=None,
    holding=None,
    source_action=None,
    source_link=None,
):
    record = dict(
        schema_version=SPEC["schema_version"],
        rule_sha256=RULE_HASH,
        engine=engine,
        engine_name=SPEC[engine]["role"],
        opportunity_id=digest(
            [engine, key if key is not None else [session_day, phase, underlying]]
        ),
        session=session_day,
        phase=phase,
        created_at=created,
        information_cutoff=cutoff,
        status=status,
        reason=reason,
        underlying=underlying,
        direction=direction,
        directional_thesis=thesis,
        sources=list(sources),
        observed_facts=observed or {},
        model_estimates=estimates or {},
        subjective_assumptions=assumptions or {},
        missing_information=list(missing),
        evidence_classification={
            "observations": "source_bound" if sources else "missing",
            "decision_basis": "existing_conditional_policy"
            if engine == "B"
            else "exploratory_registered_rule",
            "predictive_alpha": "unestablished",
            "execution_evidence": "research_only",
        },
        holding_period=holding
        or {
            "expected_sessions": SPEC[engine]["holding_sessions"],
            "checkpoints": SPEC[engine]["checkpoints"],
            "refresh": "daily",
            "expires_at": None,
        },
        return_scenarios=scenarios,
        estimated_downside=downside,
        forecast_uncertainty=uncertainty,
        catalyst_schedule=catalysts,
        invalidation=invalidation,
        liquidity_execution_constraints=liquidity,
        available_instruments=list(instruments),
        portfolio_implications=portfolio,
        implementation=implementation,
        source_action=source_action,
        source_link=source_link,
    )
    record["version_id"] = digest(record)
    return validate(record)
