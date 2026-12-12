#!/usr/bin/env python3
"""Generate one concise current Phase 5R production status artifact."""

from __future__ import annotations

from equity_naming import report_heading

import subprocess
from datetime import datetime
from pathlib import Path
from typing import Any
from work_queue_reporting import read_backlog_summary, work_health
from evidence_scope import current_shared_integrity_passed, ticker_blockers as evidence_ticker_blockers
from research_opportunities import report_proof_scope

from active_config import ACTIVE_CONFIG_PATH, load_active_config
from daily_common import (
    ACCOUNT_STATE_PATH,
    AUTOMATION_ALERT_PATH, automation_incidents,
    DAILY_DECISION_JSON_PATH,
    DAILY_REFRESH_STATE_PATH,
    EVIDENCE_STATUS_PATH,
    MARKET_SNAPSHOT_PATH,
    ROOT,
    atomic_write_json,
    atomic_write_text,
    iso_now,
    latest_published_market_session,
    now_et,
    read_csv,
    read_json,
)


STATUS_JSON_PATH = ROOT / "00_project_control" / "current_production_status.local.json"
STATUS_MD_PATH = ROOT / "00_project_control" / "current_production_status.local.md"
VALUATION_PATH = ROOT / "04_data" / "equity_research" / "valuation_scenarios.local.json"
SNAPSHOT_PATH = (
    ROOT / "04_research" / "company_research"
    / "recommendation_snapshots.local.jsonl"
)
OUTCOME_PATH = (
    ROOT / "04_research" / "company_research"
    / "recommendation_outcomes.local.csv"
)
WORKFLOW_EVALUATION_PATH = ROOT / "08_reviews/current/workflow_evaluation.local.json"
DEPLOYMENT_RECEIPT_PATH = ROOT / "00_project_control/run_logs/verified_deployment.local.json"
RUNTIME_EXECUTION_PATH = ROOT / "00_project_control/run_logs/runtime_execution_log.csv"
SHADOW_EVALUATION_PATH = ROOT / "08_reviews/shadow_llm/reviews.local/evaluation.json"


def shadow_evaluation_health(payload: Any, *, current: datetime) -> dict[str, Any]:
    """Report independent SHADOW health without altering canonical eligibility."""
    result = {"status": "missing_or_invalid", "freshness": "stale_or_unverified",
        "generated_at": "", "archive_integrity_status": "unverified", "invalid_archive_count": None,
        "valid_bundle_count": None, "evaluation_decision_status": "unverified",
        "report_path": "08_reviews/shadow_llm/reviews.local/evaluation.json",
        "scope": "independent_shadow_evaluation_advisory_only",
        "automatic_action_allowed": False, "changes_canonical_eligibility": False,
        "email_eligible": False, "production_authority": False}
    if not isinstance(payload, dict) or payload.get("schema_version") != "phase5r_shadow_incremental_value_evaluation_v3":
        return result
    result["generated_at"] = payload.get("generated_at", "")
    try:
        stamp = datetime.fromisoformat(str(result["generated_at"]).replace("Z", "+00:00"))
        fresh = stamp.tzinfo is not None and stamp <= current and stamp.astimezone(current.tzinfo).date() == current.date()
    except (ValueError, TypeError):
        fresh = False
    result["freshness"] = "current" if fresh else "stale_or_unverified"
    integrity = payload.get("archive_integrity")
    if not isinstance(integrity, dict):
        result["reason"] = "archive_integrity_health_not_reported"
        return result
    invalid, valid = integrity.get("invalid_archives"), integrity.get("valid_bundle_count")
    if (integrity.get("status") not in {"validated", "degraded"}
            or not isinstance(invalid, list) or not all(isinstance(row, dict) for row in invalid)
            or type(valid) is not int or valid < 0
            or (integrity["status"] == "validated" and invalid)):
        result["reason"] = "archive_integrity_health_invalid"
        return result
    result.update(archive_integrity_status=integrity["status"], invalid_archive_count=len(invalid),
                  valid_bundle_count=valid, status=integrity["status"] if fresh else "stale_or_unverified")
    decision = payload.get("decision")
    if isinstance(decision, dict) and isinstance(decision.get("status"), str):
        result["evaluation_decision_status"] = decision["status"]
    return result


