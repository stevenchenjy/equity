#!/usr/bin/env python3
"""Record the installed policy observed at assignment start, without running a job."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
import sys
from uuid import uuid4

from account_common import validate_account_state
from active_config import load_active_config
from daily_common import ROOT, atomic_write_json, now_et, read_json, sha256_file
from delivery_schedule import synthesis_windows
from effective_policy import ACCOUNT_KEYS, allocation
from migrate_allocation_policy import ACCOUNT, CONFIG
from production_strategies import REGISTRY, readiness
import release_acceptance as release
from run_runtime_scheduler import PRODUCTION_RUNTIME_ROOT

ASSIGNMENTS = ("automation", "market-hours-short-equity-assessments",
               "extended-hours-equity-research", "long-term-equity-entry-watch")
RECEIPTS = Path("00_project_control/run_logs/assignment_policy.local")


def _installed(root: Path) -> dict:
    selection = release.selected(root)
    if release.git(root, "rev-parse", "HEAD").decode().strip() != selection["revision"]:
        raise ValueError("assignment_revision_not_installed")
    if release.git(root, "--no-optional-locks", "status", "--porcelain", "--untracked-files=all",
                   "--", release.SCRIPTS, "01_policies", CONFIG):
        raise ValueError("assignment_installed_sources_changed")
    return selection


def _digests(root: Path) -> dict:
    results = {}
    for path in (CONFIG, REGISTRY, ACCOUNT):
        if (root / path).resolve() != root / path or not (root / path).is_file():
            raise ValueError(f"assignment_input_not_regular:{path}")
        results[path] = sha256_file(root / path)
    return results


def record(root: Path, assignment: str, *, rollout_check: bool = False) -> dict:
    if assignment not in ASSIGNMENTS or type(rollout_check) is not bool:
        raise ValueError("assignment_invalid")
    if root != PRODUCTION_RUNTIME_ROOT or root.resolve() != root:
        raise ValueError("assignment_requires_installed_runtime")
    selection = _installed(root)
    revision, qualification = selection["revision"], selection["receipt"]
    manifest = release.read_manifest(root, release.store_for(root), revision, qualification)
    digests = _digests(root)
    for path in (CONFIG, REGISTRY):
        if manifest["bindings"][path] != digests[path]:
            raise ValueError(f"assignment_release_binding_mismatch:{path}")
    config = load_active_config(root / CONFIG)
    admission = readiness(root)
    if admission["ready"] is not True or admission != manifest["admission"]:
        raise ValueError("assignment_strategy_admission_mismatch")
    private = validate_account_state(read_json(root / ACCOUNT))
    limits = config["account"]["research_risk_limits"]
    expected = {**config["account"], **limits}
    for key in sorted(ACCOUNT_KEYS.keys() | limits.keys()):
        field = ACCOUNT_KEYS.get(key, key)
        if field not in private or isinstance(private[field], bool) or private[field] != expected[key]:
            raise ValueError(f"assignment_private_policy_mismatch:{field}")

    if _installed(root) != selection or _digests(root) != digests:
        raise ValueError("assignment_inputs_changed")
    observed = now_et()
    notifications = config["notifications"]
    cadence = {key: notifications[key] for key in (
        "mandatory_daily_briefs", "intraday_alerts_enabled", "short_assessment_slots_et",
        "short_assessment_budget_minutes", "regular_synthesis_window", "regular_synthesis_from"
    ) if key in notifications}
    cadence["synthesis_windows_et"] = synthesis_windows(notifications, observed.date())
    kind = "rollout_check" if rollout_check else "assignment_start"
    directory = root / RECEIPTS
    if directory.resolve() != directory:
        raise ValueError("assignment_receipt_directory_invalid")
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = directory / f"{assignment}-{kind}-{uuid4().hex}.json"
    result = dict(schema="equity_assignment_policy_v1", assignment=assignment, kind=kind,
                  rollout_check=rollout_check, observed_at=observed.isoformat(), revision=revision,
                  qualification_sha256=qualification, config_sha256=digests[CONFIG],
                  registry_sha256=digests[REGISTRY], policy=allocation(config), cadence=cadence,
                  receipt_path=str(path))
    atomic_write_json(path, result)
    return result


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--assignment", choices=ASSIGNMENTS, required=True)
    parser.add_argument("--rollout-check", action="store_true")
    args = parser.parse_args(argv)
    try:
        result = record(ROOT, args.assignment, rollout_check=args.rollout_check)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RuntimeError, OverflowError, subprocess.SubprocessError) as error:
        print(f"assignment_policy_blocked: {error}", file=sys.stderr)
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
