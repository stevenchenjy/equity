#!/usr/bin/env python3
"""Create one decisive daily research conclusion and its email brief.

The output is research for human review, never a buy/sell command. HOLD and
WATCH do not require manual confirmation. Only portfolio-action transitions,
material evidence ambiguity, or account conflicts are escalated.
"""

from __future__ import annotations

from equity_naming import report_heading

import argparse
import csv
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from daily_common import (
    close_publication_cutoff,
    ACCOUNT_STATE_PATH,
    DAILY_DELIVERY_LEDGER_PATH,
    EVIDENCE_LEDGER_PATH,
    EVIDENCE_STATUS_PATH,
    EXACT_ACTION_PATH,
    FUNDAMENTALS_PATH,
    MARKET_QUALITY_PATH,
    MARKET_SNAPSHOT_PATH,
    NEW_CANDIDATE_PATH,
    POSITION_RECOMMENDATION_PATH,
    PORTFOLIO_SUMMARY_PATH,
    POST_ACTION_PORTFOLIO_PATH,
    RECONCILIATION_PATH,
    ROOT,
    canonical_sha256,
    cycle_date,
    latest_published_market_session,
    iso_now,
    load_active_state,
    load_inhibit,
    notification_delivery_policy,
    notification_change_comparison,
    LEGACY_NOTIFICATION_MODE,
    WATCH_ACTION_NOTIFICATION_MODE,
    now_et,
    read_csv,
    read_json,
    sha256_file,
    log_daily_run,
    weekly_summary_due_for_published_session,
)
from account_common import POSITION_REQUIRED_FIELDS, is_core_allocation_ticker, load_account_state
from instrument_metadata import is_fund
from active_config import load_active_config
from execution_common import applied_reconciliation_matches_current_state
from email_brief import EMAIL_BRIEF_VERSION, build_discovery_view, render_email
from household_planning import ORDER_DISPLAY_POLICY
from effective_policy import allocation, decision_view
from held_position_risk import HOLDINGS_BRIEF_VERSION
from market_discovery import load_discovery
from tactical_review import load_tactical_review
from market_regime import load_regime_controls
from official_news import read_official_news_status
from update_manual_account import current_manual_snapshot_matches
from create_long_horizon_research import SIGNAL_LABELS, missing_label
from workflow_integrity import apply_workflow_integrity, record_decision_history
from investment_plans import render_plan_lines
from capital_work_queue import refresh_capital_work_queue
from research_opportunities import report_proof_scope
from work_queue_reporting import read_backlog_summary, report_section
from delivery_continuity import delivery_notification_comparison
from evidence_scope import current_shared_integrity_passed, ticker_blockers as evidence_ticker_blockers, required_issuer_blockers


CONFIRMED_EXECUTION_PATH = (
    ROOT / "06_execution_records" / "confirmed_execution_report.csv"
)
PENDING_EXECUTION_PATH = (
    ROOT / "06_execution_records" / "pending_execution_report.csv"
)
CANDIDATE_STABILITY_VERSION = "phase5r_candidate_stability_v2"
LONG_HORIZON_PATH = ROOT / "04_research" / "company_research" / "long_horizon_research.local.json"


def is_action_transition(action: str) -> bool:
    normalized = action.strip().lower()
    return any(
        token in normalized
        for token in ("add", "trim", "exit", "reduce", "sell", "buy")
    ) and normalized not in {"watch_only", "hold"}


def latest_applied_execution(
    rows: list[dict[str, str]],
) -> dict[str, str] | None:
    eligible = [
        (index, row)
        for index, row in enumerate(rows)
        if row.get("order_status", "").strip().lower()
        in {"filled", "partial_fill"}
        and row.get("canonical_state_applied", "").strip().lower() == "yes"
    ]
    if not eligible:
        return None
    return max(
        eligible,
        key=lambda item: (item[1].get("fill_date", "").strip(), item[0]),
    )[1]


def recent_applied_execution(current: datetime) -> dict[str, str]:
    """Presentation-only receipt from structured, already reconciled records."""
    row = latest_applied_execution(read_csv(CONFIRMED_EXECUTION_PATH))
    if not row:
        return {}
    try:
        age = (current.date() - date.fromisoformat(row.get("fill_date", ""))).days
    except ValueError:
        return {}
    if not 0 <= age <= 7:
        return {}
    reconciliation = next((item for item in read_csv(RECONCILIATION_PATH)
                           if item.get("execution_id") == row.get("execution_id")), {})
    if (reconciliation.get("reconciliation_status") != "applied"
            or reconciliation.get("canonical_state_applied") != "yes"):
        return {}
    result = {key: row.get(key, "") for key in (
        "execution_id", "ticker", "side", "shares", "fill_date", "fill_price",
    )}
    # Unknown or mismatched cash reconciliation must never imply zero fees.
    try:
        before = Decimal(reconciliation.get("cash_before", ""))
        after = Decimal(reconciliation.get("selected_cash_after", ""))
        difference = Decimal(reconciliation.get("cash_reconciliation_difference", ""))
        if before.is_finite() and after.is_finite() and difference == 0:
            result["net_cash_change"] = str(after - before)
    except InvalidOperation:
        pass
    return result


def load_market_gate(current: datetime, held_tickers: list[str]) -> dict[str, Any]:
    rows = {row.get("ticker", "").upper(): row for row in read_csv(MARKET_SNAPSHOT_PATH)}
    quality = {
        row.get("ticker", "").upper(): row for row in read_csv(MARKET_QUALITY_PATH)
    }
    failures: list[str] = []
    session_dates: dict[str, str] = {}
    expected = latest_published_market_session(current).isoformat()
    for ticker in held_tickers:
        row = rows.get(ticker)
        quality_row = quality.get(ticker)
        if not row:
            failures.append(f"{ticker}:market_row_missing")
            continue
        session_date = row.get("market_session_date", "").strip()
        session_dates[ticker] = session_date
        if not session_date:
            failures.append(f"{ticker}:market_session_date_missing")
        elif session_date != expected:
            failures.append(f"{ticker}:expected_{expected}_got_{session_date}")
        if row.get("data_quality_label", "").lower() != "ok":
            failures.append(f"{ticker}:market_quality_not_ok")
        if not quality_row or quality_row.get("usable_for_scoring", "").lower() != "yes":
            failures.append(f"{ticker}:not_usable_for_scoring")
    expected_date = date.fromisoformat(expected)
    from market_splits import check_spinoff_notices, UNIT_REVIEW
    try:
        check_spinoff_notices(ROOT, expected_date - timedelta(weeks=52), expected_date, rows)
    except (OSError, ValueError, TypeError, KeyError):
        failures.append("corporate_action_notice_requires_reconciliation")
    if any(rows.get(ticker, {}).get("last_share_change_session") for ticker in held_tickers):
        from investment_plans import load_plan_context
        positions = read_csv(ROOT / "05_risk_and_positions/current_positions.local.csv")
        context = load_plan_context(ROOT, positions, current)
        for ticker in held_tickers:
            row = rows.get(ticker, {})
            if row.get("last_share_change_session") and (context.get("status") in {"invalid", "missing_or_invalid"}
                    or (UNIT_REVIEW in context.get("ticker_blockers", {}).get(ticker, [])
                        and ticker not in context.get("post_action_inventory_proofs", {}))):
                failures.append(f"{ticker}:{UNIT_REVIEW}")
    session_closed = current >= close_publication_cutoff(expected_date)
    sources = sorted({r.get("data_source", "") for r in rows.values()})
    from market_backup import SOURCE as BACKUP_SOURCE, verify_binding
    if BACKUP_SOURCE in sources and not verify_binding(ROOT, list(rows), list(rows.values()), sha256_file(MARKET_SNAPSHOT_PATH)):
        failures.append("backup_market_provenance_invalid")
    from market_evidence_clock import observed_clock
    retained = observed_clock(ROOT, current)
    if (ROOT / "01_policies/market_data_feeds.json").exists() and retained["latest_validated"] != expected:
        failures.append("required_market_snapshot_not_source_verified")
    complete_close_verified = not failures and session_closed
    return {
        "passed": not failures,
        "expected_market_session": expected,
        "observed_market_session": retained["latest_validated"],
        "held_session_dates": session_dates,
        "bar_state": (
            "complete_close"
            if complete_close_verified
            else "intraday_or_unverified"
        ),
        "complete_close_verified": complete_close_verified,
        "failures": failures,
        "source": str(MARKET_SNAPSHOT_PATH.relative_to(ROOT)),
        "data_sources": sources,
        "price_basis": "unadjusted; retained historical bars with validated new-session extension" if BACKUP_SOURCE in sources else "unadjusted",
    }


