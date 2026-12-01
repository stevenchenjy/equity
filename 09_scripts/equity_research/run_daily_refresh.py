#!/usr/bin/env python3
"""Refresh market, official evidence, account-aware research, and daily brief.

This pipeline never imports or invokes an email sender.
"""

from __future__ import annotations

import argparse
import os
from account_access import research_context, publication_guard, capture_version, CHECKPOINT
import subprocess
import sys
import time
from contextlib import nullcontext
from datetime import datetime
from pathlib import Path
from typing import Any
from bounded_refresh_process import run_stage

from portfolio_archive import snapshot_active_portfolio
from workflow_evaluation import aware

from daily_common import (
    DAILY_PIPELINE_LOCK_PATH,
    DAILY_REFRESH_STATE_PATH,
    ROOT,
    ExclusiveFileLock,
    atomic_write_json,
    cycle_date,
    iso_now,
    latest_published_market_session,
    load_active_state,
    load_inhibit,
    log_daily_run,
    now_et,
    read_json,
)


SCRIPT_DIR = ROOT / "09_scripts" / "equity_research"
MARKET_SNAPSHOT_FETCH = "fetch"
MARKET_SNAPSHOT_REUSE = "reuse_validated_snapshot"
MARKET_SNAPSHOT_MODES = (MARKET_SNAPSHOT_FETCH, MARKET_SNAPSHOT_REUSE)
# The isolated EOD-publication market importer has a bounded 33-request plan paced
# at least 13 seconds between request starts. Keep a fixed allowance for HTTP
# time, process startup, local validation, and commit.
DEFAULT_CHILD_TIMEOUT_SECONDS = 240
# The measured 8-GiB backup host has a 1,260-second aggregate allowance,
# inside the scheduler's 1,320-second bound. Individual child limits, required
# work, short-window admission, and dated publication/delivery gates remain.
# A stage that exhausts this allowance remains failed; no required stage can
# disappear from the completion contract or inherit an older passing result.
FULL_REFRESH_MAX_SECONDS = 1260
FINAL_REPORT_RESERVE_SECONDS = 30
EOD_MARKET_REFRESH_TIMEOUT_SECONDS = 600
# Daily reference pagination plus one new grouped day is paced at 13 seconds.
# Cold 21-session bootstrap uses the separate no-send 900-second entrypoint.
MARKET_DISCOVERY_TIMEOUT_SECONDS = 360
SWING_CANDIDATE_HISTORY_TIMEOUT_SECONDS = 210
CAPITAL_ESCALATION_TIMEOUT_SECONDS = 900
# The optional post-decision batch must fit in full before it can mutate inputs.
# Reserve capacity for the four required tail stages; the separate final
# reporting reserve remains outside this working-stage deadline.
CAPITAL_REQUIRED_TAIL_RESERVE_SECONDS = 120
# The canonical publication revalidates the retained research and both account views.
# The existing full-refresh or short-claim deadline can further reduce this allowance.
DAILY_DECISION_TIMEOUT_SECONDS = 360
STEP_SPECS = [
    ("market_refresh", "run_full_universe_market_data.py", False),
    ("market_discovery", "market_discovery.py", True),
    ("market_scoring", "score_candidates.py", False),
    ("official_evidence", "refresh_daily_evidence.py", True),
    (
        "sec_filing_artifacts",
        "refresh_sec_filing_artifacts.py",
        True,
    ),
    # Public earnings-calendar leads have their own research intake. They do
    # not depend on the momentum shortlist or admit capital/market prices.
    ("earnings_event_discovery", "refresh_earnings_events.py", True),
    ("research_opportunity_intake", "create_research_opportunities.py", True),
    # Bounded objective work uses retained official receipts before the normal
    # incorporation and valuation gates. It cannot author an investment thesis.
    ("research_backlog", "create_research_backlog.py", True),
    ("research_opportunity_objective", "create_research_opportunities.py", True),
    ("earnings_incorporation", "create_earnings_incorporation.py", False),
    (
        "current_research_baseline",
        "build_current_research_baseline.py",
        False,
    ),
    (
        "valuation_scenarios",
        "refresh_valuation_scenarios.py",
        False,
    ),
    ("long_horizon_research", "create_long_horizon_research.py", False),
    # Earnings incorporation can replace financial selections after objective
    # work. Bind the final attention view without consuming its budget twice.
    ("research_backlog_view", "create_research_backlog.py", True),
    # Isolated outside-universe research history, at most two retained leads.
    # Public scheduled runs may collect once per date/source; operator reuse
    # and publication-only closure remain offline. No canonical universe grows.
    ("swing_candidate_history", "run_swing_candidate_history.py", True),
    ("market_regime", "create_market_regime.py", False),
    # portfolio_outputs owns the account/weight/action/cash child sequence.
    # Running those children here as well duplicated C9 work and widened the
    # refresh race window without changing the result.
    ("portfolio_outputs", "regenerate_portfolio_outputs.py", False),
    ("price_aware_review", "create_price_aware_action_plan.py", True),
    ("intraday_risk_projection", "run_intraday_assessment.py", False),
    (
        "daily_decision",
        "create_daily_decision_and_brief.py",
        False,
    ),
    ("capital_deployment_escalation", "run_capital_escalation.py", True),
    (
        "outcome_tracking",
        "track_recommendation_outcomes.py",
        False,
    ),
    ("workflow_evaluation", "create_workflow_evaluation.py", False),
    (
        "capital_allocation_validation",
        "create_capital_allocation_validation.py",
        False,
    ),
    # Persist the sanitized deterministic packet as an auditable research
    # artifact. No model or external inference path consumes it in production.
    ("evidence_packet", "build_decision_evidence_packet.py", False),
    ("momentum_experiment", "create_momentum_experiment.py", True),
    ("momentum_experiment_review", "create_momentum_experiment_review.py", True),
]
ADVISORY_STEPS = {"market_discovery", "momentum_experiment", "momentum_experiment_review",
    "earnings_event_discovery", "research_opportunity_intake", "research_opportunity_objective", "capital_deployment_escalation",
    "swing_candidate_history"}
