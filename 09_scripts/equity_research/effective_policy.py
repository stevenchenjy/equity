"""Read-only allocation reconciliation. No fetch, qualification, select or send."""
from __future__ import annotations

import argparse
from copy import deepcopy
import json
import subprocess
from pathlib import Path

from active_config import allocation_review, load_active_config
from daily_common import read_json, sha256_file
from migrate_allocation_policy import ACCOUNT, CONFIG
from production_strategies import readiness, REGISTRY

# The completed generation is external to the decision it hashes.
HEARTBEAT = "00_project_control/run_logs/runtime_heartbeat.local.json"
ACCOUNT_KEYS = {"core_minimum_pct": "core_minimum_pct", "core_target_pct": "core_allocation_target_pct",
                "active_target_pct": "active_stock_target_pct", "cash_target_pct": "cash_target_pct",
                "active_stock_hard_cap_pct": "active_stock_hard_cap_pct"}


def propose(config: dict, *, synthesis: bool = False) -> dict:
    """Copy only the reviewed changes. Never update admission or financial records."""
    review = allocation_review()
    before = config["account"]
    for key, expected in review["prior"].items():
        actual = before["research_risk_limits"].get(key) if key == "active_stock_hard_cap_pct" else before.get(key)
        if actual != expected:
            raise ValueError(f"migration_predecessor_mismatch:{key}:expected={expected}:actual={actual}")
    new = deepcopy(config)
    new["account"].update(review["requested"], **review["proposed"])
    new["account"]["research_risk_limits"].update(review["separate_cap_proposal"])
    if synthesis:
        new["notifications"].update(review["separate_delivery_proposal"])
    return new


def allocation(config: dict) -> dict:
    a = config["account"]
    return dict(version=a["allocation_policy_version"], core_tickers=a["core_allocation_tickers"],
                core_minimum_pct=a["core_minimum_pct"], core_target_pct=a["core_target_pct"],
                stock_target_pct=a["active_target_pct"], cash_target_pct=a["cash_target_pct"],
                stock_maximum_pct=a["research_risk_limits"]["active_stock_hard_cap_pct"])


def mismatches(config: dict, decision: dict, *, legacy=False) -> list[str]:
    expected = allocation(config)
    issues = []
    for key, value in expected.items():
        if legacy and key in ("stock_target_pct", "cash_target_pct"):
            continue
        actual = decision.get("allocation_policy", {}).get(key)
        if value != actual:
            issues.append(f"decision.{key}:expected={value}:actual={actual}")
    household = decision.get("household_planning") or {}
    for key in ("core_minimum_pct", "stock_maximum_pct"):
        if key in household and str(household[key]) != f"{expected[key]:g}":
            issues.append(f"household.{key}:expected={expected[key]}:actual={household[key]}")
    return issues


def decision_view(root: Path, decision: dict) -> dict:
    config = load_active_config(root / CONFIG)
    policy = allocation(config)
    digest = sha256_file(root / CONFIG)
    errors = mismatches(config, decision)
    if decision["capital_decision"]["source_bindings"].get(CONFIG) != digest:
        errors.append("capital.config_sha256")
    if errors:
        raise ValueError("allocation_policy_mismatch:" + ",".join(errors))
    review = allocation_review()
    requested = review["requested"]["core_minimum_pct"]
    pending = policy["core_minimum_pct"] != requested
    summary = (f"SPY and QQQM together have a {policy['core_minimum_pct']:g}% minimum. "
               f"The individual stock cap is {policy['stock_maximum_pct']:g}% in aggregate.")
    if pending:
        summary += f" The requested {requested:g}% floor is pending migration."
    return dict(schema="equity_decision_policy_v1", policy=policy, config_sha256=digest,
                requested_floor_pct=requested, summary=summary)


def reconcile(*, published, selected, job, generation, policy, issues, verified_worker=None) -> dict:
    review = allocation_review()
    issues = list(issues)
    if not selected or published != selected:
        issues.append("published_revision_differs_from_selection")
    if not job or job != selected:
        issues.append("job_revision_differs_from_selection")
    if not generation:
        issues.append("verified_decision_generation_missing")
    expected = allocation(propose_from_review(review))
    for name in expected:
        if policy.get(name) != expected[name]:
            issues.append(f"requested_package.{name}:expected={expected[name]}:actual={policy.get(name)}")
    if not verified_worker or verified_worker.get("generation") != generation:
        issues.append("verified_current_worker_missing")
    complete = not issues
    return dict(schema="equity_effective_policy_v2", requested=review["requested"],
                proposed=review["proposed"], separate_cap_proposal=review["separate_cap_proposal"],
                published_revision=published, selected_runtime_revision=selected, actual_job_revision=job,
                latest_decision_generation=generation, selected_policy=policy, complete=complete,
                unfinished=issues)