def execution_conflicts() -> list[str]:
    conflicts: list[str] = []
    pending = [
        row.get("execution_id", "").strip()
        for row in read_csv(PENDING_EXECUTION_PATH)
        if row.get("execution_id", "").strip()
    ]
    conflicts.extend(f"pending_execution:{value}" for value in pending)
    reconciliations = {
        row.get("execution_id", "").strip(): row
        for row in read_csv(RECONCILIATION_PATH)
        if row.get("execution_id", "").strip()
    }
    current_positions_hash = sha256_file(
        ROOT / "05_risk_and_positions" / "current_positions.local.csv"
    )
    current_account_hash = sha256_file(ACCOUNT_STATE_PATH)
    current_account = load_account_state()
    confirmed_rows = read_csv(CONFIRMED_EXECUTION_PATH)
    for row in confirmed_rows:
        execution_id = row.get("execution_id", "").strip()
        status = row.get("order_status", "").strip().lower()
        if status not in {"filled", "partial_fill"}:
            continue
        if row.get("canonical_state_applied", "").strip().lower() != "yes":
            conflicts.append(f"confirmed_not_applied:{execution_id}")
            continue
        reconciliation = reconciliations.get(execution_id)
        if not reconciliation:
            continue
        if reconciliation.get("reconciliation_status", "").strip().lower() != "applied":
            conflicts.append(f"reconciliation_not_applied:{execution_id}")
    # Reconciliation hashes are point-in-time evidence.  A later applied fill
    # necessarily changes the whole positions/account files, so only the most
    # recent applied transition can be required to match current canonical
    # state.  Older confirmed rows remain historical evidence and are never
    # rewritten merely because a later fill occurred.
    latest = latest_applied_execution(confirmed_rows)
    if latest and not current_manual_snapshot_matches(current_positions_hash, current_account_hash, root=ROOT):
        latest_id = latest.get("execution_id", "").strip()
        reconciliation = reconciliations.get(latest_id)
        if not reconciliation:
            conflicts.append(f"reconciliation_missing:{latest_id}")
        else:
            if (
                reconciliation.get("positions_sha256_after", "").strip()
                != current_positions_hash
            ):
                conflicts.append(f"positions_hash_mismatch:{latest_id}")
            if not applied_reconciliation_matches_current_state(
                reconciliation,
                current_positions_sha256=current_positions_hash,
                current_account_sha256=current_account_hash,
                current_account_last_updated=current_account["last_updated"],
                root=ROOT,
            ):
                conflicts.append(f"account_hash_mismatch:{latest_id}")
    return sorted(set(conflicts))


def material_events_for_cycle(
    notification_policy: dict[str, Any],
) -> list[dict[str, str]]:
    current_cycle = cycle_date()
    current_day = date.fromisoformat(current_cycle)
    lookback_days = int(notification_policy["new_filing_lookback_calendar_days"])
    earliest_filing_day = current_day - timedelta(days=lookback_days)
    events: list[dict[str, str]] = []
    for row in read_csv(EVIDENCE_LEDGER_PATH):
        if (
            row.get("cycle_date") != current_cycle
            or row.get("is_new") != "yes"
            or row.get("material_event") != "yes"
        ):
            continue
        try:
            filing_day = date.fromisoformat(row.get("filing_date", ""))
        except ValueError:
            continue
        if earliest_filing_day <= filing_day <= current_day:
            events.append(row)
    return events


def portfolio_cash_current() -> bool:
    account = read_json(ACCOUNT_STATE_PATH, {})
    summaries = read_csv(PORTFOLIO_SUMMARY_PATH)
    if len(summaries) != 1:
        return False
    try:
        for key in ("cash_available", "cash_reserved"):
            actual = Decimal(str(account.get(key)))
            calculated = Decimal(str(summaries[0].get(key)))
            if not actual.is_finite() or not calculated.is_finite() or actual < 0 or actual != calculated:
                return False
    except (InvalidOperation, TypeError, ValueError):
        return False
    return True


def normalized_held_rows(*, inventory_only: bool = False) -> list[dict[str, Any]]:
    # Account intake can succeed while a later price/portfolio stage fails.
    # Derived action files must never shrink or change the observed inventory.
    position_path = ROOT / "05_risk_and_positions/current_positions.local.csv"
    if position_path.is_symlink() or not position_path.is_file():
        raise ValueError("current_position_inventory_missing_or_invalid")
    with position_path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        if not POSITION_REQUIRED_FIELDS <= set(reader.fieldnames or []):
            raise ValueError("current_position_inventory_missing_or_invalid")
        positions = list(reader)
    inventory: dict[str, tuple[dict[str, Any], Decimal]] = {}
    for position in positions:
        ticker = position.get("ticker", "").strip().upper()
        try:
            shares = Decimal(str(position.get("shares_optional", "")))
            if not ticker or ticker in inventory or not shares.is_finite() or shares <= 0:
                raise ValueError("current_position_inventory_invalid")
        except (InvalidOperation, TypeError) as exc:
            raise ValueError("current_position_inventory_invalid") from exc
        inventory[ticker] = (position, shares)
    exact = read_csv(EXACT_ACTION_PATH)
    derived: dict[str, Decimal] = {}
    coherent = True
    for row in exact:
        ticker = row.get("ticker", "").strip().upper()
        try:
            shares = Decimal(str(row.get("current_shares", "")))
            if not ticker or ticker in derived or not shares.is_finite() or shares <= 0:
                raise ValueError("derived_position_inventory_invalid")
            derived[ticker] = shares
        except (InvalidOperation, TypeError, ValueError):
            coherent = False
    coherent = coherent and derived == {ticker: shares for ticker, (_, shares) in inventory.items()}
    # A cash-only intake also invalidates old weights and action sizing.
    coherent = coherent and portfolio_cash_current() and not inventory_only
    if not coherent:
        # These are inventory disclosures, not renewed holding instructions.
        # Canonical marks may be shown individually; an incomplete portfolio
        # has no verified NAV, weights or capital draft. Never use UI marks here.
        quotes: dict[str, list[dict[str, str]]] = {}
        for quote in read_csv(MARKET_SNAPSHOT_PATH):
            quotes.setdefault(quote.get("ticker", "").strip().upper(), []).append(quote)
        current = now_et()
        expected = latest_published_market_session(current).isoformat()
        rows = []
        for ticker, (position, shares) in inventory.items():
            matches = quotes.get(ticker, [])
            price = ""
            if len(matches) == 1:
                quote = matches[0]
                try:
                    mark = Decimal(str(quote.get("last_price", "")))
                    observed = datetime.fromisoformat(quote.get("data_timestamp", ""))
                    if (mark.is_finite() and mark > 0 and observed.tzinfo is not None and observed <= current
                            and quote.get("data_quality_label") == "ok"
                            and quote.get("market_session_date") == expected
                            and quote.get("data_source")):
                        price = quote["last_price"]
                except (InvalidOperation, TypeError, ValueError):
                    pass
            rows.append({
                "ticker": ticker,
                "asset_role": "core_allocation" if is_core_allocation_ticker(ticker) else "active_stock",
                "action": "hold_pending_research", "current_shares": str(shares),
                "current_price": price, "current_weight_pct": "", "target_shares": str(shares),
                "whole_shares_to_change": "0", "confidence": "unverified",
                "reason": "Current account inventory is recorded; portfolio outputs do not match it. Complete price coverage and recomposition are required before a current holding instruction or capital draft.",
                "invalidation": "Current source-bound risk and purpose review required; no expired instruction is renewed.",
                "holding_horizon": position.get("horizon_class", ""),
                **{key: "" for key in ("valuation_bear_price", "valuation_base_price", "valuation_bull_price",
                    "expected_upside_pct", "reward_to_risk_estimate", "strongest_positive_evidence",
                    "strongest_negative_evidence", "valuation_source", "valuation_method", "valuation_horizon")},
                "company_valuation_admission": "{}", "human_confirmation_required": "no",
                "automatic_action_allowed": "no", "derived_position_status": "portfolio_outputs_mismatch",
            })
        return rows
    rows: list[dict[str, Any]] = []
    recommendations = {
        row.get("ticker", "").strip().upper(): row
        for row in read_csv(POSITION_RECOMMENDATION_PATH)
    }
    for row in exact:
        action = row.get("recommended_action", "").strip().lower() or "hold"
        recommendation = recommendations.get(row.get("ticker", "").strip().upper(), {})
        rows.append(
            {
                "ticker": row.get("ticker", "").strip().upper(),
                "asset_role": row.get("asset_role", "active_stock"),
                "action": action,
                "current_shares": row.get("current_shares", ""),
                "current_price": row.get("current_price", ""),
                "current_weight_pct": row.get("current_weight_pct", ""),
                "target_shares": row.get("target_shares", ""),
                "whole_shares_to_change": row.get("whole_shares_to_change", ""),
                "confidence": row.get("recommendation_confidence", ""),
                "reason": row.get("reason", ""),
                "invalidation": row.get("invalidation_price_or_condition", ""),
                "holding_horizon": row.get("holding_horizon", ""),
                "valuation_bear_price": recommendation.get("valuation_bear_price", ""),
                "valuation_base_price": recommendation.get("valuation_base_price", ""),
                "valuation_bull_price": recommendation.get("valuation_bull_price", ""),
                "expected_upside_pct": recommendation.get("expected_upside_pct", ""),
                "reward_to_risk_estimate": recommendation.get("reward_to_risk_estimate", ""),
                "strongest_positive_evidence": recommendation.get("strongest_positive_evidence", ""),
                "strongest_negative_evidence": recommendation.get("strongest_negative_evidence", ""),
                "valuation_source": recommendation.get("valuation_source", ""),
                "company_valuation_admission": recommendation.get("company_valuation_admission", "{}"),
                "valuation_method": recommendation.get("valuation_method", ""),
                "valuation_horizon": recommendation.get("valuation_horizon", ""),
                "human_confirmation_required": (
                    "yes" if is_action_transition(action) else "no"
                ),
                "automatic_action_allowed": "no",
                "derived_position_status": "current",
            }
        )
    return rows