CURRENT_STATUS_SPEC = (
    "current_status",
    "generate_current_status.py",
    True,
)
PROGRESS_REL = "00_project_control/run_logs/daily_refresh_progress.local.json"


def _attention_deferral(progress: dict | None) -> dict | None:
    """Bind an explicit deferral to this run's actual objective marker."""
    if progress is None:
        return None
    step = next((row for row in reversed(progress.get("steps", []))
                 if row.get("name") == "research_opportunity_objective"
                 and row.get("attention_view_deferral_requested")), None)
    if step is None or step.get("exit_code") != 0:
        # An advisory failure did not commit a deferred attention view. Do
        # not borrow its partial output or a historical success marker: the
        # normal final-view path must validate current retained sources.
        # A claimed successful deferral still requires every proof below.
        return None
    from opportunity_contract import BASE_REL
    marker = read_json(ROOT / BASE_REL / "last_objective_run.json", {})
    if (not isinstance(marker, dict) or step.get("exit_code") != 0 or step.get("attention_view_deferred") is not True
            or marker.get("exit_code") != 0 or marker.get("stage") != "objective"
            or marker.get("attention_view_deferred") is not True
            or any(marker.get(key) != step.get(key) for key in
                   ("started_at", "completed_at", "attention_report_hash", "attention_deferral_completed_at"))
            or not isinstance(step.get("attention_report_hash"), str)
            or len(step["attention_report_hash"]) != 64
            or not aware(progress["started_at"]) <= aware(step["started_at"])
                <= aware(step["attention_deferral_completed_at"]) <= aware(step["completed_at"])):
        raise ValueError("coordinated_attention_deferral_unverified")
    return step


