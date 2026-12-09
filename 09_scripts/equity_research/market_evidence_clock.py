"""Read the date of the published, source-bound snapshot separately from the due session."""
from __future__ import annotations

import csv
from datetime import date, datetime
import hashlib
import io
from pathlib import Path

from daily_common import is_us_market_session_date, latest_published_market_session
from market_backup import verify_binding


def observed_clock(root: Path, current: datetime) -> dict[str, str | None]:
    required = latest_published_market_session(current).isoformat()
    result = {"required": required, "latest_validated": None}
    path = root / "03_source_data/equity_research/market_data_snapshot.csv"
    try:
        body = path.read_bytes()
        rows = list(csv.DictReader(io.StringIO(body.decode("utf-8"))))
        sessions = {row["market_session_date"] for row in rows}
        if len(sessions) != 1 or any(row["data_quality_label"] != "ok" for row in rows):
            return result
        day = date.fromisoformat(sessions.pop())
        if day.isoformat() > required or not is_us_market_session_date(day):
            return result
        if verify_binding(root, [row["ticker"] for row in rows], rows, hashlib.sha256(body).hexdigest(), as_of=current):
            result["latest_validated"] = day.isoformat()
    except (OSError, UnicodeError, ValueError, KeyError, TypeError, csv.Error):
        pass
    return result


def close_stamp(decision: dict) -> str:
    gate = decision.get("market_gate", {})
    required = gate.get("expected_market_session") or "unverified"
    observed = gate.get("observed_market_session")
    if observed and observed == required:
        return f"Validated source close: {observed} (not live)."
    return f"Latest validated source close: {observed or 'unavailable'}. Required market session: {required} (not live)."