def action_stability(
    state: dict[str, Any], held_rows: list[dict[str, Any]], market_session: str
) -> tuple[int, str]:
    proposals = [
        {
            "ticker": row["ticker"],
            "action": row["action"],
            "change": row["whole_shares_to_change"],
        }
        for row in held_rows
        if is_action_transition(row["action"])
    ]
    fingerprint = canonical_sha256(proposals)
    prior_fingerprint = state.get("action_proposal_fingerprint", "")
    prior_session = state.get("action_proposal_session", "")
    prior_count = int(state.get("action_proposal_distinct_closes", 0) or 0)
    if not proposals:
        return 0, fingerprint
    if not market_session:
        return (prior_count if fingerprint == prior_fingerprint else 0), fingerprint
    if fingerprint == prior_fingerprint:
        count = prior_count + (1 if market_session != prior_session else 0)
    else:
        count = 1
    return count, fingerprint


def candidate_proposal_fingerprint(row: dict[str, Any]) -> str:
    """Identify an investment proposal independently of its latest market quote."""
    def number(value: Any) -> str:
        try:
            parsed = Decimal(str(value))
            return format(parsed.normalize(), "f") if parsed.is_finite() else ""
        except InvalidOperation:
            return ""

    meaning = {
        "ticker": str(row.get("ticker", "")).strip().upper(),
        "action": row.get("recommended_action", ""),
        "eligibility": row.get("eligibility_label", ""),
        "shares": number(row.get("suggested_whole_shares", "")),
        "sizing_tier": row.get("sizing_tier", ""),
        "confidence": row.get("recommendation_confidence", ""),
        "valuation_applicability": row.get("valuation_applicability", ""),
        "valuation_prices": [number(row.get(key, "")) for key in (
            "valuation_bear_price", "valuation_base_price", "valuation_bull_price",
        )],
        "valuation_source": row.get("valuation_source", ""),
        "valuation_evidence_id": row.get("valuation_evidence_id", ""),
        "invalidation_condition": row.get("invalidation_condition", ""),
        "holding_horizon": row.get("holding_horizon", ""),
    }
    if row.get("reviewed_allocation_semantic_sha256"):
        meaning["reviewed_allocation_semantic_sha256"] = row["reviewed_allocation_semantic_sha256"]
    return canonical_sha256(meaning)


def candidate_stability(
    state: dict[str, Any], proposals: list[dict[str, Any]], market_session: str,
    *, valid_close: bool, invalid_tickers: set[str] | None = None,
) -> dict[str, Any]:
    """Track each currently eligible proposal on distinct, ordered valid closes.

    Old aggregate state is deliberately discarded. Removing a candidate or
    failing an evidence gate breaks its run; another candidate changing does
    not. Repeated runs or older sessions can never increment the counter.
    """
    prior = state.get("new_candidate_stability", {})
    prior_rows = prior.get("proposals", {}) if (
        isinstance(prior, dict) and prior.get("schema_version") == CANDIDATE_STABILITY_VERSION
    ) else {}
    if not isinstance(prior_rows, dict):
        prior_rows = {}
    current_rows: dict[str, Any] = {}
    for row in proposals:
        ticker = str(row.get("ticker", "")).strip().upper()
        if not ticker or ticker in current_rows:
            raise ValueError("candidate stability requires unique non-empty tickers")
        fingerprint = candidate_proposal_fingerprint(row)
        previous = prior_rows.get(ticker, {})
        if not isinstance(previous, dict):
            previous = {}
        count = 0
        observed_session = ""
        if valid_close and ticker not in (invalid_tickers or set()) and market_session:
            date.fromisoformat(market_session)
            observed_session = market_session
            count = 1
            if fingerprint == previous.get("fingerprint"):
                previous_session = str(previous.get("last_valid_session", ""))
                try:
                    previous_count = max(0, int(previous.get("distinct_closes", 0)))
                except (ValueError, TypeError):
                    previous_count = 0
                if previous_session and market_session >= previous_session:
                    count = previous_count + (market_session > previous_session)
                elif previous_session:
                    # Out-of-order data is not a valid continuation.
                    count = 0
                    observed_session = ""
        current_rows[ticker] = {
            "fingerprint": fingerprint, "last_valid_session": observed_session,
            "distinct_closes": count,
        }
    return {"schema_version": CANDIDATE_STABILITY_VERSION, "proposals": current_rows}


def held_research_context(
    report: dict[str, Any], held_rows: list[dict[str, Any]], expected_session: str,
) -> dict[str, Any]:
    """Expose unresolved investment evidence without turning warnings into exits."""
    current = bool(expected_session) and report.get("market_session_date") == expected_session
    companies = report.get("companies", {}) if current else {}
    if not isinstance(companies, dict):
        companies = {}
    warnings = []
    for row in held_rows:
        if row.get("asset_role") == "core_allocation" or is_fund(row["ticker"], root=ROOT):
            continue
        ticker = row["ticker"]
        company = companies.get(ticker, {})
        readiness = company.get("readiness", "pending_research")
        signals = [
            signal for signal in company.get("review_signals", [])
            if isinstance(signal, dict) and signal.get("status") == "review_required"
        ]
        if readiness not in {"research_complete", "reviewed_research"} or signals:
            warning = {
                "ticker": ticker, "readiness": readiness,
                "missing_evidence": company.get("missing_evidence", []) if current else ["current_long_horizon_report"],
                "review_signals": signals,
                "thesis_break_confirmed": False,
                "maintained_view": company.get("maintained_view", {}),
            }
            warnings.append(warning)
            if row.get("action") in {"hold", "hold_pending_research"}:
                row["action"] = "hold_pending_research"
                row["human_confirmation_required"] = "no"
                row["research_review_required"] = True
                row["research_review_reason"] = (
                    "Long-horizon evidence remains incomplete or requires research review; "
                    "unchanged shares do not confirm the investment thesis."
                )
    return {
        "status": "current" if current else "unavailable_or_stale",
        "market_session_date": report.get("market_session_date", ""),
        "warnings": warnings,
        "views": {row["ticker"]: companies.get(row["ticker"], {}).get("maintained_view", {}) for row in held_rows
                  if row.get("asset_role") != "core_allocation" and not is_fund(row["ticker"], root=ROOT)},
        "action_authority": False,
    }


def official_news_context(current: datetime, held_company_tickers: list[str] | None = None) -> dict[str, Any]:
    try:
        result = read_official_news_status(now=current)
    except (OSError, ValueError) as exc:
        result = {
            "status": "missing", "required_coverage_complete": False,
            "reason": f"official_news_status_unavailable:{type(exc).__name__}",
            "coverage_scope": "configured_official_issuer_sources_only",
            "recent_event_count": 0, "new_event_count": 0, "recent_events": [],
        }
    covered = {
        str(row.get("ticker", "")).upper() for row in result.get("sources", [])
        if isinstance(row, dict)
    }
    unconfigured = sorted(set(held_company_tickers or []) - covered)
    result["unconfigured_held_tickers"] = unconfigured
    if unconfigured:
        result["required_coverage_complete"] = False
        if result.get("status") == "ok":
            result["status"] = "degraded"
    return result


def research_warning_lines(context: dict[str, Any]) -> str:
    lines: list[str] = []
    for row in context.get("warnings", []):
        ticker = row["ticker"]
        missing = [missing_label(str(value)) for value in row.get("missing_evidence", [])]
        if missing:
            details = "；".join(missing[:3])
            remaining = f"；另有 {len(missing) - 3} 项待补证据" if len(missing) > 3 else ""
            lines.append(f"- {ticker} 研究待补：{details}{remaining}。")
        for signal in row.get("review_signals", []):
            observations = signal.get("observations", {})
            if "share_dilution_pct" in observations:
                evidence = f"股数同比增幅 {observations['share_dilution_pct']}%"
            elif "decline_percentage_points" in observations:
                evidence = (
                    f"前季 {observations.get('previous')}% → 本期 {observations.get('current')}%，"
                    f"下降 {observations['decline_percentage_points']} 个百分点；"
                    f"比较期间 {observations.get('previous_period_end', '未知')}"
                )
            elif "latest_growth_pct" in observations:
                evidence = f"本期收入同比 {observations['latest_growth_pct']}%，TTM 同比 {observations.get('ttm_growth_pct')}%"
            elif "revenue_yoy_pct" in observations:
                evidence = f"收入同比 {observations['revenue_yoy_pct']}%"
            elif "ttm_free_cash_flow_margin_pct" in observations:
                evidence = f"TTM 自由现金流率 {observations['ttm_free_cash_flow_margin_pct']}%"
            else:
                evidence = str(signal.get("reason", "需要核对原始披露"))
            label = SIGNAL_LABELS.get(signal.get("code", ""), "基本面变化待复核")
            source = signal.get("source_url", "")
            lines.append(
                f"- {ticker}：{label}；{evidence}；财务期间截至 {signal.get('evidence_date') or '未知'}；"
                f"来源：{source or '待补'}。该信号要求研究复核，尚未确认投资逻辑失效。"
            )
    return "\n".join(lines) or "- 当前未列出新增研究警告；这不代表长期假设已经获证实。"


def plain_action(action: str) -> str:
    normalized = action.lower()
    if normalized == "maintained_plan_review":
        return "以维护中的当前计划状态为准"
    if normalized == "hold":
        return "继续持有"
    if normalized == "hold_pending_research":
        return "继续持有，研究证据待复核"
    if "trim" in normalized or "reduce" in normalized:
        return "减仓方案待人工复核"
    if "exit" in normalized or "sell" in normalized:
        return "退出方案待人工复核"
    if "add" in normalized or "buy" in normalized:
        return "新增方案待稳定性确认"
    return "继续观察"