def _require_final_attention_view(progress: dict | None, current: datetime) -> None:
    deferred = _attention_deferral(progress)
    if deferred is None:
        return
    from research_backlog import REPORT_REL, validate_report
    step = next((row for row in reversed(progress["steps"])
                 if row.get("name") == "research_backlog_view"), {})
    marker = read_json(ROOT / "08_reviews/research_backlog.local/last_view_run.json", {})
    report = read_json(ROOT / REPORT_REL, {})
    validate_report(report, root=ROOT, current=current)
    if (not isinstance(marker, dict) or step.get("exit_code") != 0 or marker.get("exit_code") != 0
            or marker.get("schema_version") != "equity_research_backlog_run_v1"
            or any(marker.get(key) != step.get(key) for key in ("started_at", "completed_at"))
            or not step.get("backlog_view_report_hash")
            or report.get("report_hash") != step["backlog_view_report_hash"]
            or marker.get("report_hash") != report["report_hash"]
            or report.get("attention_report_hash") != deferred["attention_report_hash"]
            or not aware(deferred["completed_at"]) <= aware(step["started_at"])
                <= aware(report["view_recomposed_at"]) <= aware(step["completed_at"]) <= current):
        raise ValueError("coordinated_attention_final_view_unfulfilled")


def _child_timeout_seconds(name: str, market_snapshot_mode: str) -> int:
    if name == "market_refresh" and market_snapshot_mode == MARKET_SNAPSHOT_FETCH:
        return EOD_MARKET_REFRESH_TIMEOUT_SECONDS
    return {
        "market_discovery": MARKET_DISCOVERY_TIMEOUT_SECONDS,
        "swing_candidate_history": SWING_CANDIDATE_HISTORY_TIMEOUT_SECONDS,
        "capital_deployment_escalation": CAPITAL_ESCALATION_TIMEOUT_SECONDS,
        "daily_decision": DAILY_DECISION_TIMEOUT_SECONDS,
    }.get(name, DEFAULT_CHILD_TIMEOUT_SECONDS)


def _advisory_completion_reserve(spec: tuple) -> int | None:
    """Protect required publication without changing any child's allowance."""
    name, _, allowed_to_fail = spec
    if not allowed_to_fail or name not in ADVISORY_STEPS:
        return None
    if name == "capital_deployment_escalation":
        return CAPITAL_REQUIRED_TAIL_RESERVE_SECONDS
    names = [row[0] for row in STEP_SPECS]
    if name in names and "daily_decision" in names and names.index(name) < names.index("daily_decision"):
        return DAILY_DECISION_TIMEOUT_SECONDS + CAPITAL_REQUIRED_TAIL_RESERVE_SECONDS
    return None


