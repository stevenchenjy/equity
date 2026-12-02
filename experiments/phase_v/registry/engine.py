"""Private append-only evidence ledger. Every record is a research observation."""

import hashlib
import json
import math
import os
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

NY = ZoneInfo("America/New_York")
UTC = timezone.utc
HORIZONS = (1, 5, 10, 20, 60, 126)
HOME = Path.home() / "Library/Application Support/EquityDecisionResearch"
RUNTIME = Path.home() / "LocalRuntime/equity"
FIELDS = {
    "thesis": (
        "thesis",
        "hypothesis",
        "thesis_summary",
        "reason",
        "reasoning",
        "thesis_id",
    ),
    "sources": ("sources", "source_url", "valuation_source"),
    "source_quality": ("source_quality", "data_confidence"),
    "positive_evidence": (
        "positive_evidence",
        "strongest_positive_evidence",
        "supporting_points",
        "key_evidence",
    ),
    "negative_evidence": (
        "negative_evidence",
        "strongest_negative_evidence",
        "counterpoints",
        "countercase",
    ),
    "missing_evidence": (
        "missing_evidence",
        "gate_blockers",
        "blockers",
        "pending_requirements",
    ),
    "return_scenarios": ("return_scenarios",),
    "downside": ("downside", "downside_case", "valuation_bear_price"),
    "uncertainty": ("uncertainty", "confidence", "investment_conviction"),
    "catalysts": ("catalysts", "earnings_event_review"),
    "holding_period": (
        "holding_period",
        "holding_horizon",
        "valuation_horizon",
        "horizon",
    ),
    "invalidation": ("invalidation", "recheck_condition"),
    "alternatives": ("alternatives",),
    "portfolio_correlation": ("portfolio_correlation",),
    "capital_requirement": (
        "capital_requirement",
        "estimated_notional",
        "capital_budget_basis",
    ),
    "estimated_execution_cost": ("estimated_execution_cost",),
    "instruments": ("instruments", "instrument_kind"),
    "sector_etf": ("sector_etf",),
    "forecast": ("forecast",),
}


def canonical(o):
    return json.dumps(
        o, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    )


def sha(b):
    return hashlib.sha256(b).hexdigest()


def aware(s):
    dt = datetime.fromisoformat(s)
    if dt.utcoffset() is None:
        raise ValueError("aware timestamp required")
    return dt.astimezone(UTC)


def now():
    return datetime.now(UTC).isoformat()


def open_db(directory=HOME):
    os.umask(0o077)
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    db = sqlite3.connect(directory / "ledger.sqlite3", timeout=120)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA journal_mode=WAL")
    db.executescript("""
        CREATE TABLE IF NOT EXISTS ledger(
            seq INTEGER PRIMARY KEY, kind TEXT NOT NULL, id TEXT NOT NULL,
            sealed TEXT NOT NULL, body TEXT NOT NULL, prev TEXT NOT NULL, hash TEXT NOT NULL,
            UNIQUE(kind,id));
        CREATE TABLE IF NOT EXISTS files(path TEXT PRIMARY KEY, stamp TEXT NOT NULL);
        CREATE TRIGGER IF NOT EXISTS stop_edit BEFORE UPDATE ON ledger BEGIN
            SELECT RAISE(ABORT,'immutable'); END;
        CREATE TRIGGER IF NOT EXISTS stop_remove BEFORE DELETE ON ledger BEGIN
            SELECT RAISE(ABORT,'immutable'); END;
    """)
    return db


def inspect_db(directory):
    path = directory / "ledger.sqlite3"
    db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=120)
    db.row_factory = sqlite3.Row
    return db


def security_identifier(value):
    if isinstance(value, str) and re.fullmatch(
        r"[A-Z][A-Z0-9.\-]{0,12}", value.strip().upper()
    ):
        return value.strip().upper()
    return None


def append(db, kind, key, body, sealed):
    """Caller holds BEGIN IMMEDIATE. The prior committed chain head binds every append."""
    if db.execute("SELECT 1 FROM ledger WHERE kind=? AND id=?", (kind, key)).fetchone():
        return False
    prior = db.execute("SELECT hash FROM ledger ORDER BY seq DESC LIMIT 1").fetchone()
    prev = prior[0] if prior else "0" * 64
    encoded = canonical(body)
    digest = sha(canonical([prev, kind, key, sealed, encoded]).encode())
    db.execute(
        "INSERT INTO ledger(kind,id,sealed,body,prev,hash) VALUES(?,?,?,?,?,?)",
        (kind, key, sealed, encoded, prev, digest),
    )
    return True