def valuation_display(row: dict[str, Any]) -> str:
    if row.get("valuation_applicability") == "not_applicable_broad_market_etf":
        return "不适用（获批指数 ETF 使用合并底仓配置口径）"
    if row.get("valuation_applicability") == "not_applicable_etf":
        return "不适用（ETF 待基金与配置策略审阅）"
    values = [
        row.get("valuation_bear_price", ""),
        row.get("valuation_base_price", ""),
        row.get("valuation_bull_price", ""),
    ]
    if all(str(value).strip() for value in values):
        return "$" + "/$".join(str(value) for value in values)
    return "证据不足"


def share_display(value: Any) -> str:
    text = str(value or "").strip()
    if not text:
        return "证据不足"
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def action_review_display(row: dict[str, Any]) -> str:
    action = str(row.get("action", "")).strip().lower()
    if not is_action_transition(action):
        return ""
    if "trim" in action or "reduce" in action:
        change_label = "减少"
    elif "exit" in action or "sell" in action:
        change_label = "退出复核涉及"
    else:
        change_label = "增加"
    return (
        f"人工复核情景：{change_label} {share_display(row.get('whole_shares_to_change'))} 股，"
        f"复核后持有 {share_display(row.get('target_shares'))} 股；"
        f"触发依据：{row.get('reason') or '证据不足'}；该情景不会自动执行。"
    )


def report_number(value: Any, *, prefix: str = "", suffix: str = "") -> str:
    """Unknown valuations remain unknown in the retained Markdown report."""
    try:
        number = Decimal(str(value))
        if number.is_finite():
            return f"{prefix}{number}{suffix}"
    except (InvalidOperation, ValueError, TypeError):
        pass
    return "unavailable"


def current_post_action(rows: list[dict[str, Any]], *, held_outputs_current: bool) -> dict[str, Any]:
    if not held_outputs_current:
        return {"retained_cash_reason": "Prior derived cash scenarios are unavailable because portfolio outputs do not match the current recorded inventory."}
    return next((row for row in rows if row.get("scenario") == "after_position_and_core_reviews"), {})


def held_position_summary(row: dict[str, Any]) -> str:
    review_detail = action_review_display(row)
    return (
        f"{plain_action(row['action'])}; "
        f"现价 {report_number(row['current_price'], prefix='$')}，{row['current_shares']} 股，约占 {report_number(row['current_weight_pct'], suffix='%')}；"
        f"估值区间 ${row['valuation_bear_price'] or 'n/a'}/${row['valuation_base_price'] or 'n/a'}/${row['valuation_bull_price'] or 'n/a'}；"
        f"{review_detail + '；' if review_detail else ''}"
        f"期限 {row['holding_horizon'] or 'n/a'}；反证：{row['invalidation'] or 'n/a'}；"
        f"最强正面：{row['strongest_positive_evidence'] or 'n/a'}；最强负面：{row['strongest_negative_evidence'] or 'n/a'}；"
        f"人工确认={row['human_confirmation_required']}。"
    )


def build_watch_rows(candidate_recommendations: list[dict[str, Any]], *,
                     pending_candidate_tickers: set[str], eligible_candidate_tickers: set[str],
                     candidate_counts: dict[str, int], required_distinct_closes: int) -> list[dict[str, Any]]:
    """Publish every candidate; display shortlist limits cannot remove authority."""
    watch_rows = []
    for row in candidate_recommendations:
        ticker = row.get("ticker", "")
        displayed_action = row.get("recommended_action", "")
        if ticker in pending_candidate_tickers:
            displayed_action = "pending_second_distinct_close"
        watch_rows.append(
            {
                "ticker": ticker,
                "asset_role": row.get("asset_role", ""),
                "label": row.get("eligibility_label", ""),
                "action": displayed_action,
                "score": row.get("account_aware_conviction_score", ""),
                "confidence": row.get("recommendation_confidence", ""),
                "human_confirmation_required": "yes" if ticker in eligible_candidate_tickers else "no",
                "current_price": row.get("current_price", ""),
                "valuation_applicability": row.get("valuation_applicability", ""),
                "valuation_bear_price": row.get("valuation_bear_price", ""),
                "valuation_base_price": row.get("valuation_base_price", ""),
                "valuation_bull_price": row.get("valuation_bull_price", ""),
                "maximum_review_price": row.get("maximum_review_price", ""),
                "expected_upside_pct": row.get("expected_upside_pct", ""),
                "reward_to_risk_estimate": row.get("reward_to_risk_estimate", ""),
                "suggested_whole_shares": row.get("suggested_whole_shares", ""),
                "suggested_position_pct": row.get("suggested_position_pct", ""),
                "sizing_tier": row.get("sizing_tier", ""),
                "reviewed_allocation": row.get("reviewed_allocation", ""),
                "reviewed_allocation_semantic_sha256": row.get("reviewed_allocation_semantic_sha256", ""),
                "capital_budget_basis": row.get("capital_budget_basis", ""),
                "stability_distinct_closes": candidate_counts.get(ticker.upper(), 0),
                "required_distinct_closes": required_distinct_closes,
                "gate_blockers": row.get("gate_blockers", ""),
                "holding_horizon": row.get("holding_horizon", ""),
                "invalidation": row.get("invalidation_condition", ""),
                "strongest_positive_evidence": row.get("strongest_positive_evidence", ""),
                "strongest_negative_evidence": row.get("strongest_negative_evidence", ""),
                "valuation_source": row.get("valuation_source", ""),
                "company_valuation_admission": row.get("company_valuation_admission", "{}"),
                "valuation_method": row.get("valuation_method", ""),
                "valuation_horizon": row.get("valuation_horizon", ""),
            }
        )

    return watch_rows


def compose_capital_contracts(decision: dict[str, Any], *, root: Path) -> None:
    """Bind capital/session checks to the completed decision's truthful clock.

    The analysis-start cutoff can precede generated_at across a second boundary.
    Reusing it made a valid completed-close decision look future-dated. Capture
    one new clock here for both contract passes; genuinely future evidence still
    fails the existing capital/session validators.
    """
    from capital_decision import build as build_capital_decision
    from capital_escalation import refresh as refresh_capital_escalation

    capital_current = now_et()
    decision["capital_decision"] = build_capital_decision(decision, root=root, current=capital_current)
    decision["capital_deployment_escalation"] = refresh_capital_escalation(
        root, decision, decision["capital_decision"], current=capital_current)
    if decision["capital_deployment_escalation"].get("triggered"):
        priority = [row["ticker"] for row in decision["capital_deployment_escalation"]["ranked_capital_uses"]]
        decision["capital_decision"] = build_capital_decision(
            decision, root=root, current=capital_current, priority_tickers=priority)
        decision["capital_deployment_escalation"] = refresh_capital_escalation(
            root, decision, decision["capital_decision"], current=capital_current)


def compose_strategy_research(decision: dict[str, Any], *, root: Path,
                              current: datetime, capture: bool = False,
                              publication_only: bool = False) -> None:
    """Attach optional research without changing capital or notification meaning."""
    from decision_readiness import DEFERRED_STUDY, build as build_decision_readiness
    from swing_coverage import build as build_swing_coverage
    view = build_decision_readiness(root, decision, current=current)
    if publication_only:
        view["swing_coverage"] = build_swing_coverage(root, current=current)
        for study in ("swing_research", "swing_benchmarks", "earnings_survival"):
            view[study] = {"status": DEFERRED_STUDY, "research_only": True,
                "capital_authority": False, "actionable_quantity": 0, "automatic_action_allowed": False}
        decision["strategy_framework"] = view
        return

    from active_swing_research import build as build_swing_research
    from swing_benchmarks_v2 import build as build_swing_benchmarks
    view["swing_research"] = build_swing_research(
        root, current=current, capture=capture, baseline=decision)
    view["swing_coverage"] = build_swing_coverage(root, current=current)
    view["swing_benchmarks"] = build_swing_benchmarks(root, current=current, capture=capture)
    try:
        from earnings_survival import build as build_earnings_survival
        view["earnings_survival"] = build_earnings_survival(
            root, current=current, capture=capture, baseline=decision)
    except (ImportError, OSError, ValueError, TypeError, KeyError, RuntimeError):
        view["earnings_survival"] = {
            "schema_version": "equity_earnings_survival_study_v1", "version": "unverified",
            "generated_at": current.isoformat(), "status": "waiting_on_data", "research_only": True,
            "capital_authority": False, "actionable_quantity": 0, "automatic_action_allowed": False,
            "profitability_established": False, "summary": {}, "candidates": [],
            "dependencies": [{"code": "earnings_survival_source_or_policy_unavailable", "count": 1}]}
    decision["strategy_framework"] = view


def publish_decision_artifacts(root, decision, report, plain, html_body, state):
    from decision_publication import DECISION, REPORT, TEXT, HTML, STATE, CAPITAL, RISK, QUEUE, encode, publish
    from decision_dependencies import publication_queue
    capital = decision.get("capital_decision", {})
    return publish(root, {DECISION: encode(decision), REPORT: report.encode(), TEXT: plain.encode(),
                          HTML: html_body.encode(), STATE: encode(state), CAPITAL: encode(capital),
                          RISK: encode(decision.get("held_position_risk", {})),
                          QUEUE: encode(publication_queue(capital) if capital else {})}, kind="decision")


