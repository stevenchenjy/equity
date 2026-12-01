"""Session-bounded share changes for live analytics. Raw observations stay unchanged."""
from __future__ import annotations

from datetime import date, datetime, timedelta
import hashlib
import json
import math
import re
from pathlib import Path

from urllib.request import Request, build_opener

from daily_common import atomic_write_json, canonical_sha256, read_json

BASIS = "split_adjusted_to_observed_session_v1"
RAW_CLOSE_BASIS = "completed_daily_close_as_supplied_by_provider; corporate_actions_require_review"
SOURCE = "https://api.massive.com/stocks/v1/splits"


def _events(payload: dict, start: date, end: date):
    pages = payload.get("pages") if isinstance(payload, dict) else None
    if pages is None:
        pages = [{"start": str(start), "end": str(end), "response": payload}]
    cursor = start
    if not isinstance(pages, list) or not 1 <= len(pages) <= 7:
        raise ValueError("split_pages_invalid")
    for page in pages:
        first, last = date.fromisoformat(page["start"]), date.fromisoformat(page["end"])
        response = page["response"]
        if (first != cursor or not first <= last <= end or not isinstance(response, dict)
                or response.get("status") != "OK" or not isinstance(response.get("results"), list)
                or response.get("next_url")):
            raise ValueError("corporate_action_coverage_unverified")
        for event in response["results"]:
            if (not isinstance(event, dict) or not isinstance(event.get("ticker"), str)
                    or not event["ticker"] or not first <= date.fromisoformat(event["execution_date"]) <= last):
                raise ValueError("split_event_scope_unverified")
            yield event
        cursor = last + timedelta(days=1)
    if cursor != end + timedelta(days=1):
        raise ValueError("corporate_action_coverage_unverified")


def normalize(payload: dict, start: date, end: date, tickers: list[str]) -> dict:
    scope = set(tickers)
    events = {ticker: [] for ticker in sorted(scope)}
    seen = set()
    for event in _events(payload, start, end):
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


def _nasdaq_calendar(start: date) -> dict:
    from market_data_adapter import _NoRedirectHandler
    url = "https://api.nasdaq.com/api/calendar/splits?date=" + str(start)
    request = Request(url, headers={"Accept": "application/json", "User-Agent": "Mozilla/5.0"})
    with build_opener(_NoRedirectHandler()).open(request, timeout=8) as response:
        if response.status != 200:
            raise ValueError("nasdaq_split_http_failed")
        data = response.read(2_000_001)
        if len(data) > 2_000_000:
            raise ValueError("nasdaq_split_response_too_large")
    return json.loads(data)


def _extended_ledger(prior: dict, parent_digest: str, payload: dict, start: date, end: date, tickers: list[str]) -> dict:
    first = date.fromisoformat(prior["coverage_start"])
    last = date.fromisoformat(prior["coverage_end"])
    if (first > start or not 0 < (end - last).days <= 14 or prior.get("analytics_basis") != BASIS
            or not set(tickers) <= set(prior["events"])):
        raise ValueError("prior_split_coverage_unverified")
    overlap = max(first, last - timedelta(days=14))
    if not isinstance(payload, dict) or payload.get("status", {}).get("rCode") != 200:
        raise ValueError("nasdaq_split_calendar_failed")
    table = payload["data"]
    observed = datetime.strptime(table["asOf"], "%a, %b %d, %Y").date()
    if (observed < end or (observed - overlap).days > 60 or not isinstance(table["rows"], list)
            or table["headers"].get("executionDate") != "EFFECTIVE DATE"
            or table["headers"].get("ratio") != "RATIO"):
        raise ValueError("nasdaq_split_calendar_coverage_unverified")
    events = []
    dates = []
    scope = set(tickers)
    for row in table["rows"]:
        day = datetime.strptime(row["executionDate"], "%m/%d/%Y").date()
        dates.append(day)
        ticker = row["symbol"]
        if ticker in scope and overlap <= day <= end:
            ratio = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*:\s*(\d+(?:\.\d+)?)\s*", row["ratio"])
            if not ratio:
                raise ValueError("nasdaq_split_ratio_unverified")
            new, old = map(float, ratio.groups())
            events.append({"ticker": ticker, "execution_date": str(day), "split_from": old, "split_to": new,
                           "adjustment_type": "reverse_split" if new < old else "forward_split"})
    if not dates or min(dates) < overlap or min(dates) > last:
        raise ValueError("nasdaq_split_calendar_overlap_missing")
    added = normalize({"status": "OK", "results": events}, overlap, end, tickers)["events"]
    def ratios(rows):
        return {(r["execution_date"], r["split_to"] / r["split_from"]) for r in rows
                if str(overlap) <= r["execution_date"] <= str(last)}
    merged = {}
    for ticker in tickers:
        old = prior["events"][ticker]
        if ratios(old) != ratios(added[ticker]):
            raise ValueError("nasdaq_split_calendar_overlap_disagreement")
        merged[ticker] = ([e for e in old if str(start) <= e["execution_date"] <= str(last)] +
                          [e for e in added[ticker] if e["execution_date"] > str(last)])
    return {"source": "https://api.nasdaq.com/api/calendar/splits?date=" + str(overlap),
            "coverage_start": str(start), "coverage_end": str(end), "events": merged, "analytics_basis": BASIS,
            "source_response_sha256": canonical_sha256(payload), "parent_history_sha256": parent_digest}