def momentum_review_health(payload: Any, refresh: dict, *, current: datetime,
                           expected_session: str) -> dict[str, Any]:
    """Only a current, successful advisory packet can advertise owner readiness."""
    allowed = {"waiting_for_complete_cohort", "ready_for_owner_review", "failed"}
    if (not isinstance(payload, dict) or not isinstance(payload.get("status"), str)
            or payload["status"] not in allowed):
        payload = {"status": "missing_or_invalid"}
    result = work_health(payload, refresh, current=current, step="momentum_experiment_review")
    if result.get("market_session") != expected_session:
        result["freshness"] = "stale_or_unverified"
        if result.get("status") != "failed":
            result["status"] = "stale_or_unverified"
    steps = refresh.get("steps", [])
    experiment_step = next((row for row in reversed(steps)
                            if isinstance(row, dict) and row.get("name") == "momentum_experiment"), {}) if isinstance(steps, list) else {}
    if (refresh.get("cycle_date") == current.date().isoformat()
            and type(experiment_step.get("exit_code")) is int and experiment_step["exit_code"] != 0):
        result.update(status="failed", reason="current_experiment_step_failed")
    result["ready_for_owner_review"] = (result.get("status") == "ready_for_owner_review"
                                        and result["freshness"] == "current"
                                        and result.get("ready_for_owner_review") is True)
    result["historical_ready_for_owner_review"] = (result.get("status") in {
        "waiting_for_complete_cohort", "ready_for_owner_review"} and result["freshness"] == "current"
        and result.get("historical_ready_for_owner_review") is True)
    result["automatic_action_allowed"] = False
    result["incremental_value_established"] = False
    result["changes_canonical_eligibility"] = False
    return result


def momentum_health(payload: Any, refresh: dict, *, current: datetime,
                    expected_session: str) -> dict[str, Any]:
    """An advisory file cannot break status rendering or hide a failed refresh."""
    if (not isinstance(payload, dict) or not isinstance(payload.get("status"), str)
            or payload["status"] not in {"experimental", "failed"}):
        result: dict[str, Any] = {"status": "missing_or_invalid"}
    else:
        result = {key: payload[key] for key in (
            "status", "generated_at", "market_session", "observations", "outcomes", "reason",
            "software_reliability", "incremental_value_established", "automatic_action_allowed") if key in payload}
    fresh = False
    try:
        observed = datetime.fromisoformat(str(result.get("generated_at", "")).replace("Z", "+00:00"))
        fresh = (observed.tzinfo is not None and observed <= current
                 and observed.astimezone(current.tzinfo).date() == current.date()
                 and result.get("market_session") == expected_session)
    except (ValueError, TypeError):
        pass
    result["freshness"] = "current" if fresh else "stale_or_unverified"
    if not fresh and result["status"] == "experimental":
        result["status"] = "stale_or_unverified"
    # A timeout may prevent the child from replacing yesterday's or an earlier
    # same-day success file. The completed parent step remains authoritative.
    steps = refresh.get("steps", [])
    step = next((row for row in reversed(steps) if isinstance(row, dict)
                 and row.get("name") == "momentum_experiment"), {}) if isinstance(steps, list) else {}
    if (refresh.get("cycle_date") == current.date().isoformat()
            and refresh.get("expected_market_session") == expected_session
            and isinstance(step.get("exit_code"), int) and step["exit_code"] != 0):
        result.update(status="failed", reason="current_refresh_momentum_step_failed",
                      refresh_step_exit_code=step["exit_code"])
    result["prior_report_is_historical"] = result["status"] != "experimental" or not fresh
    result["incremental_value_established"] = False
    result["automatic_action_allowed"] = False
    return result


