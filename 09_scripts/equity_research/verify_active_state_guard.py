#!/usr/bin/env python3
"""Read-only verifier for the one canonical Phase 5R daily workflow.

The verifier never invokes a pipeline, sender, installer, scheduler kickstart,
provider, or broker surface.  It never opens SMTP configuration content.
Historical weekly files may exist, but no canonical runtime source, active
input registry row, launchd job, or state field may authorize them.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import plistlib
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[2]
CONTROL_DIR = ROOT / "00_project_control"
SCHEDULER_DIR = ROOT / "07_automation" / "scheduler"
SCRIPT_DIR = ROOT / "09_scripts" / "equity_research"
LAUNCH_AGENTS = Path.home() / "Library" / "LaunchAgents"
LAUNCH_DOMAIN = f"gui/{os.getuid()}"
PRODUCTION_RUNTIME_ROOT = Path("/Users/messssi/LocalRuntime/equity")
PRODUCTION_RUNTIME_WRAPPER = (
    PRODUCTION_RUNTIME_ROOT
    / "09_scripts"
    / "equity_research"
    / "run_runtime_scheduler.py"
)
EXTERNAL_DAILYREFRESH_LAUNCHER = Path(
    "/Users/messssi/Library/Application Support/EquityResearch/bin/"
    "dailyrefresh_launcher.py"
)

STATE_PATH = CONTROL_DIR / "active_decision_state.yaml"
INHIBIT_PATH = (
    SCHEDULER_DIR / "maintenance_inhibit.local.json"
)
ALLOWED_PATH = CONTROL_DIR / "allowed_active_inputs.csv"
DEPRECATED_PATH = CONTROL_DIR / "deprecated_workflows.csv"
STALE_REPORT_PATH = (
    CONTROL_DIR / "stale_file_guard_report.csv"
)
POLICY_PATH = CONTROL_DIR / "active_state_policy.md"
ACTIVE_CONFIG_PATH = CONTROL_DIR / "active_production_config.json"
# These newly introduced readers explicitly report pending/degraded when no
# first receipt or analyst review exists. Optionality is a closed path/type
# contract, never a registry-controlled exemption for other required inputs.
OPTIONAL_ACTIVE_INPUTS = {
    "08_reviews/swing_benchmarks_v2.local/comparisons.jsonl": "optional_append_only",
    "08_reviews/swing_benchmarks_v2.local/forward_reviews.jsonl": "optional_append_only",
    "08_reviews/swing_research_v3.local/ledger.jsonl": "optional_append_only",
    "08_reviews/earnings_survival.local/ledger.jsonl": "optional_append_only",
    "08_reviews/swing_benchmarks.local/comparisons.jsonl": "optional_append_only",
    "08_reviews/swing_benchmarks.local/forward_reviews.jsonl": "optional_append_only",
    "08_reviews/swing_research_v2.local/ledger.jsonl": "optional_append_only",
    "03_source_data/equity_research/swing_candidate_quotes.local/current.json": "optional_public_source_receipt",
    "00_project_control/run_logs/swing_observer.local/current.json": "optional_generated_research",
    "08_reviews/swing_research.local/ledger.jsonl": "optional_append_only",
    "03_source_data/equity_research/intraday_prices.local/current.json": "optional_public_source_receipt",
    "04_research/company_research/intraday_portfolio_risk.local.json": "optional_generated_research",
    "03_source_data/equity_research/earnings_events.local.json": "optional_append_only",
    "03_source_data/equity_research/earnings_events_status.local.json": "optional_generated_research",
    "00_project_control/run_logs/account_research_version.local.json": "optional_generated_research",
    "03_source_data/equity_research/market_feed.local/current.json": "optional_public_source_receipt",
    "04_data/equity_research/company_valuation_admissions.local.json": "optional_private",
    "04_data/equity_research/company_valuation_admission_status.local.json": "optional_generated_research",
    "08_reviews/current/capital_decision.local.json": "optional_generated_research",
    "08_reviews/decision_resolution.local/queue.json": "optional_generated_research",
    "04_research/company_research/opportunities.local/store.json": "optional_append_only",
    "04_research/company_research/priority_reviews.local.json": "optional_append_only",
    "04_research/company_research/opportunities.local/report.json": "optional_generated_research",
    "04_research/company_research/opportunities.local/experiment_approvals.json": "optional_private",
    "04_research/company_research/opportunities.local/owner_requests.json": "optional_private",
    "06_execution_records/dashboard_feedback_pending.local.json": "optional_private",
    "04_research/company_research/research_backlog.local.json": "optional_generated_research",
    "04_research/company_research/research_backlog_history.local.jsonl": "optional_append_only",
    "08_reviews/capital_work_queue.local/state.json": "optional_generated_research",
    "05_risk_and_positions/investment_plans.local.json": "optional_versioned_private",
    "05_risk_and_positions/plan_source_resolutions.local.json": "optional_append_only",
    "04_research/company_research/thesis_dossiers.local.json": "optional_versioned_private",
    "03_source_data/equity_research/earnings_incorporation_status.local.json": "optional_generated_research",
    "08_reviews/current/workflow_evaluation.local.json": "optional_generated_research",
    "05_risk_and_positions/performance_observations.local.jsonl": "optional_append_only",
    "04_research/company_research/issuer_news_review_queue.local.jsonl": "optional_append_only",
    "05_risk_and_positions/thesis_reviews.local.json": "optional_current_review",
    "04_research/company_research/long_horizon_research.local.json": "optional_generated_research",
    "04_research/company_research/market_regime.local.json": "optional_generated_research",
    "03_source_data/equity_research/official_news_events.local.json": "optional_generated_research",
    "03_source_data/equity_research/official_news_status.local.json": "optional_generated_research",
}
OPTIONAL_ACTIVE_PATTERNS = {
    "08_reviews/swing_benchmarks_v2.local/**/*": "optional_private_research_history",
    "08_reviews/swing_research_v3.local/**/*": "optional_private_research_history",
    "08_reviews/earnings_survival.local/**/*": "optional_private_research_history",
    "08_reviews/swing_benchmarks.local/**/*": "optional_private_research_history",
    "03_source_data/equity_research/swing_benchmark_quotes.local/**/*": "optional_public_source_receipt",
    "08_reviews/swing_research_v2.local/**/*": "optional_private_research_history",
    "03_source_data/equity_research/swing_candidate_quotes.local/**/*.json": "optional_public_source_receipt",
    "03_source_data/equity_research/swing_candidate_history.local/**/*": "optional_public_source_receipt",
    "00_project_control/run_logs/swing_observer.local/receipts/*.json": "optional_generated_research",
    "08_reviews/swing_research.local/**/*": "optional_private_research_history",
    "03_source_data/equity_research/intraday_prices.local/**/*.json": "optional_public_source_receipt",
    "03_source_data/equity_research/intraday_prices.local/responses/*.bin": "optional_public_source_receipt",
    "04_research/company_research/intraday_portfolio_risk.local/assessments/*.json": "optional_generated_research",
    "03_source_data/equity_research/earnings_events.local/**/*.json": "optional_public_source_receipt",
    "03_source_data/equity_research/market_feed.local/**/*.json": "optional_public_source_receipt",
    "02_filings/issuer_filings/financial_supplements.local/*/*/*.raw": "optional_public_source_receipt",
    "02_filings/issuer_filings/financial_supplements.local/*/*/*.json": "optional_public_source_receipt",
    "03_source_data/equity_research/sec_acceptance_corrections/sec_acceptance_correction_v*.json": "optional_public_source_correction",
    "02_filings/sec_acceptance_proofs/*.raw": "optional_public_source_receipt",
    "04_data/equity_research/company_valuation_observations.local/*.json": "optional_private_research_history",
    "04_research/company_research/objective_evidence.local/*.json": "optional_generated_research",
    "05_risk_and_positions/allocation_policy_migrations.local/*.json": "optional_private_reconciliation_proof",
}
# Static source validation must not depend on private/generated runtime state.
# This is a closed path/kind list, not a registry-supplied freshness exemption.
# Runtime validation (the default) still requires every one of these inputs.
RUNTIME_REQUIRED_PATHS = {
    ("exact", path) for path in (
        "05_risk_and_positions/current_account_state.local.json",
        "05_risk_and_positions/current_positions.local.csv",
        "06_execution_records/manual_executions.local.csv",
        "06_execution_records/pending_execution_report.csv",
        "06_execution_records/reconciliation_report.csv",
        "03_source_data/equity_research/market_data_snapshot.csv",
        "03_source_data/equity_research/market_data_quality_report.csv",
        "03_source_data/equity_research/candidates_with_market_data.csv",
        "03_source_data/equity_research/signal_scores.csv",
        "03_source_data/equity_research/daily_evidence_status.json",
        "03_source_data/equity_research/daily_fundamentals.csv",
        "03_source_data/equity_research/sec_filing_artifact_index.json",
        "04_research/company_research/daily_decision.json",
        "07_automation/email_briefs/daily_email_brief.txt",
        "07_automation/email_briefs/daily_email_brief.html",
        "07_automation/email_delivery/daily_delivery_ledger.csv",
    )
} | {
    ("pattern", "04_research/company_research/*.csv"),
    ("pattern", "05_risk_and_positions/generated/current/*.csv"),
}
SMTP_CONFIG_PATH = (
    ROOT
    / "07_automation"
    / "email_delivery"
    / "email_config.local.json"
)

ACTIVE_JOBS = {
    "com.steven.equity_research.dailyrefresh": "dailyrefresh",
    "com.steven.equity_research.dailydecision": "dailydecision",
}
RETIRED_JOBS = (
    "com.steven.phase5r.dailyrefresh",
    "com.steven.phase5r.dailydecision",
    "com.steven.phase5r.dailybrief",
    "com.steven.phase5r.weeklyconviction",
    "com.steven.phase5r.weeklycatchup",
)
SHADOW_JOB = "com.steven.phase5r.llmshadow"
CANONICAL_RUNTIME_FILES = (
    "daily_common.py",
    "run_daily_refresh.py",
    "run_daily_decision_pipeline.py",
    "run_daily_refresh_scheduler.py",
    "run_daily_scheduler.py",
    "run_runtime_scheduler.py",
    "create_daily_decision_and_brief.py",
    "send_daily_email.py",
)
FORBIDDEN_CANONICAL_MARKERS = (
    "weekly_conviction",
    "weeklyconviction",
    "weeklycatchup",
    "phase5r_c1",
    "phase5r_c2",
    "phase5r_c3",
    "phase5r_c5",
    "phase5r_c6",
    "phase5r_c7",
    "send_phase5r_c",
    "production_shadow",
    "phase5r_llm_provider",
    "run_phase5r_llm_shadow",
    "openai_api_key",
)
EXPECTED_STATE = {
    "current_workflow": "daily_decision",
    "active_pipeline": "phase5r_daily",
    "primary_decision": "daily_account_aware_decision",
    "email_delivery_allowed_from": "phase5r_daily_only",
    "active_research_phase": "phase5r_daily",
    "active_action_planner": "phase5r_c9_account_aware",
    "active_email_brief": "phase5r_daily",
    "active_state_guard": "phase5r_daily",
    "d1_scheduler_status": "retired_unloaded",
    "d2_scheduler_status": "retired_unloaded",
    "d3_scheduler_status": "retired_unloaded",
    "archived_folders_allowed_as_input": "no",
    "broker_connection_allowed": "no",
    "order_code_allowed": "no",
    "manual_execution_only": "yes",
    "llm_shadow_canonical_influence": "disabled_archived",
    "llm_shadow_scheduler_status": "retired_archived_not_installed",
    "production_shadow_status": "retired_archived",
    "production_shadow_scheduler_status": "retired_archived_no_launchagent",
    "production_shadow_canonical_influence": "disabled",
    "production_shadow_email_status": "retired_archived",
}


@dataclass(frozen=True, slots=True)
class Check:
    check_id: str
    passed: bool
    detail: str


def _read_json(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as handle:
        payload = json.load(handle)
    if not isinstance(payload, dict):
        raise ValueError(f"{path.name} must contain one JSON object")
    return payload


def _read_csv(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def _loaded(label: str) -> bool:
    return (
        subprocess.run(
            [
                "/bin/launchctl",
                "print",
                f"{LAUNCH_DOMAIN}/{label}",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        ).returncode
        == 0
    )


def _smtp_stat() -> tuple[int, int, int] | str:
    try:
        metadata = SMTP_CONFIG_PATH.stat()
    except FileNotFoundError:
        return "absent"
    return (
        metadata.st_size,
        metadata.st_mtime_ns,
        metadata.st_ctime_ns,
    )


def _safe_optional_entry(path: Path, *, directory: bool = False, absent: bool = False) -> bool:
    """Allow real registered containers without following input symlinks."""
    try:
        from decision_publication import MEMBERS, snapshot_paths
        rel = str(path.relative_to(ROOT))
        if rel in MEMBERS and path.is_symlink():
            return snapshot_paths(ROOT, [rel])[rel].is_file()
        ancestor = ROOT
        for part in path.relative_to(ROOT).parts:
            ancestor /= part
            if ancestor.is_symlink():
                return False
        return path.is_file() or (directory and path.is_dir()) or (absent and not path.exists())
    except (OSError, ValueError):
        return False


def _registry_paths(
    rows: list[dict[str, str]],
    *, include_runtime: bool = True,
) -> tuple[list[str], list[str]]:
    missing: list[str] = []
    forbidden: list[str] = []
    for row in rows:
        path_spec = row.get("path_spec", "")
        path_kind = row.get("path_kind", "")
        freshness = row.get("decision_freshness", "")
        optional = (
            path_kind == "exact"
            and OPTIONAL_ACTIVE_INPUTS.get(path_spec) == freshness
        ) or (
            path_kind == "pattern"
            and OPTIONAL_ACTIVE_PATTERNS.get(path_spec) == freshness
        )
        if freshness.startswith("optional_") and not optional:
            forbidden.append(f"{row.get('registry_id', '')}:unsupported_optional_input")
        if row.get("allowed_as_active_input") != "yes":
            forbidden.append(
                f"{row.get('registry_id', '')}:not_explicitly_allowed"
            )
        lowered = path_spec.lower()
        if (
            "11_archive" in lowered
            or any(
                marker in lowered
                for marker in (
                    "phase5r_c5",
                    "phase5r_c6",
                    "phase5r_c7",
                    "weekly",
                )
            )
        ):
            forbidden.append(
                f"{row.get('registry_id', '')}:{path_spec}"
            )
        if not include_runtime and (path_kind, path_spec) in RUNTIME_REQUIRED_PATHS:
            continue  # All registry permission/forbidden checks above still run.
        if path_kind == "exact":
            target = ROOT / path_spec
            if (optional and not _safe_optional_entry(target, absent=True)) or (
                not optional and not target.is_file()
            ):
                missing.append(path_spec)
        elif path_kind == "pattern":
            matches = list(ROOT.glob(path_spec))
            container = ROOT
            for part in Path(path_spec).parts:
                if any(marker in part for marker in "*?["):
                    break
                container /= part
            if (optional and (
                not _safe_optional_entry(container, directory=True, absent=True)
                or any(not _safe_optional_entry(path, directory=path_spec.endswith("/**/*")) for path in matches)
            )) or (
                not optional and not any(path.is_file() for path in matches)
            ):
                missing.append(path_spec)
        else:
            forbidden.append(
                f"{row.get('registry_id', '')}:invalid_path_kind"
            )
    return missing, forbidden


def _deprecated_registry_issues(
    rows: list[dict[str, str]],
) -> list[str]:
    issues: list[str] = []
    required_ids = {f"DW-{index:03d}" for index in range(1, 12)}
    by_id = {row.get("workflow_id", ""): row for row in rows}
    if set(by_id) != required_ids:
        issues.append("closed_workflow_id_set_mismatch")
    for workflow_id, row in by_id.items():
        if (
            row.get("active_input_allowed") != "no"
            or row.get("email_send_allowed") != "no"
            or row.get("scheduler_allowed") != "no"
            or row.get("status")
            not in {
                "retired",
                "retired_unloaded",
                "archived_evidence_only",
                "context_only",
                "evidence_only",
            }
        ):
            issues.append(workflow_id)
    return issues


def _canonical_source_issues() -> list[str]:
    issues: list[str] = []
    for name in CANONICAL_RUNTIME_FILES:
        path = SCRIPT_DIR / name
        if not path.is_file():
            issues.append(f"{name}:missing")
            continue
        text = path.read_text(encoding="utf-8")
        try:
            compile(text, str(path), "exec")
        except SyntaxError:
            issues.append(f"{name}:syntax")
            continue
        lowered = text.lower()
        for marker in FORBIDDEN_CANONICAL_MARKERS:
            if marker in lowered:
                issues.append(f"{name}:{marker}")
    return sorted(issues)


def _plist_issues() -> list[str]:
    issues: list[str] = []
    for label, job_name in ACTIVE_JOBS.items():
        template = SCHEDULER_DIR / f"{label}.plist.template"
        installed = LAUNCH_AGENTS / f"{label}.plist"
        if not _loaded(label):
            issues.append(f"{label}:not_loaded")
        if (
            not template.is_file()
            or not installed.is_file()
            or template.read_bytes() != installed.read_bytes()
        ):
            issues.append(f"{label}:template_mismatch")
            continue
        with template.open("rb") as handle:
            payload = plistlib.load(handle)
        arguments = payload.get("ProgramArguments", [])
        expected_arguments = (
            [str(EXTERNAL_DAILYREFRESH_LAUNCHER)]
            if label == "com.steven.equity_research.dailyrefresh"
            else [
                "/Library/Frameworks/Python.framework/Versions/3.13/bin/python3",
                str(PRODUCTION_RUNTIME_WRAPPER),
                "--job",
                job_name,
            ]
        )
        if not (
            payload.get("Label") == label
            and payload.get("RunAtLoad") is (job_name != "dailydecision")
            and payload.get("ProcessType") == "Standard"
            and payload.get("KeepAlive") is False
            and payload.get("StartInterval") == 900
            and (payload.get("StartCalendarInterval") == [{"Hour": 13, "Minute": 30}, {"Hour": 14, "Minute": 25}]
                 if job_name == "dailyrefresh" else "StartCalendarInterval" not in payload)
            and payload.get("WorkingDirectory") == str(PRODUCTION_RUNTIME_ROOT)
            and arguments == expected_arguments
        ):
            issues.append(f"{label}:invariants")
    for label in RETIRED_JOBS:
        if _loaded(label) or (
            LAUNCH_AGENTS / f"{label}.plist"
        ).exists():
            issues.append(f"{label}:retired_job_present")
    if _loaded(SHADOW_JOB) or (
        LAUNCH_AGENTS / f"{SHADOW_JOB}.plist"
    ).exists():
        issues.append(f"{SHADOW_JOB}:prematurely_active")
    return issues


def collect_checks(*, include_runtime: bool) -> list[Check]:
    checks: list[Check] = []
    state = _read_json(STATE_PATH)
    state_mismatches = [
        f"{key}={state.get(key)!r}"
        for key, expected in EXPECTED_STATE.items()
        if state.get(key) != expected
    ]
    checks.append(
        Check(
            "active_state.daily_only",
            not state_mismatches,
            "mismatches=" + (",".join(state_mismatches) or "none"),
        )
    )

    if include_runtime:
        try:
            inhibit = _read_json(INHIBIT_PATH)
            inhibit_ok = (inhibit.get("active") is False
                          and inhibit.get("allowed_pipeline") == "phase5r_daily")
            detail = f"active={inhibit.get('active')!r};allowed_pipeline={inhibit.get('allowed_pipeline')!r}"
        except (OSError, ValueError) as error:
            inhibit_ok, detail = False, type(error).__name__
        checks.append(Check("maintenance_inhibit.daily_only", inhibit_ok, detail))

    allowed_rows = _read_csv(ALLOWED_PATH)
    missing, forbidden = _registry_paths(allowed_rows, include_runtime=include_runtime)
    checks.append(
        Check(
            "active_input_registry.daily_only",
            bool(allowed_rows) and not missing and not forbidden,
            (
                f"scope={'runtime' if include_runtime else 'static_source'};"
                f"rows={len(allowed_rows)};missing={missing};"
                f"forbidden={forbidden}"
            ),
        )
    )

    deprecated_rows = _read_csv(DEPRECATED_PATH)
    deprecated_issues = _deprecated_registry_issues(deprecated_rows)
    checks.append(
        Check(
            "deprecated_workflows.closed",
            not deprecated_issues,
            (
                f"rows={len(deprecated_rows)};"
                f"issues={deprecated_issues}"
            ),
        )
    )

    guard_rows = _read_csv(STALE_REPORT_PATH)
    weekly_allowed = [
        row.get("check_id", "")
        for row in guard_rows
        if (
            any(
                marker in row.get("path_or_pattern", "").lower()
                for marker in ("weekly", "phase5r_c5", "phase5r_c6", "phase5r_c7")
            )
            and row.get("active_input_allowed") != "no"
        )
    ]
    archive_excluded = any(
        row.get("guard_decision") == "exclude_all"
        and "11_archive" in row.get("path_or_pattern", "")
        and row.get("active_input_allowed") == "no"
        for row in guard_rows
    )
    checks.append(
        Check(
            "stale_guard.weekly_archive_closed",
            not weekly_allowed and archive_excluded,
            (
                f"weekly_allowed={weekly_allowed};"
                f"archive_excluded={archive_excluded}"
            ),
        )
    )

    source_issues = _canonical_source_issues()
    checks.append(
        Check(
            "canonical_source.no_weekly_dependency",
            not source_issues,
            f"issues={source_issues}",
        )
    )

    registry = _read_json(ACTIVE_CONFIG_PATH).get("model_policy", {})
    model_disabled = (
        registry.get("status") == "removed_from_active_production"
        and registry.get("active") is False
        and registry.get("calls_allowed") is False
        and registry.get("actual_calls") == 0
        and registry.get("metered_cost_usd") == 0.0
        and registry.get("monthly_hard_cap_usd") == 0.0
        and registry.get("canonical_authority") is False
    )
    checks.append(
        Check(
            "model_influence.disabled",
            model_disabled,
            (
                f"status={registry.get('status')!r};"
                f"calls_allowed={registry.get('calls_allowed')!r}"
            ),
        )
    )

    required_files = (
        POLICY_PATH,
        STATE_PATH,
        *((INHIBIT_PATH,) if include_runtime else ()),
        ALLOWED_PATH,
        DEPRECATED_PATH,
        STALE_REPORT_PATH,
        ACTIVE_CONFIG_PATH,
    )
    missing_control = [
        str(path.relative_to(ROOT))
        for path in required_files
        if not path.is_file()
    ]
    checks.append(
        Check(
            "control_files.present",
            not missing_control,
            f"missing={missing_control}",
        )
    )

    if include_runtime:
        plist_issues = _plist_issues()
        checks.append(
            Check(
                "launchd.daily_only",
                not plist_issues,
                f"issues={plist_issues}",
            )
        )
    return checks


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--static-only",
        action="store_true",
        help="verify source policy/registry rules; skip runtime artifact presence and host launchd state",
    )
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    smtp_before = _smtp_stat()
    checks = collect_checks(include_runtime=not args.static_only)
    smtp_after = _smtp_stat()
    checks.append(
        Check(
            "smtp_config.not_opened_or_modified",
            smtp_before == smtp_after,
            f"metadata_unchanged={smtp_before == smtp_after}",
        )
    )
    passed = all(check.passed for check in checks)
    payload = {
        "schema_version": "phase5r_canonical_workflow_check_v1",
        "passed": passed,
        "canonical_workflow": "daily_decision",
        "canonical_pipeline": "phase5r_daily",
        "checks": [asdict(check) for check in checks],
        "boundaries": {
            "pipeline_invoked": False,
            "sender_invoked": False,
            "email_attempted": False,
            "smtp_config_read": False,
            "provider_invoked": False,
            "broker_connected": False,
            "order_code_created": False,
            "canonical_effect": False,
            "files_written": False,
        },
    }
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, sort_keys=True))
    else:
        failures = [
            check.check_id for check in checks if not check.passed
        ]
        print(
            "canonical_workflow_status="
            f"{'passed' if passed else 'failed'} "
            "workflow=daily_decision pipeline=phase5r_daily "
            f"checks={len(checks)} "
            f"failures={','.join(failures) or 'none'} "
            "weekly_active=false llm_active=false "
            "email_attempted=false smtp_config_read=false "
            "provider_invoked=false broker_connected=false "
            "order_code_created=false files_written=false"
        )
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