def _retain(directory: Path, payload: dict) -> None:
    digest = canonical_sha256(payload)
    path = directory / (digest + ".json")
    if path.exists():
        if canonical_sha256(read_json(path)) != digest:
            raise ValueError("split_ledger_source_changed")
    else:
        atomic_write_json(path, payload)


def extend(root: Path, start: date, end: date, tickers: list[str]) -> dict:
    """Extend an admitted history only across a bounded, overlapping Nasdaq calendar."""
    import market_backup
    base = market_backup._load_retained_baseline(root)
    prior = base["split_ledger"]
    last = date.fromisoformat(prior["coverage_end"])
    if prior["coverage_end"] != base["market_session"] or not 0 < (end - last).days <= 14:
        raise ValueError("prior_split_coverage_unverified")
    overlap = max(date.fromisoformat(prior["coverage_start"]), last - timedelta(days=14))
    payload = _nasdaq_calendar(overlap)
    ledger = _extended_ledger(prior, read_json(root / market_backup.CURRENT)["history_sha256"],
                              payload, start, end, tickers)
    _retain(root / market_backup.REL / "splits", payload)
    return ledger


def _digest_name(value: object) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value):
        raise ValueError("split_ledger_locator_invalid")
    return value


def verify(root: Path, bundle: dict) -> None:
    """Replay the bound split evidence through each credential-free extension."""
    from market_backup import REL
    for _ in range(512):
        ledger = bundle["split_ledger"]
        end = date.fromisoformat(bundle["market_session"])
        start = end - timedelta(weeks=52)
        tickers = list(bundle["tickers"])
        digest = _digest_name(ledger["source_response_sha256"])
        payload = read_json(root / REL / "splits" / (digest + ".json"))
        if canonical_sha256(payload) != digest:
            raise ValueError("split_ledger_source_changed")
        if ledger.get("source") == SOURCE:
            if normalize(payload, start, end, tickers) != ledger:
                raise ValueError("split_ledger_source_mismatch")
            return
        parent_digest = _digest_name(ledger["parent_history_sha256"])
        raw = (root / REL / "history" / (parent_digest + ".json")).read_bytes()
        if hashlib.sha256(raw).hexdigest() != parent_digest:
            raise ValueError("split_ledger_parent_changed")
        parent = json.loads(raw)
        prior = parent["split_ledger"]
        if (parent["market_session"] != prior["coverage_end"] or
                _extended_ledger(prior, parent_digest, payload, start, end, tickers) != ledger):
            raise ValueError("split_ledger_source_mismatch")
        bundle = parent
    raise ValueError("split_ledger_lineage_invalid")


def load(root: Path, client, start: date, end: date, tickers: list[str]) -> dict:
    """Fetch once per refresh. Same-window responses survive an independent bars outage."""
    from market_data_adapter import MassiveB2Error, AUTH_MISSING_CODE
    check_spinoff_notices(root, start, end, tickers)
    directory = root / "03_source_data/equity_research/market_feed.local/splits"
    receipt = directory / (f"{start}_{end}.json")
    try:
        if client is None:
            raise MassiveB2Error(AUTH_MISSING_CODE)
        payload = client.fetch_split_events(start, end)
    except MassiveB2Error:
        if not receipt.exists():
            return extend(root, start, end, tickers)
        saved = read_json(receipt)
        if saved["coverage_start"] != str(start) or saved["coverage_end"] != str(end):
            raise ValueError("split_ledger_coverage_changed")
        digest = _digest_name(saved["source_response_sha256"])
        payload = read_json(directory / (digest + ".json"))
        if canonical_sha256(payload) != digest:
            raise ValueError("split_ledger_source_changed")
    # Neither provider promises spinoff coverage. Preserve a positive unexpected
    # declaration before attempting to interpret it as a split ratio.
    unsupported = [(event["ticker"], event["execution_date"]) for event in _events(payload, start, end)
                   if event["ticker"] in tickers and _spinoff_type(event.get("adjustment_type"))]
    if unsupported:
        _retain(directory, payload)
        digest = canonical_sha256(payload)
        for ticker, day in unsupported:
            if not re.fullmatch(r"[A-Z][A-Z0-9.-]{0,14}", ticker):
                raise ValueError("split_event_scope_unverified")
            record = {"ticker": ticker, "effective_session": day, "coverage_start": str(start),
                      "coverage_end": str(end), "source": SOURCE, "source_response_sha256": digest}
            _retain(directory / "unsupported_events" / ticker, record)
        raise ValueError("spinoff_price_series_unreconciled")
    ledger = normalize(payload, start, end, tickers)
    digest = ledger["source_response_sha256"]
    _retain(directory, payload)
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