def workflow_health(decision: dict, long_report: dict, incorporation: dict, evaluation: dict,
                    refresh: dict, held_tickers: set[str], held_companies: set[str],
                    *, current: datetime) -> dict[str, Any]:
    """Keep operational completion, maintained views, and price readiness separate."""
    plan = decision.get("plan_continuity", {})
    plan_rows = [row for row in plan.get("plans", []) if isinstance(row, dict)]
    missing_plans = sorted(held_tickers - {row.get("ticker") for row in plan_rows})
    plan_gaps = []
    if not plan:
        plan_gaps.append("plan_continuity_missing")
    if missing_plans:
        plan_gaps.append("held_plan_coverage_incomplete")
    if plan.get("conflicts"):
        plan_gaps.append("active_plan_conflicts")
    if plan.get("unresolved_tickers"):
        plan_gaps.append("maintained_plans_require_review")
    if plan:
        try:
            stamp = datetime.fromisoformat(str(plan.get("as_of", "")).replace("Z", "+00:00"))
            if stamp.tzinfo is None or not 0 <= (current - stamp).total_seconds() <= 30 * 3600:
                plan_gaps.append("plan_continuity_stale_or_future")
        except (ValueError, TypeError):
            plan_gaps.append("plan_continuity_timestamp_missing")
    companies = []
    for ticker in sorted(held_companies):
        row = long_report.get("companies", {}).get(ticker, {})
        view = row.get("maintained_view", {})
        earnings = incorporation.get("companies", {}).get(ticker, {})
        companies.append({"ticker": ticker, "thesis_id": view.get("thesis_id", ""),
            "thesis_version": view.get("thesis_version", view.get("version")),
            "reported_thesis_state": view.get("status", "unresolved"),
            "thesis_state": "reassess" if view.get("status") in {"reviewed", "monitor"} and not earnings.get("positive_decision_eligible") else view.get("status", "unresolved"),
            "business_case_status": view.get("business_case_status", "unresolved"),
            "valuation_readiness": view.get("valuation_readiness", "unresolved"),
            "news_review_status": view.get("news_review", {}).get("status", "unknown"),
            "pending_news_event_count": len(view.get("news_review", {}).get("pending_events", [])),
            "news_review_scope": view.get("news_review", {}).get("review_scope", ""),
            "conclusion": view.get("conclusion", ""), "next_review_at": view.get("next_review_at", ""),
            "review_reasons": view.get("reopen_reasons", []) + (["latest_earnings_pending_incorporation"] if view.get("status") in {"reviewed", "monitor"} and not earnings.get("positive_decision_eligible") else []),
            "earnings_status": earnings.get("status", "unknown"),
            "selected_financial_period": earnings.get("selected_period_end", ""),
            "latest_report_period": earnings.get("latest_report_period_end", ""),
            "earnings_reasons": earnings.get("blocking_reasons", []),
            "positive_decision_eligible": earnings.get("positive_decision_eligible", False)})
    evaluation_fresh = False
    evaluation_reason = "workflow_evaluation_missing"
    if evaluation:
        try:
            generated = datetime.fromisoformat(str(evaluation["generated_at"]).replace("Z", "+00:00"))
            completed = datetime.fromisoformat(str(refresh.get("research_completed_at") or refresh.get("completed_at", "")).replace("Z", "+00:00"))
            evaluation_fresh = (generated.tzinfo is not None and completed.tzinfo is not None
                and completed <= generated <= current and (current - generated).total_seconds() <= 30 * 3600)
            evaluation_reason = "current_refresh_included" if evaluation_fresh else "workflow_evaluation_precedes_refresh_or_is_stale"
        except (KeyError, ValueError, TypeError):
            evaluation_reason = "workflow_evaluation_timestamp_invalid"
    final_evaluation = refresh.get("workflow_evaluation_update", {})
    if final_evaluation and final_evaluation.get("exit_code") != 0:
        evaluation_fresh, evaluation_reason = False, "workflow_evaluation_final_update_failed"
    pending = sorted(row["ticker"] for row in companies if not row["positive_decision_eligible"])
    return {
        "plan_continuity": {"status": plan.get("status", "missing"), "as_of": plan.get("as_of", ""),
            "semantic_fingerprint": plan.get("semantic_fingerprint", ""),
            "block_new_capital": bool(plan.get("block_new_capital", True) or any(gap in plan_gaps for gap in (
                "plan_continuity_stale_or_future", "plan_continuity_timestamp_missing", "plan_continuity_missing"))),
            "global_blockers": plan.get("global_blockers", []),
            "ticker_blockers": plan.get("ticker_blockers", {}),
            "strategy_blockers": plan.get("strategy_blockers", {}),
            "conflicts": plan.get("conflicts", []), "unresolved_tickers": plan.get("unresolved_tickers", []),
            "missing_held_tickers": missing_plans, "gaps": plan_gaps, "plans": plan_rows},
        "earnings_incorporation": {"generated_at": incorporation.get("generated_at", ""),
            "held_incorporated_count": len(companies) - len(pending), "held_pending_tickers": pending,
            "scope": incorporation.get("scope", "financial_selection_not_analyst_thesis_completion")},
        "maintained_research": {"companies": companies,
            "reviewed_business_views": sum(r["thesis_state"] in {"reviewed", "monitor"} and r["business_case_status"] != "unresolved" for r in companies),
            "reviewed_company_valuations": sum(r["thesis_state"] in {"reviewed", "monitor"} and r["valuation_readiness"] == "reviewed_scenarios" for r in companies)},
        "workflow_evaluation": {"status": "current" if evaluation_fresh else "unresolved", "reason": evaluation_reason,
            "generated_at": evaluation.get("generated_at", ""), "current_refresh_included": evaluation_fresh,
            "operations": evaluation.get("operations", {}), "recommendation_outcomes": evaluation.get("recommendation_outcomes", {}),
            "portfolio_performance": evaluation.get("portfolio_performance", {"status": "not_ready", "blockers": ["evaluation_missing"]})},
    }