def verify(db):
    prev, count = "0" * 64, 0
    for r in db.execute("SELECT * FROM ledger ORDER BY seq"):
        expected = sha(
            canonical([prev, r["kind"], r["id"], r["sealed"], r["body"]]).encode()
        )
        if r["prev"] != prev or r["hash"] != expected or r["seq"] != count + 1:
            raise ValueError("broken evidence chain")
        prev, count = expected, count + 1
    return count, prev


def extracted(raw):
    data = {**(raw.get("observation") or {}), **(raw.get("research_case") or {}), **raw}
    result = {}
    for k, aliases in FIELDS.items():
        result[k] = next(
            (
                data[a]
                for a in aliases
                if a in data and data[a] not in (None, "", [], {})
            ),
            None,
        )
    result["valuation_prices"] = data.get("scenario_prices") or {
        k: data.get("valuation_" + k + "_price") for k in ("bear", "base", "bull")
    }
    result["missing_fields"] = [k for k in FIELDS if result[k] is None]
    return result


def seal(
    db,
    origin,
    key,
    stamp,
    raw,
    ticker,
    action,
    installed,
    sealed,
    sector_map=None,
    sector_digest=None,
):
    source_time, capture_time = aware(stamp), aware(sealed)
    if source_time > capture_time:
        raise ValueError("future source timestamp")
    if source_time < aware(installed):
        return False
    original_ticker = ticker
    ticker = security_identifier(ticker)
    fields = extracted(raw)
    if fields["sector_etf"] is not None:
        fields["sector_etf"] = security_identifier(fields["sector_etf"])
        if not fields["sector_etf"] and "sector_etf" not in fields["missing_fields"]:
            fields["missing_fields"].append("sector_etf")
    if fields["sector_etf"] is None and sector_map:
        fields["sector_etf"] = sector_map.get(ticker)
        if fields["sector_etf"]:
            fields["sector_mapping_basis"] = "frozen sector crosswalk at capture"
            fields["sector_mapping_sha256"] = sector_digest
            fields["missing_fields"].remove("sector_etf")
    forecast = fields.get("forecast")
    if forecast is not None:
        if (
            not isinstance(forecast, dict)
            or type(forecast.get("sessions")) is not int
            or forecast["sessions"] not in HORIZONS
        ):
            raise ValueError("explicit supported forecast horizon required")
        for k in ("probability_positive", "target_price"):
            if k in forecast:
                x = forecast[k]
                if (
                    type(x) not in (int, float)
                    or not math.isfinite(x)
                    or (k == "target_price" and x <= 0)
                    or (k == "probability_positive" and not 0 <= x <= 1)
                ):
                    raise ValueError("invalid forecast scalar")
    cohort = (
        "timely" if (capture_time - source_time).total_seconds() <= 86400 else "late"
    )
    if (
        origin == "published_opportunity"
        and raw.get("origin_clock") == "publication_only"
    ):
        cohort = "publication_time_only"
    # Retain versions as independent evidence; cluster same-source repeated
    # snapshots of a named plan/opportunity on the same decision session.
    anchor = next(
        (
            raw[k]
            for k in (
                "opportunity_id",
                "plan_id",
                "thesis_id",
                "decision_id",
                "decision_fingerprint",
            )
            if isinstance(raw.get(k), str) and raw[k].strip()
        ),
        key,
    )
    session = str(source_time.astimezone(NY).date())
    group = sha(canonical([origin, anchor, ticker, session]).encode())
    body = dict(
        origin=origin,
        source_id=key,
        source_time=stamp,
        ticker=ticker,
        action=action,
        decision_group=group,
        origin_session=session,
        execution_status="unlinked",
        ticker_status="usable"
        if ticker
        else ("unsupported" if original_ticker else "not_supplied"),
        capture_cohort=cohort,
        fields=fields,
        raw=raw,
    )
    # A content-addressed capital decision may be repackaged by several generations.
    identity_items = (
        [origin, key] if origin == "capital_opportunity" else [origin, key, raw]
    )
    identity = sha(canonical(identity_items).encode())
    return append(db, "decision", identity, body, sealed)