def propose_from_review(review: dict) -> dict:
    return {"account": {**review["requested"], **review["proposed"],
                        "research_risk_limits": review["separate_cap_proposal"]}}


EVIDENCE_ERRORS = (OSError, KeyError, ValueError, TypeError, AttributeError, RuntimeError,
                   OverflowError, subprocess.SubprocessError)


def _pulse_time(job, current, issues):
    from runtime_heartbeat import aware, MAX_PULSE_AGE
    try:
        observed = aware(job.get("observed_at"))
    except EVIDENCE_ERRORS:
        issues.append("heartbeat_clock_invalid")
        return None
    if observed > current or current - observed > MAX_PULSE_AGE:
        issues.append("heartbeat_stale_or_future")
    return observed


def _current_worker(root, job, observed, proof, decision, selection, manifest, issues):
    """Rebuild the recorded success from the actual refresh, workflow and rendered mail."""
    import account_access
    import daily_common
    import decision_publication as publication
    import release_acceptance as release
    import runtime_heartbeat as pulse

    worker = job.get("worker")
    if not isinstance(worker, dict) or worker.get("status") != "passed":
        issues.append("worker_not_passed")
        return None
    if worker.get("generation") != proof["generation"]:
        issues.append("worker_generation_mismatch")
    version = decision.get("account_input_version")
    if version != proof["provenance"].get("account_input_version"):
        issues.append("account_provenance_mismatch")
    try:
        if pulse.aware(worker["completed_at"]) > observed:
            issues.append("worker_after_heartbeat")
        if sha256_file(root / pulse.REFRESH) != worker.get("refresh_sha256"):
            issues.append("refresh_digest_mismatch")
        # The passed worker packet attests exit success. Recheck every derived field.
        current = daily_common.now_et()
        rebuilt = pulse.worker_evidence(root, current=current, invoked_at=worker["started_at"], exit_code=0)
        if rebuilt != worker:
            issues.append("worker_refresh_evidence_mismatch")
        with account_access.publication_guard(root, version):
            if read_json(root / account_access.CHECKPOINT, {}).get("account_input_version") != version:
                issues.append("account_checkpoint_mismatch")
            if readiness(root) != manifest.get("admission"):
                issues.append("strategy_admission_changed")
            if publication.verify(root) != proof:
                issues.append("publication_changed")
            if read_json(root / HEARTBEAT) != job:
                issues.append("heartbeat_changed")
            if sha256_file(root / pulse.REFRESH) != rebuilt["refresh_sha256"]:
                issues.append("refresh_changed")
            if (release.selected(root) != selection or
                    release.git(root, "rev-parse", "HEAD").decode().strip() != selection["revision"]):
                issues.append("selection_changed")
            for path in (CONFIG, REGISTRY):
                if sha256_file(root / path) != manifest["bindings"][path]:
                    issues.append(f"binding_changed:{path}")
            end = daily_common.now_et()
            if observed != _pulse_time(job, end, issues) or end < current:
                issues.append("heartbeat_clock_changed")
            if rebuilt["source_session"] != daily_common.latest_published_market_session(end).isoformat():
                issues.append("worker_market_session_stale")
        return rebuilt if rebuilt == worker else None
    except EVIDENCE_ERRORS as error:
        issues.append(f"current_worker_account_or_workflow_unverified:{error}")
        return None