def deployment_health(receipt: dict, execution_rows: list[dict], *, current: datetime) -> dict:
    latest = next((row for row in reversed(execution_rows)
                   if row.get("event") in {"preflight", "scheduler_exec_authorized", "sync_only"}), {})
    fallback = latest.get("sync_action") == "verified_deployment_network_fallback"
    jobs = {}
    for row in reversed(execution_rows):
        if row.get("job") in {"dailyrefresh", "dailydecision"} and row.get("job") not in jobs and row.get("event") in {"preflight", "scheduler_exec_authorized"}:
            jobs[row["job"]] = {key: row.get(key, "") for key in ("timestamp", "event", "outcome", "sync_action")}
    age = None
    try:
        verified = datetime.fromisoformat(str(receipt.get("verified_at", "")).replace("Z", "+00:00"))
        if verified.tzinfo is not None:
            age = (current - verified).total_seconds()
    except (TypeError, ValueError):
        pass
    return {"status": "collection_on_verified_deployment_network_fallback" if fallback else
            "latest_preflight_blocked" if latest.get("outcome") == "blocked" else "online_sync_observed" if latest else "unknown",
            "latest_event_at": latest.get("timestamp", ""), "latest_job": latest.get("job", ""),
            "latest_sync_action": latest.get("sync_action", ""), "verified_at": receipt.get("verified_at", ""),
            "verified_commit": receipt.get("commit", ""), "receipt_age_seconds": age,
            "receipt_within_fallback_window": age is not None and 0 <= age <= 86400,
            "jobs": jobs,
            "public_collection_fallback_observed": jobs.get("dailyrefresh", {}).get("sync_action") == "verified_deployment_network_fallback",
            "interpretation": "Collection fallback is limited to public refresh; it is not a successful fetch or sender authorization."}
def jsonl_count(path: Path) -> int:
    if not path.exists():
        return 0
    return sum(bool(line.strip()) for line in path.read_text(encoding="utf-8").splitlines())


@report_proof_scope()
def current_research_views(root: Path, *, current: datetime, capital: dict | None):
    from research_opportunities import summary as opportunity_summary
    from earnings_events import summary as earnings_event_summary
    return (opportunity_summary(root, current=current),
            earnings_event_summary(root, current=current, capital=capital))