def _progress_step(progress: dict[str, Any] | None, spec: tuple, market_snapshot_mode: str,
                   *, deadline: float | None = None, refresh_public: bool | None = None,
                   defer_attention_view: bool = False) -> dict:
    """Persist the active child and completed stages before another can be killed.

    This separate diagnostic can never satisfy daily-refresh readiness. The
    authoritative full state is still published only after all required stages.
    """
    if progress is not None:
        progress["running_stage"] = spec[0]
        progress["running_stage_pid"] = None
        progress["outcome"] = "in_progress"
        atomic_write_json(ROOT / PROGRESS_REL, progress)
    remaining = None if deadline is None else deadline - time.monotonic()
    reserve = _advisory_completion_reserve(spec)
    child_budget = _child_timeout_seconds(spec[0], market_snapshot_mode)
    if remaining is not None and remaining <= 0:
        stamp = iso_now()
        result = {"name": spec[0], "script": spec[1], "allowed_to_fail": spec[2],
                  "started_at": stamp, "completed_at": stamp, "duration_seconds": 0,
                  "exit_code": 124, "outcome": "not_run_budget_exhausted",
                  "result_code": "full_refresh_total_budget_exhausted"}
    elif (remaining is not None and reserve is not None
            and remaining < child_budget + reserve):
        # Do not start a mutable advisory batch with a reduced child timeout:
        # it can replace evidence before timing out and starve required work.
        # This is an honest unperformed advisory result, never stage success.
        stamp = iso_now()
        result = {"name": spec[0], "script": spec[1], "allowed_to_fail": spec[2],
                  "started_at": stamp, "completed_at": stamp, "duration_seconds": 0,
                  "exit_code": 124, "outcome": "not_run_insufficient_complete_stage_budget",
                  "result_code": "advisory_complete_stage_budget_unavailable",
                  "remaining_budget_seconds": round(remaining, 3),
                  "stage_budget_seconds": child_budget,
                  "required_tail_reserve_seconds": reserve}
    else:
        def started(pid):
            if progress is not None:
                progress["running_stage_pid"] = pid
                atomic_write_json(ROOT / PROGRESS_REL, progress)
        try:
            deferred = _attention_deferral(progress) if spec[0] in {"research_backlog_view", "daily_decision"} else None
            if spec[0] == "daily_decision":
                _require_final_attention_view(progress, now_et())
        except (OSError, ValueError, KeyError, TypeError):
            stamp = iso_now()
            result = _record_work_step({"name": spec[0], "script": spec[1], "allowed_to_fail": spec[2],
                "started_at": stamp, "completed_at": stamp, "duration_seconds": 0, "exit_code": 1,
                "outcome": "failed", "result_code": "coordinated_attention_view_unfulfilled"})
        else:
            result = run_step(*spec, market_snapshot_mode=market_snapshot_mode,
                              maximum_child_seconds=remaining, refresh_public=refresh_public,
                              on_child_started=started, defer_attention_view=defer_attention_view,
                              attention_report_hash=deferred["attention_report_hash"]
                                  if deferred is not None and spec[0] == "research_backlog_view" else None)
    if result["name"] == "market_refresh" and result["exit_code"] == 0:
        from market_admission import capture
        try:
            result["market_admission"] = capture(ROOT,
                current=datetime.fromisoformat(result["completed_at"]), stage=result)
        except (OSError, ValueError, KeyError, TypeError):
            # The downstream market gates still govern research. Failure to
            # retain this additional receipt cannot manufacture reusable data.
            result["market_admission_unavailable"] = True
    if progress is not None:
        progress["steps"].append(result)
        progress["running_stage"] = None
        progress["running_stage_pid"] = None
        progress["last_completed_stage_at"] = result.get("completed_at")
        atomic_write_json(ROOT / PROGRESS_REL, progress)
    return result


def _record_work_step(result: dict[str, Any]) -> dict[str, Any]:
    if "dependency_before" in result:
        from decision_dependencies import record_attempt
        record_attempt(ROOT, result, result.pop("dependency_before"))
    if result["name"] == "earnings_event_discovery":
        marker = {
            "stage": result["name"],
            **{key: result[key] for key in ("started_at", "completed_at", "exit_code")}}
        base = ROOT / "03_source_data/equity_research/earnings_events.local"
        atomic_write_json(base / "last_stage_run.json", marker)
        # Offline reuse success cannot erase an interrupted public fetch.
        # The fetch CLI owns its successful network-completion marker.
        if result["exit_code"] != 0:
            atomic_write_json(base / "last_run.json", marker)
    if result["name"] in {"research_opportunity_intake", "research_opportunity_objective"}:
        stage = "intake" if result["name"].endswith("intake") else "objective"
        marker_path = ROOT / ("04_research/company_research/opportunities.local/last_"+stage+"_run.json")
        if result.get("attention_view_deferral_requested") and result["exit_code"] == 0:
            try:
                child = read_json(marker_path, {})
                valid = (isinstance(child, dict) and child.get("exit_code") == 0 and child.get("stage") == "objective"
                    and child.get("attention_view_deferred") is True
                    and isinstance(child.get("report_hash"), str) and len(child["report_hash"]) == 64
                    and child.get("attention_report_hash") == child["report_hash"]
                    and aware(result["started_at"]) <= aware(child["started_at"])
                        <= aware(child["completed_at"]) <= aware(result["completed_at"]))
            except (OSError, KeyError, TypeError, ValueError):
                valid = False
            if valid:
                result.update(attention_view_deferred=True, attention_report_hash=child["report_hash"],
                              attention_deferral_completed_at=child["completed_at"])
            else:
                result.update(exit_code=1, outcome="failed", result_code="coordinated_attention_deferral_unverified")
        atomic_write_json(marker_path, {"stage": stage,
            **{key: result[key] for key in ("started_at", "completed_at", "exit_code")},
            **{key: result[key] for key in ("attention_view_deferred", "attention_report_hash",
                "attention_deferral_completed_at") if key in result}})
    if result["name"] in {"research_backlog", "research_backlog_view"}:
        # Persist before composing the decision, including a killed child that
        # could not replace its own previous success report.
        marker = "last_view_run.json" if result["name"] == "research_backlog_view" else "last_run.json"
        marker_path = ROOT / "08_reviews/research_backlog.local" / marker
        extra = {}
        if result["name"] == "research_backlog_view" and result["exit_code"] == 0:
            try:
                child = read_json(marker_path, {})
                valid = (isinstance(child, dict) and child.get("exit_code") == 0
                    and child.get("schema_version") == "equity_research_backlog_run_v1"
                    and isinstance(child.get("report_hash"), str) and len(child["report_hash"]) == 64
                    and aware(result["started_at"]) <= aware(child["started_at"])
                        <= aware(child["completed_at"]) <= aware(result["completed_at"]))
            except (OSError, KeyError, ValueError, TypeError):
                valid = False
            if valid:
                result["backlog_view_report_hash"] = child["report_hash"]
                extra["report_hash"] = child["report_hash"]
            elif result.get("attention_report_hash_required") is not None:
                result.update(exit_code=1, outcome="failed", result_code="coordinated_attention_final_view_unverified")
        atomic_write_json(marker_path, {
            "schema_version": "equity_research_backlog_run_v1",
            **{key: result[key] for key in ("started_at", "completed_at", "exit_code")},
            **extra,
        })
    return result