@report_proof_scope()
def main() -> int:
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--publication-only", action="store_true",
                      help="Rebuild the current decision without running optional studies")
    args = parser.parse_args()
    if not args.check and not args.publication_only:
        from replay_scratch import configure
        configure(ROOT)

    from account_access import expected_version, publication_guard
    account_input_version = expected_version(ROOT) if not args.check else None
    active_state = load_active_state()
    active_config = load_active_config()
    inhibit = load_inhibit()
    held_rows = normalized_held_rows()
    if not held_rows and read_csv(ROOT / "05_risk_and_positions/current_positions.local.csv"):
        raise RuntimeError("C9 exact action plan contains no held positions")
    held_tickers = [row["ticker"] for row in held_rows]
    held_outputs_current = (all(row.get("derived_position_status") == "current" for row in held_rows)
        and (bool(held_rows) or (not read_csv(EXACT_ACTION_PATH) and portfolio_cash_current())))
    held_company_tickers = [
        ticker for ticker in held_tickers
        if not is_fund(ticker, root=ROOT)
    ]
    if args.check:
        print(
            "safe_check_passed=true "
            f"workflow={active_state['current_workflow']} held={','.join(held_tickers)} "
            "email_attempted=no"
        )
        return 0

    current = now_et()
    official_news = official_news_context(current, held_company_tickers)
    account = read_json(ACCOUNT_STATE_PATH)
    market_gate = load_market_gate(current, held_tickers)
    if any("corporate_action_share_units_require_reconciliation" in code for code in market_gate["failures"]):
        held_outputs_current = False
        held_rows = normalized_held_rows(inventory_only=True)
    if not held_outputs_current:
        market_gate["failures"].append("current_holdings_portfolio_outputs_not_recomposed")
        market_gate.update(passed=False, complete_close_verified=False, bar_state="intraday_or_unverified")
    long_horizon_context = held_research_context(
        read_json(LONG_HORIZON_PATH, {}), held_rows, market_gate["expected_market_session"],
    )
    evidence_status = read_json(EVIDENCE_STATUS_PATH, {})
    evidence_gate_passed = current_shared_integrity_passed(evidence_status, current)
    scoped_evidence_blockers = evidence_ticker_blockers(evidence_status)
    fundamental_rows = {
        row.get("ticker", "").upper(): row for row in read_csv(FUNDAMENTALS_PATH)
    }
    held_fundamentals = [
        fundamental_rows.get(
            ticker,
            {
                "ticker": ticker,
                "data_quality": "missing",
                "trend_label": "insufficient_trend",
            },
        )
        for ticker in held_company_tickers
    ]
    fundamental_gate_passed = evidence_gate_passed if "global_integrity_passed" in evidence_status else (
        evidence_status.get("held_fundamental_coverage_complete") is True
        and all(row.get("data_quality") == "ok" for row in held_fundamentals)
    )
    for row in held_fundamentals:
        if row.get("data_quality") != "ok":
            scoped_evidence_blockers.setdefault(row["ticker"], []).append("company_fundamentals_unverified")
    weakening_tickers = [
        row.get("ticker", "")
        for row in held_fundamentals
        if row.get("trend_label") == "contracting"
    ]
    conflicts = execution_conflicts()
    material_events = material_events_for_cycle(active_config["notifications"])
    candidate_recommendations = read_csv(NEW_CANDIDATE_PATH)
    if "global_integrity_passed" in evidence_status:
        required = set(held_company_tickers) | {
            row.get("ticker", "").upper() for row in candidate_recommendations
            if not is_fund(row.get("ticker", ""), root=ROOT)
            and row.get("valuation_applicability") != "not_applicable_broad_market_etf"
        }
        for ticker, codes in required_issuer_blockers(evidence_status, required).items():
            scoped_evidence_blockers[ticker] = sorted(set(scoped_evidence_blockers.get(ticker, []) + codes))
    from decision_publication import DECISION, STATE, snapshot_paths
    prior = snapshot_paths(ROOT, [DECISION, STATE])
    prior_state = read_json(prior[STATE], {})
    prior_decision = read_json(prior[DECISION], {})
    market_session = (
        market_gate["expected_market_session"]
        if market_gate["complete_close_verified"]
        else ""
    )
    market_regime = load_regime_controls(market_gate["expected_market_session"])
    required_distinct_closes = max(2, min(3, int(market_regime["required_distinct_closes"])))
    stability_count, proposal_fingerprint = action_stability(
        prior_state, held_rows, market_session
    )

    raw_transitions = [row for row in held_rows if is_action_transition(row["action"])]
    eligible_transitions: list[dict[str, Any]] = []
    pending_stability: list[dict[str, Any]] = []
    for row in raw_transitions:
        if "add" in row["action"] or "buy" in row["action"]:
            if (
                stability_count >= required_distinct_closes
                and market_gate["passed"]
                and evidence_gate_passed
                and fundamental_gate_passed
                and row["ticker"] not in scoped_evidence_blockers
            ):
                eligible_transitions.append(row)
            else:
                pending_stability.append(row)
                row["human_confirmation_required"] = "no"
        else:
            eligible_transitions.append(row)

    data_gate_passed = (
        market_gate["passed"] and evidence_gate_passed and fundamental_gate_passed
    )
    proposed_new_candidates = [
        row for row in candidate_recommendations
        if row.get("eligibility_label") in {
            "eligible_buy_review",
            "eligible_core_starter_review",
        }
    ]
    new_candidate_state = candidate_stability(
        prior_state, proposed_new_candidates, market_session, valid_close=data_gate_passed,
        invalid_tickers=set(scoped_evidence_blockers),
    )
    candidate_counts = {
        ticker: row["distinct_closes"]
        for ticker, row in new_candidate_state["proposals"].items()
    }
    new_candidate_fingerprint = canonical_sha256({
        ticker: row["fingerprint"]
        for ticker, row in new_candidate_state["proposals"].items()
    })
    # Compatibility summary only; per-ticker counts decide eligibility.
    new_candidate_stability_count = max(candidate_counts.values(), default=0)
    eligible_new_candidates = [
        row for row in proposed_new_candidates
        if data_gate_passed
        and row.get("ticker", "").upper() not in scoped_evidence_blockers
        and candidate_counts.get(row.get("ticker", "").upper(), 0) >= required_distinct_closes
    ]
    pending_new_candidates = [row for row in proposed_new_candidates if row not in eligible_new_candidates]
    if conflicts:
        headline = "暂停新增动作｜先解决账户状态冲突"
        decisive_advice = "不要改变仓位；先校准本地账户和已确认成交状态。"
        decision_code = "account_conflict_hold"
    elif not data_gate_passed:
        headline = "不采取新动作｜数据可靠性门槛未通过"
        decisive_advice = "维持现有仓位，不新增候选；等待市场或官方证据数据恢复完整。"
        decision_code = "data_gate_hold"
    elif weakening_tickers and not eligible_transitions:
        weakening = "、".join(weakening_tickers)
        headline = f"维持现有仓位但暂停新增｜{weakening} 长期收入趋势需复核"
        decisive_advice = "不因单日价格动作；先核对最新官方财务趋势是否削弱长期逻辑。"
        decision_code = "fundamental_weakening_review"
    elif eligible_transitions or eligible_new_candidates:
        transition_text = "；".join(
            f"{row['ticker']}：{plain_action(row['action'])}"
            for row in eligible_transitions
        )
        if eligible_new_candidates:
            candidate_text = "；".join(
                f"{row['ticker']}：最多复核 {row.get('suggested_whole_shares', '0')} 股，最高 ${row.get('maximum_review_price', 'n/a')}"
                for row in eligible_new_candidates
            )
            transition_text = "；".join(filter(None, (transition_text, candidate_text)))
        headline = f"明确行动候选｜{transition_text}"
        decisive_advice = "这是需要人工判断的研究方案；仓位不会自动改变。"
        decision_code = "action_review_candidate"
    elif pending_new_candidates:
        pending_text = "、".join(
            row.get("ticker", "") for row in pending_new_candidates
        )
        headline = f"新增研究方案等待稳定性确认｜{pending_text}"
        decisive_advice = f"方案已通过当前点时门槛，仍需达到 {required_distinct_closes} 个不同有效收盘日确认；不会自动改变仓位。"
        decision_code = "pending_new_position_stability"
    elif any(row.get("action") == "hold_pending_research" for row in held_rows):
        headline = "维持现有股数｜长期持有依据仍需研究复核"
        decisive_advice = "暂不改变持仓不代表长期投资逻辑已获验证；继续补齐增长、现金流与失效条件证据。"
        decision_code = "hold_pending_research"
    else:
        headline = "继续持有现有仓位｜今天不新增仓位"
        decisive_advice = "保持长期视角；今日信息没有达到改变仓位建议的证据阈值。"
        decision_code = "hold_no_new_position"

    action_signature = [
        {
            "ticker": row["ticker"],
            "action": row["action"],
            "eligible": row in eligible_transitions,
        }
        for row in held_rows
    ]
    if conflicts:
        substantive_code = "account_conflict_hold"
    elif not data_gate_passed:
        substantive_code = "data_gate_hold"
    elif eligible_transitions or eligible_new_candidates:
        substantive_code = "action_review_candidate"
    elif pending_new_candidates:
        substantive_code = "pending_new_position_stability"
    elif weakening_tickers:
        substantive_code = "fundamental_weakening_review"
    elif any(row.get("action") == "hold_pending_research" for row in held_rows):
        substantive_code = "hold_pending_research"
    else:
        substantive_code = "hold_no_new_position"
    decision_fingerprint = canonical_sha256(
        {
            "substantive_code": substantive_code,
            "actions": action_signature,
            "material_accessions": sorted(
                row.get("accession_number", "") for row in material_events
            ),
            "account_conflicts": conflicts,
            "fundamental_trends": {
                row.get("ticker", ""): row.get("trend_label", "")
                for row in held_fundamentals
            },
            "held_research_warnings": [
                {
                    "ticker": warning["ticker"], "readiness": warning["readiness"],
                    "missing_evidence": warning["missing_evidence"],
                    "review_signals": [
                        {key: signal.get(key) for key in ("code", "observations", "evidence_date", "source_url")}
                        for signal in warning["review_signals"]
                    ],
                }
                for warning in long_horizon_context["warnings"]
            ],
            "candidate_reviews": [
                {
                    "ticker": row.get("ticker", ""),
                    "eligibility": row.get("eligibility_label", ""),
                    "action": row.get("recommended_action", ""),
                    "maximum_review_price": row.get("maximum_review_price", ""),
                    "suggested_whole_shares": row.get("suggested_whole_shares", ""),
                }
                for row in candidate_recommendations
            ],
        }
    )
    prior_fingerprint = prior_state.get("decision_fingerprint", "")
    decision_changed = bool(prior_fingerprint) and decision_fingerprint != prior_fingerprint
    is_weekend = current.weekday() >= 5
    published_session = date.fromisoformat(
        market_gate["expected_market_session"]
    )
    weekly_summary_due = weekly_summary_due_for_published_session(
        current,
        published_session,
    )
    first_material_baseline = not prior_fingerprint and bool(
        eligible_transitions
        or eligible_new_candidates
        or conflicts
        or material_events
        or weakening_tickers
    )
    if bool(inhibit.get("active")):
        send_recommended = False
        send_reason = "maintenance_inhibit_active"
    elif cycle_date() < str(active_state.get("operational_from", "")):
        send_recommended = False
        send_reason = "before_operational_from"
    else:
        send_recommended, send_reason = notification_delivery_policy(
            is_weekend=is_weekend,
            weekly_summary_due=weekly_summary_due,
            material_event=bool(material_events),
            decision_changed=decision_changed,
            account_conflict=bool(conflicts),
            fundamental_weakening=bool(weakening_tickers),
            first_material_baseline=first_material_baseline,
        )

    review_reasons: list[str] = []
    if eligible_transitions:
        review_reasons.append("portfolio_action_transition")
    if eligible_new_candidates:
        review_reasons.append("new_position_review_candidate")
    if conflicts:
        review_reasons.append("account_state_conflict")
    if material_events:
        review_reasons.append("new_material_official_filing")
    if weakening_tickers:
        review_reasons.append("long_term_fundamental_weakening")
    human_review_required = bool(review_reasons)

    pending_candidate_tickers = {
        row.get("ticker", "") for row in pending_new_candidates
    }
    eligible_candidate_tickers = {
        row.get("ticker", "") for row in eligible_new_candidates
    }
    watch_rows = build_watch_rows(
        candidate_recommendations, pending_candidate_tickers=pending_candidate_tickers,
        eligible_candidate_tickers=eligible_candidate_tickers, candidate_counts=candidate_counts,
        required_distinct_closes=required_distinct_closes,
    )

    days_to_friday = (4 - current.weekday()) % 7
    if days_to_friday == 0:
        days_to_friday = 7
    next_review_date = (current.date() + timedelta(days=days_to_friday)).isoformat()

    portfolio_summaries = read_csv(PORTFOLIO_SUMMARY_PATH)
    if len(portfolio_summaries) != 1 and held_outputs_current:
        raise RuntimeError("dynamic portfolio summary must contain one row")
    portfolio_summary = portfolio_summaries[0] if len(portfolio_summaries) == 1 else {}
    if not held_outputs_current:
        portfolio_summary = {key: None for key in ("account_total_value", "current_holdings_value",
            "current_cash_pct", "current_core_weight_pct")}
        portfolio_summary.update(cash_available=account.get("cash_available"), cash_reserved=account.get("cash_reserved"))
    post_action_rows = read_csv(POST_ACTION_PORTFOLIO_PATH)
    post_action = current_post_action(post_action_rows, held_outputs_current=held_outputs_current)
    proposed_deployment = sum(
        float(row.get("current_price", 0) or 0)
        * float(row.get("suggested_whole_shares", 0) or 0)
        for row in proposed_new_candidates
    )
    decision = {
        "schema_version": "phase5r_daily_decision_v1",
        "account_input_version": account_input_version,
        "generated_at": now_et().isoformat(),
        "cycle_date": cycle_date(),
        "timezone": "America/New_York",
        "headline": headline,
        "decisive_advice": decisive_advice,
        "decision_code": decision_code,
        "decision_fingerprint": decision_fingerprint,
        "decision_changed": decision_changed,
        "held_positions": held_rows,
        "holdings_coverage": {"source": "05_risk_and_positions/current_positions.local.csv",
            "status": "current" if held_outputs_current else "portfolio_recomposition_required",
            "tickers": held_tickers},
        "long_horizon_research": long_horizon_context,
        "held_research_warnings": long_horizon_context["warnings"],
        "research_review_required": bool(long_horizon_context["warnings"]) or any(
            row.get("action") == "hold_pending_research" for row in held_rows
        ),
        "watch_candidates": watch_rows,
        "eligible_action_review_candidates": [
            row["ticker"] for row in eligible_transitions
        ],
        "pending_stability_candidates": [
            row["ticker"] for row in pending_stability
        ] + sorted(pending_candidate_tickers),
        "eligible_new_position_review_candidates": sorted(eligible_candidate_tickers),
        "action_stability_distinct_closes": stability_count,
        "new_candidate_stability_distinct_closes": new_candidate_stability_count,
        "new_candidate_stability_by_ticker": candidate_counts,
        "required_distinct_closes": required_distinct_closes,
        "market_regime": market_regime,
        "evidence_coverage": {
            "official_news": official_news,
            "news_direction_used_for_scoring": False,
        },
        "market_gate": market_gate,
        "evidence_gate": {
            "passed": evidence_gate_passed,
            "status": evidence_status.get("scan_status", "missing"),
            "last_attempt_at": evidence_status.get("last_attempt_at", ""),
            "new_material_event_count": len(material_events),
            "failure_scope": evidence_status.get("failure_scope", "legacy"),
            "ticker_blockers": scoped_evidence_blockers,
            "held_coverage_complete": evidence_status.get("held_coverage_complete", False),
        },
        "fundamental_gate": {
            "passed": fundamental_gate_passed,
            "held_coverage_complete": evidence_status.get(
                "held_fundamental_coverage_complete", False
            ),
            "weakening_tickers": weakening_tickers,
        },
        "held_fundamentals": [
            {
                "ticker": row.get("ticker", ""),
                "period": row.get("latest_frame", ""),
                "revenue_yoy_pct": row.get("revenue_yoy_pct", ""),
                "net_margin_pct": row.get("net_margin_pct", ""),
                "cash_latest": row.get("cash_latest", ""),
                "trend_label": row.get("trend_label", ""),
                "data_quality": row.get("data_quality", ""),
                "source_url": row.get("source_url", ""),
            }
            for row in held_fundamentals
        ],
        "material_events": [
            {
                "ticker": row.get("ticker", ""),
                "form": row.get("form", ""),
                "filing_date": row.get("filing_date", ""),
                "accession_number": row.get("accession_number", ""),
                "source_url": row.get("source_url", ""),
            }
            for row in material_events
        ],
        "account": {
            "account_total_value": portfolio_summary.get("account_total_value"),
            "reported_account_total_reference": account.get("account_total_value"),
            "invested_capital": portfolio_summary.get("current_holdings_value"),
            "invested_pct": (f"{100.0 - float(portfolio_summary['current_cash_pct']):.4f}"
                if portfolio_summary.get("current_cash_pct") not in (None, "") else None),
            "cash_available": account.get("cash_available"),
            "cash_pct": portfolio_summary.get("current_cash_pct"),
            "cash_reserved": account.get("cash_reserved"),
            "investment_horizon_years": account.get("investment_horizon_years"),
            "valuation_basis": ("manual cash plus current shares at canonical public close; reported total is reconciliation reference"
                if held_outputs_current else "Current cash and shares recorded; canonical portfolio valuation and weights unverified pending recomposition. Reported total remains a separate reference."),
            "last_updated": account.get("last_updated"),
            "cash_basis": account.get("cash_basis", "owner_recorded"),
            "planning_capital_min": account.get("planning_capital_min"),
            "planning_capital_max": account.get("planning_capital_max"),
        },
        "allocation_policy": {**allocation(active_config),
                              "core_weight_pct": portfolio_summary.get("current_core_weight_pct")},
        "capital_allocation": {
            "proposed_deployment_value": round(proposed_deployment, 2),
            "post_review_active_value": post_action.get("resulting_active_value", ""),
            "post_review_core_value": post_action.get("resulting_core_value", ""),
            "post_review_cash": post_action.get("resulting_cash", ""),
            "post_review_cash_pct": post_action.get("cash_weight_pct", ""),
            "cash_rationale": post_action.get("retained_cash_reason", ""),
            "automatic_action_allowed": False,
        },
        "account_conflicts": conflicts,
        "email_brief_version": EMAIL_BRIEF_VERSION,
        "email_action_display_policy": ORDER_DISPLAY_POLICY,
        "email_holdings_display": HOLDINGS_BRIEF_VERSION,
        "email_support_surface": "local_report",
        "pending_execution_summaries": [
            {key: row.get(key, "") for key in ("ticker", "execution_id", "order_status")}
            for row in read_csv(PENDING_EXECUTION_PATH)
            if row.get("execution_id", "").strip()
        ],
        "recent_applied_execution": (
            recent_applied_execution(current)
            if not conflicts and not current_manual_snapshot_matches(
                sha256_file(ROOT / "05_risk_and_positions" / "current_positions.local.csv"),
                sha256_file(ACCOUNT_STATE_PATH),
            ) else {}
        ),
        "human_review_required": human_review_required,
        "human_review_reasons": review_reasons,
        "automatic_action_allowed": False,
        "send_recommended": send_recommended,
        "send_reason": send_reason,
        "weekend_policy": "material_change_only",
        "notification_policy": {
            "event_driven": active_config["notifications"]["event_driven"],
            "weekly_summary_weekday": active_config["notifications"]["weekly_summary_weekday"],
            "unchanged_daily_email": active_config["notifications"]["unchanged_daily_email"],
        },
        "notification_policy_evaluation": {
            "is_weekend": is_weekend,
            "weekly_summary_due": weekly_summary_due,
            "prior_decision_present": bool(prior_fingerprint),
            "first_material_baseline": first_material_baseline,
            "long_term_fundamental_weakening": bool(weakening_tickers),
            "scheduler_time_gate_applied": False,
        },
        "next_scheduled_review": next_review_date,
        "model_assistance": {
            "used_for_deterministic_decision": False,
            "route": "no_call",
            "cycle_cost_usd": 0.0,
            "monthly_hard_cap_usd": active_config["model_policy"]["monthly_hard_cap_usd"],
            "status": active_config["model_policy"]["status"],
        },
        "boundaries": {
            "research_only": True,
            "broker_connected": False,
            "broker_account_read": False,
            "order_code_created": False,
            "trade_placed": False,
        },
    }
    from research_opportunities import summary as opportunity_summary
    # Validate the large bound report/journal before workflow binding hashes
    # them. This invocation shares only verified byte proofs; the later queue
    # read still checks its current clock, authority and source identities.
    opportunity_summary(ROOT, current=current)
    apply_workflow_integrity(decision, root=ROOT, current=current)
    from intraday_assessment import publication_context as intraday_context
    intraday_observation = intraday_context(ROOT, current)
    if intraday_observation is not None:
        decision["intraday_portfolio_risk"] = intraday_observation
    official_news = decision["evidence_coverage"]["official_news"]
    long_horizon_context = decision["long_horizon_research"]
    headline, decisive_advice, decision_code = (decision[key] for key in ("headline", "decisive_advice", "decision_code"))
    decision_fingerprint = decision["decision_fingerprint"]
    decision_changed = bool(prior_fingerprint) and decision_fingerprint != prior_fingerprint
    decision["decision_changed"] = decision_changed
    first_material_baseline = bool(not prior_fingerprint and (
        decision["eligible_action_review_candidates"] or decision["eligible_new_position_review_candidates"]
        or conflicts or material_events or weakening_tickers))
    decision["notification_policy_evaluation"]["first_material_baseline"] = first_material_baseline
    proposed_deployment = decision["capital_allocation"]["proposed_deployment_value"]
    human_review_required = decision["human_review_required"]
    decision["tactical_review"] = load_tactical_review(
        decision, current=current, market_rows=read_csv(MARKET_SNAPSHOT_PATH),
        exact_actions=read_csv(EXACT_ACTION_PATH), all_candidates=candidate_recommendations,
    )
    # Discovery supplies a separate research queue, never trade eligibility or
    # positive fundamentals. Missing coverage remains visible instead of falling
    # back to the pre-existing seed list as though it represented the market.
    discovery = load_discovery(root=ROOT, current=current)
    # Full ranked rows remain in the local research cache, not every daily
    # decision/email artifact. The bounded shortlist and coverage are enough.
    decision["independent_market_discovery"] = {
        key: value for key, value in discovery.items() if key not in {"all_stocks", "all_etfs"}
    }
    # Work queues explain and carry forward research. They never admit trades,
    # renew a plan or modify the approved capital/risk policy.
    work_current = now_et()
    decision["research_backlog"] = read_backlog_summary(ROOT, current=work_current)
    decision["research_opportunities"] = opportunity_summary(ROOT, current=work_current)
    decision["capital_work_queue"] = refresh_capital_work_queue(decision, root=ROOT, current=work_current)
    from delivery_followthrough import build_followthrough
    # Observe prior delivered instructions before sizing. Only the need for a
    # real execution reconciliation is a gate; hypothetical shares/cash are not
    # sizing inputs. Rebind the presentation below to the completed contract.
    decision["delivery_followthrough"] = build_followthrough(decision, root=ROOT, current=now_et())
    # The sole final capital contract reuses reviewed policy and existing gates.
    from capital_decision import meaning as capital_meaning
    compose_capital_contracts(decision, root=ROOT)
    # Risk visibility is independent of new-capital eligibility and unfinished
    # company models. Keep exact dated observations and unavailable states even
    # when another holding's price or a research gate fails.
    from held_position_risk import build as build_held_risk, publish as publish_held_risk
    decision["held_position_risk"] = build_held_risk(
        decision, root=ROOT, current=datetime.fromisoformat(decision["generated_at"]))
    from held_research_followthrough import build as build_held_followthrough
    decision["held_research_followthrough"] = build_held_followthrough(
        decision, root=ROOT, current=datetime.fromisoformat(decision["generated_at"]))
    publish_held_risk(ROOT, decision["held_position_risk"], history_only=True)
    # Event discovery remains independent of momentum and cannot admit capital.
    # Only the completed capital contract may supply conditional-plan status.
    from earnings_events import summary as earnings_event_summary
    decision["earnings_events"] = earnings_event_summary(
        ROOT, current=now_et(), capital=decision["capital_decision"])
    # Explain the existing capital contract and independently study short-term
    # setups. This optional research view never enters the capital fingerprint,
    # eligible quantities, strategy adoption or delivery-purpose comparison.
    compose_strategy_research(decision, root=ROOT, current=now_et(), capture=not args.publication_only,
                              publication_only=args.publication_only)
    from delivery_assessments import delivery_policy_context, priority_review_context
    decision["assessment_delivery_policy"] = delivery_policy_context(ROOT)
    decision["analyst_priority_review"] = priority_review_context(ROOT, current=now_et())
    from research_progress import build as research_progress
    decision["research_progress"] = research_progress(
        decision, root=ROOT, current=datetime.fromisoformat(decision["generated_at"]))
    escalation_meaning = {key: decision["capital_deployment_escalation"].get(key) for key in (
        "status", "triggered", "consecutive_no_action_sessions", "cash", "routes",
        "ranked_capital_uses", "closest_candidate", "research_priority_tickers", "account_integrity_blockers")}
    decision["decision_fingerprint"] = canonical_sha256({"workflow": decision["decision_fingerprint"],
        "capital": capital_meaning(decision["capital_decision"]), "deployment_escalation": escalation_meaning})
    decision_fingerprint = decision["decision_fingerprint"]
    decision_changed = bool(prior_fingerprint) and decision_fingerprint != prior_fingerprint
    decision["decision_changed"] = decision_changed
    # Owner-assumed completion is presentation-only, never an account, order,
    # strategy or eligibility input. The receipt/content binding is rechecked
    # before delivery; renderers never read mutable delivery files.
    decision["delivery_followthrough"] = build_followthrough(decision, root=ROOT, current=now_et())
    from decision_summary import build_summary, summary_markdown
    decision["effective_policy"] = decision_view(ROOT, decision)
    notifications = active_config["notifications"]
    if notifications.get("regular_synthesis_from", "9999-12-31") <= decision["cycle_date"]:
        decision["regular_synthesis_window"] = notifications["regular_synthesis_window"]
    decision["decision_summary"] = build_summary(decision, prior_decision, root=ROOT)
    notification_mode = active_config["notifications"].get("regular_delivery_mode", LEGACY_NOTIFICATION_MODE)
    if "regular_delivery_mode" in active_config["notifications"]:
        decision["notification_policy"]["regular_delivery_mode"] = notification_mode
    research_notification_change = notification_change_comparison(decision, prior_state, prior_decision)
    notification_change = research_notification_change
    if notification_mode == WATCH_ACTION_NOTIFICATION_MODE:
        notification_change = delivery_notification_comparison(
            decision, research_notification_change, rows=read_csv(DAILY_DELIVERY_LEDGER_PATH),
            current=now_et(), archive_dir=DAILY_DELIVERY_LEDGER_PATH.parent / "sent_decisions.local",
        )
    decision["notification_change"] = notification_change
    if notification_mode == WATCH_ACTION_NOTIFICATION_MODE:
        if not bool(inhibit.get("active")) and cycle_date() >= str(active_state.get("operational_from", "")):
            send_recommended, send_reason = notification_delivery_policy(
                is_weekend=is_weekend, weekly_summary_due=weekly_summary_due,
                material_event=bool(material_events), decision_changed=decision_changed,
                account_conflict=bool(conflicts), fundamental_weakening=bool(weakening_tickers),
                first_material_baseline=first_material_baseline,
                regular_delivery_mode=notification_mode, notification_changed=notification_change["changed"],
            )
            decision["send_recommended"] = send_recommended
            decision["send_reason"] = send_reason
    held_lines = "\n".join(
        f"- {row['ticker']}: {held_position_summary(row)}" for row in held_rows
    )
    watch_lines = "\n".join(
        f"- {row['ticker']}: {row['action'] or row['label']}，"
        f"现价 ${row['current_price'] or 'n/a'}，估值：{valuation_display(row)}；"
        f"最多复核 {row['suggested_whole_shares'] or '0'} 股（约 {row['suggested_position_pct'] or '0'}%），最高复核价 ${row['maximum_review_price'] or 'n/a'}；"
        f"仓位层级 {row['sizing_tier'] or 'no_allocation'}；分数 {row['score'] or 'n/a'}；期限 {row['holding_horizon'] or 'n/a'}；"
        f"阻断项：{row['gate_blockers'] or '无'}；反证：{row['invalidation'] or 'n/a'}。"
        for row in watch_rows
    ) or "- 当前没有进入展示阈值的新候选。"
    gate_lines = (
        f"- 市场数据：{'通过' if market_gate['passed'] else '未通过'}；"
        f"预期交易日 {market_gate['expected_market_session']}。"
        + (f" Latest validated source close: {market_gate['observed_market_session'] or 'unavailable'}."
           if 'observed_market_session' in market_gate else "") + "\n"
        f"- SEC 官方证据：{'通过' if evidence_gate_passed else '未通过'}；"
        f"今日重大新事件 {len(material_events)} 条。\n"
        f"- 基础财务数据校验：{'通过' if fundamental_gate_passed else '未通过'}；"
        f"收入趋势转弱标的 {len(weakening_tickers)} 个。\n"
        f"- 账户与成交：{'存在冲突' if conflicts else '结构化状态一致'}。"
    )
    fundamental_lines = "\n".join(
        f"- {row.get('ticker', '')}: {row.get('trend_label', 'insufficient_trend')}；"
        f"收入同比 {row.get('revenue_yoy_pct') or 'n/a'}%；"
        f"净利率 {row.get('net_margin_pct') or 'n/a'}%；"
        f"期间 {row.get('latest_frame') or 'n/a'}。"
        for row in held_fundamentals
    )
    discovery_view = build_discovery_view(decision)
    discovery_lines = "\n\n".join(discovery_view["lines"])
    maintained_plan_lines = "\n\n".join(render_plan_lines(decision["plan_continuity"]))
    incorporated_pending = [ticker for ticker, row in decision["earnings_incorporation"].get("companies", {}).items()
                            if ticker in held_company_tickers and row.get("positive_decision_eligible") is not True]
    report = f"""{report_heading("daily_decision")} — {cycle_date()}

## 决定性结论

**{headline}**

{decisive_advice}

这是研究建议，不是买卖指令；不会连接券商或自动下单。

## 账户与新资本

- 动态账户总值：{report_number(portfolio_summary.get('account_total_value'), prefix='$')}。
- 已投资：{report_number(portfolio_summary.get('current_holdings_value'), prefix='$')}（{report_number(decision['account']['invested_pct'], suffix='%')}）。
- 现金：{report_number(portfolio_summary.get('cash_available'), prefix='$')}（{report_number(portfolio_summary.get('current_cash_pct'), suffix='%')}）；其中战略储备 {report_number(portfolio_summary.get('cash_reserved'), prefix='$')}。
- 当前证据支持的新增复核金额：${proposed_deployment:.2f}；任何真实操作仍需人工决定。
- 底层 C9 诊断情景的假设现金（不是当前计划或已成交结果）：{report_number(post_action.get('resulting_cash'), prefix='$')}（{report_number(post_action.get('cash_weight_pct'), suffix='%')}）。
- 底层现金情景说明（不覆盖当前计划）：{post_action.get('retained_cash_reason', 'n/a')}

{report_section(decision)}

## 当前持仓

{held_lines}

## 当前计划与历史方案的边界

{maintained_plan_lines}

本报告的当前计划是指令展示依据；baseline_research 和底层 C9 数量表保留为诊断情景，不覆盖维护中的研究计划。计划到期不证明已成交，也不会自动形成下一交易日委托。

## 新候选

{watch_lines}

## 独立市场初筛

{discovery_lines}

## 可靠性门槛

{gate_lines}

官方新闻补充覆盖：{official_news.get('status', 'missing')}；最近事件 {official_news.get('recent_event_count', 0)} 条。范围限已配置公司官方来源，抓取成功不代表全部新闻覆盖；未评估方向的事件不作正向加分。
未配置官方新闻来源的持仓：{'、'.join(official_news.get('unconfigured_held_tickers', [])) or '无'}。
最新财报尚未纳入数值分析的持仓：{'、'.join(incorporated_pending) or '无'}。抓取成功、最新期间纳入、投资逻辑审阅、估值充分分别判定。

## 长期基本面

{fundamental_lines}

长期研究覆盖：{long_horizon_context['status']}；{len(long_horizon_context['warnings'])} 个持仓存在未完成或待复核证据。维持股数不等于已证实长期投资逻辑，未确认的研究警告不会自行生成退出方案。

{research_warning_lines(long_horizon_context)}

## 深度与长期约束

- 投资期限：{account.get('investment_horizon_years', 'n/a')} 年。
- 每日更新信息不等于每日改变仓位；新增方案需要 {required_distinct_closes} 个不同有效收盘日保持投资判断一致，报价独立刷新。
- HOLD / WATCH / NO NEW POSITION 不要求人工确认。
- 只有增减仓等状态变化、账户冲突或新的重大官方文件才升级复核。
- 发送策略：{'仅在观察名单或操作建议发生实质变化时发送；无变化的周报也不发送。' if notification_mode == WATCH_ACTION_NOTIFICATION_MODE else '只在重大变化时发送，另加周五周报；无变化的普通工作日不发送。'}
- 下次计划复核：{next_review_date}。
- 本次确定性决策模型成本：$0；月度模型硬上限：${active_config['model_policy']['monthly_hard_cap_usd']}。

## 运行边界

- human_review_required={'yes' if human_review_required else 'no'}
- automatic_action_allowed=no
- send_recommended={'yes' if send_recommended else 'no'}
- send_reason={send_reason}
- broker_connected=no
- broker_account_read=no
- order_code_created=no
- trade_placed=no
"""
    from capital_presentation import markdown as capital_markdown
    report = "# Equity Research — capital decision\n\n" + capital_markdown(decision) + "\n\n---\n\n## Full research diagnostics\n\n" + report
    study = decision.get("strategy_framework", {}).get("earnings_survival", {})
    if args.publication_only:
        report += "\n\n## Optional studies\n\nSwing, benchmark and earnings-survival updates are deferred to a full research review.\n"
    elif study:
        report += "\n\n## Earnings-survival paper study\n\n"
        report += f"Status: {study.get('status', 'waiting_on_data')}; version: {study.get('version', 'unverified')}. Research only; zero approved shares.\n\n"
        report += "A base identified before earnings is compared with ordinary breakouts on the same clocks and costs. Five sessions is the primary outcome; a first cohort permits a process review, not a profitability conclusion.\n\n"
        for key, label in (("pre_event_candidates", "Before-earnings observations"),
                           ("ordinary_breakout_signals", "Ordinary breakout signals"),
                           ("survival_breakout_signals", "Earnings-survival signals"),
                           ("failed_support", "Support failures"),
                           ("expired_or_missed", "Expired or missed cases"),
                           ("matured_primary_paths", "Matured five-session paths"),
                           ("matched_primary_paths", "Matched five-session paths")):
            report += f"- {label}: {study.get('summary', {}).get(key, 'unavailable')}.\n"
        if study.get("dependencies"):
            report += "\nMissing evidence: " + "; ".join(str(row.get("code", "unavailable")) for row in study["dependencies"]) + ".\n"

    report += summary_markdown(decision)
    subject, plain, html_body = render_email(decision)

    state = {
        "schema_version": "phase5r_daily_decision_state_v1",
        "updated_at": iso_now(),
        "cycle_date": cycle_date(),
        "decision_fingerprint": decision_fingerprint,
        "notification_change_fingerprint": research_notification_change["fingerprint"],
        "notification_change_anchor": research_notification_change["prior_fingerprint"] or research_notification_change["fingerprint"],
        "decision_code": decision_code,
        "action_proposal_fingerprint": proposal_fingerprint,
        "action_proposal_session": (
            market_session
            or prior_state.get("action_proposal_session", "")
        ),
        "action_proposal_distinct_closes": stability_count,
        "new_candidate_proposal_fingerprint": new_candidate_fingerprint,
        "new_candidate_proposal_session": (
            market_session or prior_state.get("new_candidate_proposal_session", "")
        ),
        "new_candidate_proposal_distinct_closes": new_candidate_stability_count,
        "new_candidate_stability": new_candidate_state,
    }
    # Only this short commit excludes account writers. Collection and analysis
    # never hold their lock. A superseded computation cannot publish new hashes
    # over calculations made from older account facts.
    with publication_guard(ROOT, account_input_version):
        publish_decision_artifacts(ROOT, decision, report, plain, html_body, state)
        record_decision_history(decision, root=ROOT)
    log_daily_run(
        component="daily_decision",
        run_mode="compose_no_send",
        outcome="passed",
        reason=decision_code,
    )
    print(
        f"decision_created=true code={decision_code} "
        f"send_recommended={str(send_recommended).lower()} "
        f"human_review_required={str(human_review_required).lower()} email_attempted=no"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