def main() -> int:
    from short_assessment import slot_coverage
    config = load_active_config()
    refresh = read_json(DAILY_REFRESH_STATE_PATH, {})
    evidence = read_json(EVIDENCE_STATUS_PATH, {})
    decision = read_json(DAILY_DECISION_JSON_PATH, {})
    account = read_json(ACCOUNT_STATE_PATH, {})
    try:
        automation_alert = read_json(AUTOMATION_ALERT_PATH, {})
        open_incidents = [row for row in automation_incidents(automation_alert).values() if row["active"]]
    except (OSError, KeyError, AttributeError, TypeError, ValueError):
        automation_alert = {
            "active": True,
            "component": "status_generator",
            "reason": "automation_alert_state_invalid",
        }
        open_incidents = [automation_alert]
    valuation = read_json(VALUATION_PATH, {"records": []})
    market_rows = read_csv(MARKET_SNAPSHOT_PATH)
    valid_market = [row for row in market_rows if row.get("data_quality_label") in {"ok", "partial"}]
    from production_strategies import readiness
    strategy_readiness = readiness(ROOT)
    blockers: list[str] = [f"production_strategy_unavailable:{name}" for name, row in
                           strategy_readiness["adapters"].items() if row["errors"]]
    if refresh.get("outcome") != "passed":
        blockers.append("deterministic_refresh_not_fully_passed")
    if not valid_market:
        blockers.append("current_market_snapshot_invalid")
    if not current_shared_integrity_passed(evidence, now_et()):
        blockers.append(str(evidence.get("reason") or "official_evidence_refresh_not_ok"))
    blockers.extend(sorted({row["reason"] for row in open_incidents}))
    completed_valuations = sum(
        row.get("status") == "complete" for row in valuation.get("records", [])
        if isinstance(row, dict)
    )
    from delivery_schedule import synthesis_windows
    current = now_et()
    from market_evidence_clock import observed_clock
    market_clock = observed_clock(ROOT, current)
    try:
        shadow_health = shadow_evaluation_health(read_json(SHADOW_EVALUATION_PATH, {}), current=current)
    except (OSError, ValueError, TypeError):
        shadow_health = shadow_evaluation_health({}, current=current)
    expected_session = latest_published_market_session(current).isoformat()
    if any(row.get("market_session_date") != expected_session for row in market_rows) or not market_rows:
        blockers.append("market_snapshot_not_expected_published_session")
    try:
        completed = datetime.fromisoformat(refresh.get("completed_at", ""))
        if completed.tzinfo is None or not 0 <= (current - completed).total_seconds() <= 30 * 3600:
            blockers.append("refresh_completion_stale_or_future")
    except (TypeError, ValueError):
        blockers.append("refresh_completion_missing")
    from official_news import read_official_news_status
    from market_regime import load_regime_controls
    try:
        news = read_official_news_status(now=current)
    except (OSError, ValueError, TypeError, KeyError):
        news = {"status": "degraded", "required_coverage_complete": False,
                "reason": "official_news_receipt_invalid"}
    regime = load_regime_controls(expected_session)
    long_report = read_json(ROOT / "04_research/company_research/long_horizon_research.local.json", {})
    positions = read_csv(ROOT / "05_risk_and_positions/current_positions.local.csv")
    universe = read_csv(ROOT / "03_source_data/equity_research/universe_seed.csv")
    benchmarks = {row.get("ticker") for row in universe if row.get("is_benchmark") == "yes"}
    held_companies = {row.get("ticker") for row in positions if row.get("ticker") not in benchmarks}
    news_covered = {row.get("ticker") for row in news.get("sources", []) if isinstance(row, dict)}
    news["unconfigured_held_tickers"] = sorted(held_companies - news_covered)
    if news["unconfigured_held_tickers"]:
        news.update(status="degraded", required_coverage_complete=False)
    valued = {row.get("ticker") for row in valuation.get("records", []) if row.get("status") == "complete"}
    research_gaps = [f"{ticker}:valuation_incomplete" for ticker in sorted(held_companies - valued)]
    if not long_report:
        research_gaps.append("long_horizon_research_missing")
    elif long_report.get("market_session_date") != expected_session:
        research_gaps.append("long_horizon_research_market_session_stale")
    from earnings_incorporation import read_earnings_incorporation_status
    try:
        incorporation = read_earnings_incorporation_status(root=ROOT, now=current)
    except (OSError, ValueError, TypeError, KeyError):
        incorporation = {"companies": {}, "status": "invalid_evidence"}
    try:
        evaluation = read_json(WORKFLOW_EVALUATION_PATH, {})
    except (OSError, ValueError, TypeError):
        evaluation = {}
    # Advisory research health is visible without changing canonical eligibility.
    try:
        momentum = read_json(ROOT / "08_reviews/momentum_experiment.local/status.json", {})
    except (OSError, ValueError, TypeError):
        momentum = None
    momentum = momentum_health(momentum, refresh, current=current, expected_session=expected_session)
    try:
        experiment_review = read_json(ROOT / "08_reviews/momentum_experiment_review.local/status.json", {})
    except (OSError, ValueError, TypeError):
        experiment_review = None
    experiment_review = momentum_review_health(experiment_review, refresh, current=current,
                                               expected_session=expected_session)
    backlog = read_backlog_summary(ROOT, current=current, refresh=refresh)
    opportunities, earnings_events = current_research_views(
        ROOT, current=current, capital=decision.get("capital_decision"))
    work_queue = work_health(decision.get("capital_work_queue"), refresh,
                             current=current, step="daily_decision")
    health = workflow_health(decision, long_report, incorporation, evaluation, refresh,
        {row.get("ticker") for row in positions if row.get("ticker")}, held_companies, current=current)
    for company in health["maintained_research"]["companies"]:
        if company["thesis_state"] not in {"reviewed", "monitor"}:
            research_gaps.append(f"{company['ticker']}:thesis_{company['thesis_state']}")
        if company["valuation_readiness"] != "reviewed_scenarios":
            research_gaps.append(f"{company['ticker']}:company_specific_valuation_pending")
    blockers.extend(health["plan_continuity"]["gaps"])
    if health["earnings_incorporation"]["held_pending_tickers"]:
        blockers.append("held_earnings_pending_incorporation")
    if not health["workflow_evaluation"]["current_refresh_included"]:
        blockers.append(health["workflow_evaluation"]["reason"])
    try:
        deployment = deployment_health(read_json(DEPLOYMENT_RECEIPT_PATH, {}), read_csv(RUNTIME_EXECUTION_PATH), current=current)
    except (OSError, ValueError, TypeError):
        deployment = {"status": "deployment_evidence_invalid", "latest_sync_action": "", "verified_at": ""}
    scheduler = read_json(ROOT / "00_project_control/run_logs/daily_scheduler_state.local.json", {}).get("dates", {})
    retained = sorted(scheduler)[-60:]
    reliability = {
        "retained_calendar_days": len(retained),
        "fully_refreshed_days": sum(scheduler[day].get("refresh_fully_passed") is True for day in retained),
        "delivery_unknown_days": [day for day in retained if scheduler[day].get("decision_terminal_reason") == "delivery_status_unknown"],
        "interpretation": "daily final states, not per-request uptime; retention does not establish long-term SLA",
    }
    try:
        commit = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=5, check=True,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        commit = "unavailable"
    from delivery_continuity import covered_by_last_delivery
    delivery_path = ROOT / "07_automation/email_delivery/daily_delivery_ledger.csv"
    delivery_covered = covered_by_last_delivery(read_csv(delivery_path), decision,
        current=current, archive_dir=delivery_path.parent / "sent_decisions.local")
    status: dict[str, Any] = {
        "schema_version": "phase5r_current_production_status_v1",
        "generated_at": iso_now(),
        "active_config": str(ACTIVE_CONFIG_PATH.relative_to(ROOT)),
        "git_commit": commit,
        "production_strategies": strategy_readiness,
        "configured_schedule_et": {key: config["notifications"][key] for key in (
            "eod_publication_retry_slots_et", "afternoon_refresh_slots_et", "short_assessment_slots_et",
            "delivery_windows_et", "short_assessment_budget_minutes")},
        "assessment_delivery": decision.get("assessment_delivery_policy", {}),
        "analyst_priority_review": decision.get("analyst_priority_review", {}),
        "deterministic_refresh": {
            "outcome": refresh.get("outcome", "missing"),
            "completed_at": refresh.get("completed_at", ""),
            "hard_failures": refresh.get("hard_failures", []),
            "soft_failures": refresh.get("soft_failures", []),
        },
        "market": {
            "latest_completed_session": market_clock["latest_validated"] or "",
            "required_session": market_clock["required"],
            "session_scope": "latest_validated_published_close_not_exchange_calendar",
            "valid_rows": len(valid_market),
            "total_rows": len(market_rows),
        },
        "official_evidence": {
            "status": evidence.get("scan_status", "missing"),
            "reason": evidence.get("reason", ""),
            "held_coverage_complete": evidence.get("held_coverage_complete", False),
            "last_success_at": evidence.get("last_success_at", ""),
            "failure_scope": evidence.get("failure_scope", "legacy"),
            "ticker_blockers": evidence_ticker_blockers(evidence),
            "admitted_tickers": evidence.get("admitted_tickers", []),
        },
        "decision": {
            "code": decision.get("decision_code", "missing"),
            "headline": decision.get("headline", ""),
            "send_recommended": decision.get("send_recommended", False),
            "send_reason": decision.get("send_reason", ""),
            "last_delivery_covers_content": delivery_covered,
            "next_review": decision.get("next_scheduled_review", ""),
        },
        "account": {
            "cash_available": account.get("cash_available"),
            "cash_reserved": account.get("cash_reserved"),
            "position_truth": "manual local cash and whole shares",
            "last_manual_update": account.get("last_updated", ""),
            "cash_basis": account.get("cash_basis", "unavailable"),
        },
        "valuation": {
            "complete_records": completed_valuations,
            "total_records": len(valuation.get("records", [])),
            "policy": valuation.get("policy", ""),
        },
        "outcomes": {
            "recommendation_snapshots": jsonl_count(SNAPSHOT_PATH),
            "evaluated_horizon_rows": len(read_csv(OUTCOME_PATH)),
        },
        "research_readiness": {
            "held_company_count": len(held_companies),
            "held_complete_valuations": len(held_companies & valued),
            "reviewed_business_views": health["maintained_research"]["reviewed_business_views"],
            "reviewed_company_valuations": health["maintained_research"]["reviewed_company_valuations"],
            "gaps": research_gaps,
            "interpretation": "Operational success is separate from an evidenced long-term investment thesis",
        },
        "official_news": news,
        "market_regime": regime,
        "reliability": reliability,
        **health,
        "deployment": deployment,
        "short_review_coverage": slot_coverage(ROOT),
        "automation_alert": {
            "active": bool(open_incidents),
            "open_incidents": [{k: row.get(k) for k in ("incident_id", "cycle_date", "component", "reason", "scope", "created_at")}
                               for row in open_incidents],
            "component": automation_alert.get("component", ""),
            "reason": automation_alert.get("reason", ""),
            "updated_at": automation_alert.get("updated_at", ""),
        },
        "model": {
            "scope": "retired_production_pilot_only_not_current_shadow_evaluation",
            "status": config["model_policy"]["status"],
            "active": False,
            "calls_allowed": False,
            "metered_cost_usd": "0.000000",
            "monthly_hard_cap_usd": config["model_policy"]["monthly_hard_cap_usd"],
            "historical_archive": config["model_policy"]["historical_archive"],
        },
        "momentum_experiment": momentum,
        "shadow_evaluation": shadow_health,
        "momentum_experiment_review": experiment_review,
        "research_backlog": backlog,
        "research_opportunities": opportunities,
        "earnings_events": earnings_events,
        "capital_work_queue": work_queue,
        "workflow_blocker_scopes": {key: decision.get("workflow_integrity", {}).get(key, {})
            for key in ("global_blockers", "ticker_blockers", "strategy_blockers")},
        "blockers": sorted(set(blockers)),
        "boundaries": config["boundaries"],
    }
    atomic_write_json(STATUS_JSON_PATH, status)
    lines = [
        report_heading("production_status"),
        "",
        f"Generated: `{status['generated_at']}`",
        "",
        "- Production strategy admission: " + ", ".join(
            f"{name} ({', '.join([*row['errors'], *row['changed_policy_paths']]) or 'admitted'})"
            for name, row in strategy_readiness["adapters"].items()) + ".",
        f"- Deterministic refresh: `{status['deterministic_refresh']['outcome']}`.",
        f"- Market: `{status['market']['valid_rows']}/{status['market']['total_rows']}` valid rows; latest validated published close `{status['market']['latest_completed_session'] or 'none'}`; required session `{status['market']['required_session']}`.",
        f"- SEC evidence: `{status['official_evidence']['status']}`; held coverage `{status['official_evidence']['held_coverage_complete']}`.",
        f"- Decision: `{status['decision']['code']}`; research notification signal `{status['decision']['send_reason'] or 'not generated'}`; recommendation comparison: `{'already covered' if status['decision']['last_delivery_covers_content'] else 'not covered'}`. Mandatory brief and intraday alert purposes are checked separately by the scheduled sender.",
        "- Configured full refresh opportunities (ET): " + ", ".join(
            config["notifications"]["eod_publication_retry_slots_et"] + config["notifications"]["afternoon_refresh_slots_et"]) + ".",
        "- Configured short reviews (ET): " + ", ".join(config["notifications"]["short_assessment_slots_et"]) + ".",
        "- Configured brief windows (ET): " + ", ".join(
            f"{w['start']}–{w['end']}" for w in synthesis_windows(config["notifications"], current.date())) + ".",
        f"- Assessment delivery policy: `{status['assessment_delivery']}`. This is configured policy, not proof of a completed assessment or email delivery.",
        f"- Valuation: `{status['valuation']['complete_records']}/{status['valuation']['total_records']}` complete records.",
        f"- Outcome evidence: `{status['outcomes']['recommendation_snapshots']}` snapshots, `{status['outcomes']['evaluated_horizon_rows']}` evaluated horizon rows.",
        f"- Production model: retired; calls allowed `{status['model']['calls_allowed']}`; retired-pilot metered cost `${status['model']['metered_cost_usd']}`. These are not current SHADOW usage or costs; see `08_reviews/shadow_llm/reviews.local/evaluation.md`.",
        f"- Independent SHADOW evaluation: `{shadow_health['status']}`; freshness `{shadow_health['freshness']}`; generated `{shadow_health['generated_at'] or 'unavailable'}`; archive integrity `{shadow_health['archive_integrity_status']}`; valid bundles `{shadow_health['valid_bundle_count']}`, invalid archives `{shadow_health['invalid_archive_count']}`. Advisory evaluation only; it does not block canonical research or grant model, recommendation or email authority. See `{shadow_health['report_path']}`.",
        f"- Current blockers: `{', '.join(status['blockers']) or 'none'}`.",
        f"- Research coverage: `{len(held_companies & valued)}/{len(held_companies)}` held-company valuations complete; gaps `{', '.join(research_gaps) or 'see company thesis review status'}`.",
        f"- Maintained business views: `{health['maintained_research']['reviewed_business_views']}/{len(held_companies)}` reviewed/monitor; reviewed company-specific valuations: `{health['maintained_research']['reviewed_company_valuations']}/{len(held_companies)}`. A business conclusion does not establish an attractive entry price.",
        f"- Latest earnings incorporated: `{health['earnings_incorporation']['held_incorporated_count']}/{len(held_companies)}`; pending `{', '.join(health['earnings_incorporation']['held_pending_tickers']) or 'none'}`.",
        f"- Maintained plans: `{health['plan_continuity']['status']}`; new capital blocked `{health['plan_continuity']['block_new_capital']}`; unresolved `{', '.join(health['plan_continuity']['unresolved_tickers']) or 'none'}`; missing held plans `{', '.join(health['plan_continuity']['missing_held_tickers']) or 'none'}`; conflicts `{len(health['plan_continuity']['conflicts'])}`.",
        f"- Official news: `{news.get('status', 'missing')}`; this is independent of the SEC filing check.",
        f"- Market context: `{regime['regime']}`; new-capital confirmation `{regime['required_distinct_closes']}` distinct closes.",
        f"- Retained daily refresh completions: `{reliability['fully_refreshed_days']}/{len(retained)}` calendar days; delivery-unknown dates `{', '.join(reliability['delivery_unknown_days']) or 'none'}`.",
        f"- Workflow evaluation: `{health['workflow_evaluation']['status']}`; `{health['workflow_evaluation']['reason']}`; on-time `{evaluation.get('operations', {}).get('on_time_cycles', 'unknown')}/{evaluation.get('operations', {}).get('due_calendar_cycles', 'unknown')}` due calendar cycles; late `{evaluation.get('operations', {}).get('late_cycles', 'unknown')}`. A stale report is historical only.",
        f"- Actual portfolio performance readiness: `{health['workflow_evaluation']['portfolio_performance'].get('status', 'unknown')}`; planning cash is excluded.",
        f"- Independent account reconstruction: `{health['workflow_evaluation']['portfolio_performance'].get('reconstructed_accounts', {}).get('status', 'unavailable')}`. "
        f"Flow-accounted intervals: {health['workflow_evaluation']['portfolio_performance'].get('reconstructed_accounts', {}).get('coverage', {}).get('flow_accounted_intervals', 0)}. "
        f"Measured combined intervals: {health['workflow_evaluation']['portfolio_performance'].get('reconstructed_accounts', {}).get('coverage', {}).get('combined_account_measured_intervals', 0)}. See the dated gaps in the workflow evaluation.",
        f"- Momentum experiment: `{momentum.get('status', 'missing')}`; evidence freshness `{momentum['freshness']}`; frozen observations `{momentum.get('observations', 'unknown')}`, forward outcomes `{momentum.get('outcomes', 'unknown')}`. No demonstrated incremental value or actionable quantities; see `08_reviews/momentum_experiment.local/report.md`. Advisory failure does not suppress existing risk reporting.",
        f"- First-cohort manual review: `{experiment_review.get('status', 'missing')}`; evidence freshness `{experiment_review['freshness']}`; active version ready `{experiment_review['ready_for_owner_review']}`; retained earlier-version review ready `{experiment_review['historical_ready_for_owner_review']}`. One complete five-session cohort permits review without an additional sample-count or profitability requirement; earlier versions remain separate and do not validate the active version. No strategy promotion. See `08_reviews/momentum_experiment_review.local/report.md`.",
        f"- Recurring objective research: `{backlog.get('status', 'missing')}`; freshness `{backlog['freshness']}`; see `08_reviews/current/research_backlog.local.md`. Source-derived numerical completion does not approve a thesis or valuation.",
        f"- Early research opportunities: `{opportunities['status']}`; see `08_reviews/current/research_opportunities.local.md`. First-seen evidence, research timing and blockers are separate from capital eligibility.",
        f"- Independent earnings discovery: `{earnings_events['status']}`; verified dates `{earnings_events['coverage'].get('days_verified', 0)}/{earnings_events['coverage'].get('days_requested', 0)}`; retained event leads `{len(earnings_events.get('events', []))}`. Exchange calendar estimates create research attention independently of momentum; no entry permission or full-market coverage claim.",
        f"- Cash and reassessment queue: `{work_queue.get('status', 'missing')}`; freshness `{work_queue['freshness']}`; active items `{work_queue.get('active_item_count', 'unknown')}`; see `08_reviews/capital_work_queue.local/report.md`.",
        f"- Account-wide workflow blockers: `{', '.join(decision.get('workflow_integrity', {}).get('global_blockers', [])) or 'none'}`; ticker-specific issues: `{', '.join(decision.get('workflow_integrity', {}).get('blocked_tickers', [])) or 'none'}`. Local research work is not an account-wide capital freeze.",
        f"- Deployment: `{deployment['status']}`; latest sync action `{deployment.get('latest_sync_action', '')}`; public collection fallback observed `{deployment.get('public_collection_fallback_observed', False)}`; last verified online `{deployment.get('verified_at', '')}`.",
        "- Boundaries: research only; no broker read, automatic order, or trade placement.",
        "",
        "This generated file and `active_production_config.json` are the current authority. Older pilot registries and dated reports are historical evidence only.",
    ]
    lines.extend(["", "| Held company | Maintained view | Business evidence | Company valuation | News assessment | Selected / latest financial period |", "|---|---|---|---|---|---|"])
    for company in health["maintained_research"]["companies"]:
        lines.append(f"| {company['ticker']} | {company['thesis_state']} | {company['business_case_status']} | {company['valuation_readiness']} | {company['news_review_status']}; {company['pending_news_event_count']} pending | {company['selected_financial_period'] or 'unknown'} / {company['latest_report_period'] or 'unknown'} |")
    atomic_write_text(STATUS_MD_PATH, "\n".join(lines) + "\n")
    print(
        f"current_status_written=true refresh={refresh.get('outcome', 'missing')} "
        f"blockers={len(status['blockers'])} broker_connected=false"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