def run_step(
    name: str,
    script_name: str,
    allowed_to_fail: bool,
    *,
    market_snapshot_mode: str = MARKET_SNAPSHOT_FETCH,
    maximum_child_seconds: float | None = None,
    refresh_public: bool | None = None,
    publication_only: bool = False,
    on_child_started=None,
    defer_attention_view: bool = False,
    attention_report_hash: str | None = None,
) -> dict[str, Any]:
    if defer_attention_view and name != "research_opportunity_objective":
        raise ValueError("attention_view_deferral_requires_objective_step")
    if attention_report_hash is not None and name != "research_backlog_view":
        raise ValueError("attention_report_binding_requires_final_view_step")
    coordinated = defer_attention_view or attention_report_hash is not None
    stamp = (lambda: now_et().isoformat()) if coordinated else iso_now
    started_at = stamp()
    start_clock = time.monotonic()
    from decision_dependencies import observe
    dependency_before = observe(ROOT, name)
    timeout_seconds = _child_timeout_seconds(name, market_snapshot_mode)
    if maximum_child_seconds is not None:
        # A short publication may reduce a child's allowance, never extend the
        # full-refresh allowance or the claim's fixed deadline.
        timeout_seconds = min(timeout_seconds, max(0.01, maximum_child_seconds))
    # Reusing an exact EOD close cannot suppress the independently due public
    # company/calendar/discovery work of a normal scheduled full refresh.
    public_network = market_snapshot_mode == MARKET_SNAPSHOT_FETCH if refresh_public is None else refresh_public
    extra_arguments = (
        ["--publication-only"]
        if name == "daily_decision" and publication_only
        else (["--root", str(ROOT), "--pipeline-coordinated", *(["--collect"] if public_network else [])])
        if name == "swing_candidate_history"
        else
        (["--refresh"] if public_network else [])
        if name == "earnings_event_discovery"
        else
        ["--stage", "objective", *(["--refresh"] if public_network else []),
         *(["--defer-attention-view"] if defer_attention_view else [])]
        if name == "research_opportunity_objective"
        else
        ["--apply-objective-updates"]
        if name == "research_backlog"
        else ["--recompose-only", *(["--attention-report-hash", attention_report_hash]
                                   if attention_report_hash is not None else [])]
        if name == "research_backlog_view"
        else ["--reuse-validated-snapshot"]
        if name == "market_refresh" and market_snapshot_mode == MARKET_SNAPSHOT_REUSE
        else
        ["--refresh"]
        if name == "sec_filing_artifacts" or (
            name == "market_discovery" and public_network
        )
        else ["--build"]
        if name == "evidence_packet"
        else []
    )
    try:
        completed = run_stage(
            [sys.executable, str(SCRIPT_DIR / script_name), *extra_arguments,
             *(["--no-lock"] if name == "market_refresh" else [])],
            cwd=ROOT,
            # Child diagnostics can contain third-party response fragments.
            # The durable refresh state records only finite status fields, so
            # do not capture or reflect stdout/stderr into a state file or a
            # launchd log.
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=timeout_seconds,
            check=False,
            on_start=on_child_started,
        )
    except subprocess.TimeoutExpired:
        return _record_work_step({
            "started_at": started_at, "completed_at": stamp(),
            "duration_seconds": round(time.monotonic() - start_clock, 3),
            "name": name,
            "dependency_before": dependency_before,
            **({"attention_view_deferral_requested": True} if defer_attention_view else {}),
            **({"attention_report_hash_required": attention_report_hash} if attention_report_hash is not None else {}),
            "script": script_name,
            "exit_code": 124,
            "allowed_to_fail": allowed_to_fail,
            "outcome": "timed_out",
            "result_code": f"child_timeout_{timeout_seconds}_seconds",
        })
    return _record_work_step({
        "started_at": started_at, "completed_at": stamp(),
        "duration_seconds": round(time.monotonic() - start_clock, 3),
        "name": name,
            "dependency_before": dependency_before,
        **({"attention_view_deferral_requested": True} if defer_attention_view else {}),
        **({"attention_report_hash_required": attention_report_hash} if attention_report_hash is not None else {}),
        "script": script_name,
        "exit_code": completed.returncode,
        "allowed_to_fail": allowed_to_fail,
        "outcome": "passed" if completed.returncode == 0 else "failed",
        "result_code": (
            "child_completed" if completed.returncode == 0 else "child_nonzero_exit"
        ),
    })