def _receipt(root: Path, published: str) -> dict:
    """Join selection, native log digests, installed jobs, heartbeat and generation."""
    import decision_publication as publication
    import release_acceptance as release

    root = root.resolve()
    published = release.revision_id(published)
    selection = release.selected(root)
    selected = selection["revision"]
    manifest = release.read_manifest(root, release.store_for(root), selected, selection["receipt"])
    release.verify_installed(manifest["bindings"])
    approved = json.loads(release.git(root, "show", f"{selected}:{CONFIG}"))
    policy = allocation(approved)
    issues = []
    if release.git(root, "rev-parse", "HEAD").decode().strip() != selected:
        issues.append("runtime_head_differs_from_selection")
    for path in (CONFIG, REGISTRY):
        if sha256_file(root / path) != manifest["bindings"][path]:
            issues.append(f"selected_binding_mismatch:{path}")
    adapters = readiness(root)
    if adapters.get("ready") is not True or adapters != manifest.get("admission"):
        issues.append("strategy_admission_mismatch")
    for name, row in adapters["adapters"].items():
        for error in row["errors"]:
            issues.append(f"{name}:{error}:{','.join(row['changed_policy_paths'])}")
    if load_active_config(root / CONFIG) != approved:
        issues.append("active_config_mismatch")
    private = read_json(root / ACCOUNT, {})
    for key, field in ACCOUNT_KEYS.items():
        source = approved["account"]
        expected = (source["research_risk_limits"] if key == "active_stock_hard_cap_pct" else source)[key]
        if private.get(field) != expected:
            issues.append(f"private.{field}:expected={expected}:actual={private.get(field)}")
    import daily_common
    import runtime_heartbeat as pulse
    try:
        job = read_json(root / HEARTBEAT, {})
        if not isinstance(job, dict):
            raise ValueError("object_required")
    except EVIDENCE_ERRORS as error:
        job = {}
        issues.append(f"heartbeat_invalid:{error}")
    observed = _pulse_time(job, daily_common.now_et(), issues)
    if job.get("revision") != selected:
        issues.append("heartbeat_revision_mismatch")
    if job.get("schema") != "equity_runtime_heartbeat_v1" or job.get("qualification") != selection["receipt"]:
        issues.append("job_qualification_unverified")
    if job.get("publication_and_account_current") is not True:
        issues.append("latest_job_publication_and_account_not_current")
    generation = generated = verified = actual = None
    try:
        proof = publication.verify(root)
        prov = proof["provenance"]
        generation = pulse.identifier(proof["generation"], 64)
        generated = pulse.aware(prov["generated_at"]).isoformat()
        release_id = prov["release"]
        if (proof["kind"] != "decision" or release_id.get("revision") != selected
                or release_id.get("supervisor_revision") != selected
                or release_id.get("basis") != "accepted_runtime"
                or release_id.get("acceptance_receipt_sha256") != selection["receipt"]):
            issues.append("generation_release_mismatch")
        path = root / publication.STORE / "generations" / proof["generation"] / Path(publication.DECISION).name
        decision = read_json(path)
        if decision.get("account_conflicts") != []:
            issues.append("current_account_conflict")
        if decision.get("generated_at") != prov["generated_at"]:
            issues.append("decision_clock_mismatch")
        verified = _current_worker(root, job, observed, proof, decision, selection, manifest, issues)
        if verified and verified.get("generation") == generation and "generation_release_mismatch" not in issues:
            actual = release_id["revision"]
        issues += mismatches(approved, decision, legacy="effective_policy" not in decision)
        if decision["capital_decision"]["source_bindings"].get(CONFIG) != manifest["bindings"][CONFIG]:
            issues.append("generation_config_binding_mismatch")
        if "effective_policy" not in decision:
            issues.append("legacy_decision_requires_recomposition")
        elif decision["effective_policy"] != decision_view(root, decision):
            issues.append("decision_policy_projection_mismatch")
    except EVIDENCE_ERRORS as error:
        issues.append(f"generation_unverified:{error}")
    result = reconcile(published=published, selected=selected, job=actual,
                       generation=generation, policy=policy, issues=issues, verified_worker=verified)
    floor = policy["core_minimum_pct"] if result["complete"] else None
    worker = job.get("worker")
    worker_id = worker.get("generation") if isinstance(worker, dict) else None
    try:
        worker_id = pulse.identifier(worker_id, 64)
    except ValueError:
        worker_id = None
    try:
        heartbeat_revision = pulse.identifier(job.get("revision"), 40)
    except ValueError:
        heartbeat_revision = None
    status = "unverified" if floor is None else f"{floor:g}%"
    result.update(config_sha256=manifest["bindings"][CONFIG], qualification_sha256=selection["receipt"],
                  heartbeat_revision=heartbeat_revision, worker_generation=worker_id,
                  latest_decision_at=generated, job_observed_at=observed.isoformat() if observed else None,
                  effective_floor_pct=floor,
                  summary=f"Combined SPY and QQQM floor {status}. " +
                  ("Migration complete." if result["complete"] else "Migration incomplete. See unfinished stages."))
    return result


def receipt(root: Path, published: str) -> dict:
    try:
        return _receipt(root, published)
    except EVIDENCE_ERRORS as error:
        review = allocation_review()
        return dict(schema="equity_effective_policy_v2", published_revision=published,
                    requested=review["requested"], proposed=review["proposed"],
                    separate_cap_proposal=review["separate_cap_proposal"],
                    selected_runtime_revision=None, heartbeat_revision=None, actual_job_revision=None,
                    latest_decision_generation=None, worker_generation=None, selected_policy=None,
                    config_sha256=None, qualification_sha256=None, latest_decision_at=None,
                    job_observed_at=None, effective_floor_pct=None, complete=False,
                    unfinished=[f"selection_or_policy_unverified:{error}"],
                    summary="Allocation and worker evidence could not be verified.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime", type=Path, required=True)
    parser.add_argument("--published-revision", required=True, help="Independently verified origin/main commit")
    args = parser.parse_args()
    print(json.dumps(receipt(args.runtime, args.published_revision), indent=2))