NOTICES = Path("00_project_control/market_action_notices.json")
UNIT_REVIEW = "corporate_action_share_units_require_reconciliation"
POSITIONS = Path("05_risk_and_positions/current_positions.local.csv")


def _spinoff_type(value) -> bool:
    return isinstance(value, str) and re.sub(r"[-_ ]", "", value).lower() == "spinoff"


def _check_provider_spinoffs(root: Path, start: date, end: date, tickers) -> None:
    directory = root / "03_source_data/equity_research/market_feed.local/splits"
    flags = directory / "unsupported_events"
    if not flags.exists():
        return
    for ticker in tickers:
        if not re.fullmatch(r"[A-Z][A-Z0-9.-]{0,14}", ticker):
            raise ValueError("split_event_scope_unverified")
        for path in (flags / ticker).glob("*.json"):
            record = read_json(path)
            if canonical_sha256(record) != path.stem or record["ticker"] != ticker or record["source"] != SOURCE:
                raise ValueError("corporate_action_notice_source_invalid")
            day = date.fromisoformat(record["effective_session"])
            if not start <= day <= end:
                continue
            digest = _digest_name(record["source_response_sha256"])
            payload = read_json(directory / (digest + ".json"))
            if canonical_sha256(payload) != digest or not any(
                    e["ticker"] == ticker and e["execution_date"] == str(day) and _spinoff_type(e.get("adjustment_type"))
                    for e in _events(payload, date.fromisoformat(record["coverage_start"]), date.fromisoformat(record["coverage_end"]))):
                raise ValueError("corporate_action_notice_source_invalid")
            raise ValueError("spinoff_price_series_unreconciled")


def check_spinoff_notices(root: Path, start: date, end: date, tickers) -> None:
    """Positive reviewed issuer notices only. Neither split feed covers spinoffs."""
    _check_provider_spinoffs(root, start, end, tickers)
    path = root / NOTICES
    if not path.exists() and not path.is_symlink():
        return
    payload = read_json(path)
    if (path.resolve() != root.resolve() / NOTICES or not isinstance(payload, dict)
            or payload.get("schema_version") != 1 or not isinstance(payload.get("notices"), list)):
        raise ValueError("corporate_action_notice_register_invalid")
    scope = set(tickers)
    for row in payload["notices"]:
        if (not isinstance(row, dict) or row.get("kind") != "spinoff"
                or not re.fullmatch(r"[A-Z][A-Z0-9.-]{0,14}", str(row.get("ticker", "")))):
            raise ValueError("corporate_action_notice_register_invalid")
        day = date.fromisoformat(row["effective_session"])
        if row["ticker"] not in scope or not start <= day <= end:
            continue
        source = Path(row["source_path"])
        bound = root / source
        if (source.is_absolute() or ".." in source.parts or bound.resolve() != root.resolve() / source
                or not bound.is_file() or not str(row["source_url"]).startswith("https://")
                or hashlib.sha256(bound.read_bytes()).hexdigest() != row["source_sha256"]):
            raise ValueError("corporate_action_notice_source_invalid")
        raise ValueError("spinoff_price_series_unreconciled")


def unit_review_required(root: Path, effective_session: str, plan: dict) -> bool:
    """A price series cannot confirm a private inventory or reprice an authored plan."""
    if not effective_session:
        return False
    from investment_plans import ET, stamp
    from datetime import time
    try:
        opening = datetime.combine(date.fromisoformat(effective_session), time(9, 30), ET)
        if (plan.get("share_units_reviewed_for_action") != effective_session
                or stamp(plan["account_observed_at"]) < opening or stamp(plan["recorded_at"]) < opening):
            return True
        digest = hashlib.sha256((root / POSITIONS).read_bytes()).hexdigest()
        return not any(s.get("path") == str(POSITIONS) and s.get("sha256") == digest
                       for s in plan["sources"])
    except (ValueError, TypeError, KeyError, OSError):
        return True