def safe_check() -> int:
    load_active_state()
    load_inhibit()
    missing = [
        script_name
        for _, script_name, _ in [*STEP_SPECS, CURRENT_STATUS_SPEC]
        if not (SCRIPT_DIR / script_name).exists()
    ]
    if missing:
        raise RuntimeError(f"missing daily refresh scripts: {','.join(missing)}")
    print(
        "safe_check_passed=true sender_reference=false smtp_config_read=false "
        "broker_connected=false order_code_created=false"
    )
    return 0


def consistent_steps(market_snapshot_mode, *, progress=None, deadline=None, refresh_public=None):
    """Retry only account-dependent work; never repeat objective/network quota.

    Continuous intake remains available even through retries. After two bounded
    retries, retain the real pending condition for the durable feedback worker.
    """
    steps, retries = [], []
    boundary = next(i for i, spec in enumerate(STEP_SPECS) if spec[0]=='earnings_incorporation')
    names = [spec[0] for spec in STEP_SPECS]
    coordinated = (progress is not None and all(name in names for name in
        ("research_opportunity_objective", "research_backlog_view", "daily_decision"))
        and names.index("research_opportunity_objective") < names.index("research_backlog_view") < names.index("daily_decision"))
    for attempt in range(3):
        with research_context(ROOT) as version:
            specs = STEP_SPECS if attempt==0 else STEP_SPECS[boundary:]
            results = [_progress_step(progress, spec, market_snapshot_mode, deadline=deadline,
                                      refresh_public=refresh_public,
                                      defer_attention_view=coordinated and spec[0] == "research_opportunity_objective") for spec in specs]
            if attempt==0:
                steps=results
            else:
                retries.append({'attempt':attempt,'account_input_version':version,'steps':results})
                replaced={r['name'] for r in results}
                steps=[r for r in steps if r['name'] not in replaced]+results
            try:
                with publication_guard(ROOT, version):
                    # Direct later composers must use the same proved account
                    # context. A new fill invalidates this checkpoint naturally.
                    if any(r['name']=='daily_decision' and r['exit_code']==0 for r in results):
                        atomic_write_json(ROOT/CHECKPOINT, {'schema_version':'equity_account_research_v1',
                            'account_input_version':version})
                    return steps, retries, True
            except ValueError as exc:
                if str(exc)!='account_inputs_changed_recompose_required': raise
    return steps, retries, False


