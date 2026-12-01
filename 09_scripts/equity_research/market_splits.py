"""Session-bounded share changes for live analytics. Raw observations stay unchanged."""
from __future__ import annotations

from datetime import date
import json
import math
from pathlib import Path

from daily_common import atomic_write_json, canonical_sha256, read_json

BASIS = "split_adjusted_to_observed_session_v1"
SOURCE = "https://api.massive.com/stocks/v1/splits"


def normalize(payload: dict, start: date, end: date, tickers: list[str]) -> dict:
    if (not isinstance(payload, dict) or payload.get("status") != "OK"
            or not isinstance(payload.get("results"), list) or payload.get("next_url")):
        raise ValueError("corporate_action_coverage_unverified")
    scope = set(tickers)
    events = {ticker: [] for ticker in sorted(scope)}
    seen = set()
    for event in payload["results"]:
        if not isinstance(event, dict) or not isinstance(event.get("ticker"), str) or not event["ticker"]:
            raise ValueError("split_ticker_unverified")
        ticker = event["ticker"]
        if ticker not in scope:
            continue
        day = date.fromisoformat(event["execution_date"])
        if not start <= day <= end or (ticker, day) in seen:
            raise ValueError("split_event_date_invalid_or_ambiguous")
        old, new = event.get("split_from"), event.get("split_to")
        if any(type(n) not in {int, float} or not math.isfinite(n) or n <= 0 for n in (old, new)):
            raise ValueError("split_ratio_invalid")
        kind = event.get("adjustment_type")
        if not ((kind in {"forward_split", "stock_dividend"} and new > old)
                or (kind == "reverse_split" and new < old)):
            raise ValueError("split_type_or_direction_unverified")
        seen.add((ticker, day))
        events[ticker].append({key: event[key] for key in
                               ("execution_date", "split_from", "split_to", "adjustment_type")})
    for rows in events.values():
        rows.sort(key=lambda row: row["execution_date"])
    return {"source": SOURCE, "coverage_start": str(start), "coverage_end": str(end), "events": events,
            "analytics_basis": BASIS, "source_response_sha256": canonical_sha256(payload)}


def load(root: Path, client, start: date, end: date, tickers: list[str]) -> dict:
    """Fetch once per refresh. Same-window responses survive an independent bars outage."""
    from market_data_adapter import MassiveB2Error, AUTH_MISSING_CODE
    directory = root / "03_source_data/equity_research/market_feed.local/splits"
    receipt = directory / (f"{start}_{end}.json")
    try:
        if client is None:
            raise MassiveB2Error(AUTH_MISSING_CODE)
        payload = client.fetch_split_events(start, end)
    except MassiveB2Error:
        if not receipt.exists():
            raise ValueError("corporate_action_coverage_unverified") from None
        digest = read_json(receipt)["source_response_sha256"]
        if not isinstance(digest, str) or len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
            raise ValueError("split_ledger_locator_invalid")
        payload = read_json(directory / (digest + ".json"))
        if canonical_sha256(payload) != digest:
            raise ValueError("split_ledger_source_changed")
    ledger = normalize(payload, start, end, tickers)
    digest = ledger["source_response_sha256"]
    path = directory / (digest + ".json")
    if path.exists():
        if canonical_sha256(read_json(path)) != digest:
            raise ValueError("split_ledger_source_changed")
    else:
        atomic_write_json(path, payload)
    atomic_write_json(receipt, {"source_response_sha256": digest, "coverage_start": str(start), "coverage_end": str(end)})
    return ledger


def adjusted_bars(bars: list[dict], events: list[dict]) -> list[dict]:
    """Express each source bar in final-session share units, excluding later splits."""
    if not events:
        return bars
    factors = {}
    for action in events:
        day = date.fromisoformat(action["execution_date"])
        # The window can start on a non-session. A vendor can also date an action
        # on a weekend. Both affect the share basis of the first later bar.
        factor = action["split_to"] / action["split_from"]
        if not math.isfinite(factor) or factor <= 0 or day in factors:
            raise ValueError("split_factor_unverified")
        if bars[0]["session_date"] < day <= bars[-1]["session_date"]:
            factors[day] = factor
    ordered = sorted(factors, reverse=True)
    index = 0
    scale = 1.0
    projected = []
    for raw in reversed(bars):
        while index < len(ordered) and ordered[index] > raw["session_date"]:
            scale *= factors[ordered[index]]
            index += 1
        row = {**raw, **{key: raw[key] / scale for key in ("open", "high", "low", "close")},
               "volume": raw["volume"] * scale}
        if any(not math.isfinite(row[key]) for key in ("open", "high", "low", "close", "volume")):
            raise ValueError("split_adjustment_out_of_range")
        projected.append(row)
    return projected[::-1]