def run_refresh(no_lock: bool, market_snapshot_mode: str = MARKET_SNAPSHOT_FETCH,
                *, refresh_public: bool | None = None) -> int:
    load_active_state()
    load_inhibit()
    if market_snapshot_mode not in MARKET_SNAPSHOT_MODES:
        raise ValueError("invalid market snapshot mode")
    lock_context = nullcontext() if no_lock else ExclusiveFileLock(DAILY_PIPELINE_LOCK_PATH)
    started_at = iso_now()
    refresh_cycle_date = cycle_date()
    expected_market_session = latest_published_market_session(now_et()).isoformat()
    deadline = time.monotonic() + FULL_REFRESH_MAX_SECONDS
    progress = {"schema_version": "equity_daily_refresh_progress_v1",
        "pipeline_pid": os.getpid(),
        "cycle_date": refresh_cycle_date, "expected_market_session": expected_market_session,
        "started_at": started_at, "market_snapshot_mode": market_snapshot_mode,
        "scheduled_public_refresh": refresh_public is True,
        "outcome": "in_progress", "running_stage": None, "steps": [],
        "research_passed": False, "email_attempted": False}
    with lock_context:
        snapshot_active_portfolio(ROOT)
        try:
            steps, account_recompositions, account_current = consistent_steps(market_snapshot_mode,
                progress=progress, deadline=deadline - FINAL_REPORT_RESERVE_SECONDS, refresh_public=refresh_public)
        finally:
            snapshot_active_portfolio(ROOT)
    hard_failures = [
        row["name"]
        for row in steps
        if row["exit_code"] != 0 and not row["allowed_to_fail"]
    ]
    soft_failures = [
        row["name"]
        for row in steps
        if row["exit_code"] != 0 and row["allowed_to_fail"]
        and row["name"] not in ADVISORY_STEPS
    ]
    # Discovery and the momentum study/review have no path to canonical eligibility. Their stale/unavailable
    # status is shown in the report; an outage must not suppress otherwise
    # valid held-position and order-risk reporting. Preserve the actual exit
    # code in steps and track the failure separately, without inventing success.
    advisory_failures = [row["name"] for row in steps
                         if row["name"] in ADVISORY_STEPS and row["exit_code"] != 0]
    decision_completed = any(
        row["name"] == "daily_decision" and row["exit_code"] == 0 for row in steps
    )
    if not account_current:
        hard_failures.append('account_recomposition_pending')
    if decision_completed and not hard_failures and not soft_failures:
        outcome = "passed"
    elif decision_completed:
        outcome = "degraded_decision_created"
    else:
        outcome = "failed"
    state = {
        "schema_version": "phase5r_daily_refresh_state_v1",
        "cycle_date": refresh_cycle_date,
        "expected_market_session": expected_market_session,
        "started_at": started_at,
        "completed_at": iso_now(),
        "outcome": outcome,
        "hard_failures": hard_failures,
        "soft_failures": soft_failures,
        "advisory_failures": advisory_failures,
        "decision_created": decision_completed,
        "market_snapshot_mode": market_snapshot_mode,
        "scheduled_public_refresh": refresh_public is True,
        "steps": steps,
        "account_recompositions": account_recompositions,
        "account_publication_current": account_current,
        "email_attempted": False,
        "email_sent": False,
        "broker_connected": False,
        "broker_account_read": False,
        "order_code_created": False,
    }
    # Keep the research-completion boundary stable while final reporting runs.
    state["research_completed_at"] = state["completed_at"]
    # A failed official scan still fails research and retains bounded recovery.
    # A separate, exact zero-order handoff can preserve useful status/held-plan
    # communication. Never relabel this run as passed or borrow an older draft.
    if outcome == "degraded_decision_created" and soft_failures == ["official_evidence"] and not hard_failures:
        from refresh_handoff import make_limited_handoff
        try:
            state["limited_status_handoff"] = make_limited_handoff(state, root=ROOT, current=now_et())
        except (OSError, ValueError, KeyError, TypeError) as exc:
            state["limited_status_handoff_unavailable"] = True
            # Preserve only our finite validation codes, never a remote source
            # fragment or filesystem exception in a launchd-readable receipt.
            known = {"limited_status_decision_not_from_current_refresh", "limited_status_market_not_validated",
                     "limited_status_missing_failed_evidence_gate", "limited_status_current_contract_required",
                     "limited_status_evidence_blocker_missing", "limited_status_execution_boundary_invalid",
                     "limited_status_positive_order_not_allowed", "limited_status_brief_mismatch",
                     "limited_status_artifact_changed_during_validation"}
            state["limited_status_handoff_reason"] = (str(exc) if str(exc) in known
                                                       else "limited_status_source_or_contract_validation_failed")
    atomic_write_json(DAILY_REFRESH_STATE_PATH, state)
    progress.update(outcome="finished", running_stage=None, completed_at=state["completed_at"],
                    full_refresh_outcome=outcome)
    atomic_write_json(ROOT / PROGRESS_REL, progress)
    from workflow_evaluation import record_refresh
    record_refresh(state)
    # The earlier evaluation step cannot see its own unfinished refresh in the
    # append-only history. Re-render after committing that record so the status
    # report includes this run's result and measured durations.
    state["workflow_evaluation_update"] = run_step(
        "workflow_evaluation_final", "create_workflow_evaluation.py", True,
        market_snapshot_mode=market_snapshot_mode,
        maximum_child_seconds=max(0.01, deadline - time.monotonic()),
    )
    atomic_write_json(DAILY_REFRESH_STATE_PATH, state)
    # The status report must observe this run's final outcome rather than the
    # prior run.  Treat reporting as non-canonical: a rendering failure is
    # recorded but cannot turn an otherwise valid deterministic decision into
    # a failed research cycle.
    status_step = run_step(
        *CURRENT_STATUS_SPEC,
        market_snapshot_mode=market_snapshot_mode,
        maximum_child_seconds=max(0.01, deadline - time.monotonic()),
    )
    state["current_status_update"] = status_step
    state["completed_at"] = iso_now()
    atomic_write_json(DAILY_REFRESH_STATE_PATH, state)
    log_daily_run(
        component="daily_refresh",
        run_mode="public_research_no_send",
        outcome=outcome,
        reason=(
            "complete"
            if outcome == "passed"
            else ",".join(hard_failures + soft_failures) or "decision_not_created"
        ),
    )
    print(
        f"daily_refresh_outcome={outcome} decision_created="
        f"{str(decision_completed).lower()} email_attempted=false "
        f"hard_failures={','.join(hard_failures) or 'none'} "
        f"soft_failures={','.join(soft_failures) or 'none'}"
    )
    # Limited-status delivery is independently validated; this is still not
    # scheduler research success. Retain bounded retries and failed-stage facts.
    return 0 if outcome == "passed" else 1


def main() -> int:
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--run", action="store_true")
    mode.add_argument("--safe-check", action="store_true")
    parser.add_argument(
        "--no-lock",
        action="store_true",
        help="internal: caller already owns the daily pipeline lock",
    )
    parser.add_argument(
        "--market-snapshot-mode",
        choices=MARKET_SNAPSHOT_MODES,
        default=MARKET_SNAPSHOT_FETCH,
        help="internal: either fetch public data or reuse an exact validated local close",
    )
    parser.add_argument("--refresh-public", action="store_true", default=None,
                        help="internal: scheduled public company/calendar work independent of EOD reuse")
    args = parser.parse_args()
    if args.safe_check:
        if args.no_lock:
            raise ValueError("--no-lock is valid only with --run")
        return safe_check()
    from replay_scratch import configure
    configure(ROOT)
    return run_refresh(args.no_lock, args.market_snapshot_mode, refresh_public=args.refresh_public)


if __name__ == "__main__":
    raise SystemExit(main())
