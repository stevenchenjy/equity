"""Redacted local evidence for the existing external monitor and its read-only handoff."""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from datetime import date, datetime, time, timedelta
from pathlib import Path

from daily_common import ET, atomic_write_json, latest_published_market_session, read_json, sha256_file
from release_acceptance import git, selected

HEARTBEAT = Path("00_project_control/run_logs/runtime_heartbeat.local.json")
REFRESH = Path("00_project_control/run_logs/daily_refresh_state.local.json")
ALERT = Path("00_project_control/run_logs/automation_alert.local.json")
SCHEMA = "equity_runtime_heartbeat_v1"
# Two existing 900-second launchd polls. Worker and analyst clocks never renew here.
MAX_PULSE_AGE = timedelta(minutes=30)


def aware(value):
    stamp = value if isinstance(value, datetime) else datetime.fromisoformat(value)
    if stamp.tzinfo is None:
        raise ValueError("heartbeat_aware_timestamp_required")
    return stamp.astimezone(ET)


def identifier(value, length):
    if not isinstance(value, str) or not re.fullmatch(r"[a-f0-9]{%d}" % length, value):
        raise ValueError("invalid_heartbeat_identity")
    return value


def short_schedule(current):
    from short_assessment import SLOTS, SLOT_GRACE, market_session
    session = market_session(current)
    if session["reason"] == "exchange_calendar_unverified":
        raise ValueError("heartbeat_calendar_unverified")
    close = aware(session["close_at"]) if session["close_at"] else None
    expected = {}
    for clock in SLOTS:
        start = datetime.combine(current.date(), time.fromisoformat(clock), ET)
        if close and start < close:
            if current < start:
                status = "future"
            elif current < min(start + SLOT_GRACE, close):
                status = "due"
            else:
                status = "missing"
            expected[clock] = status
    return expected


def short_work(root, current):
    from short_assessment import RECEIPTS_REL, STATE_REL
    from run_daily_refresh_scheduler import ROUTINE_REFRESH_SLOTS
    state = read_json(root / STATE_REL, {"slots": {}})
    expected = short_schedule(current)
    completed = []
    missed = 0
    for slot, row in state["slots"].items():
        status = row["status"]
        day, clock = slot.split("/")
        if status == "missed":
            missed += 1
        if status == "completed":
            # The mutable index also contains claims, expiries and collector
            # wakes. Admit only a completed, separately retained analyst result.
            claim = identifier(row["claim_id"], 32)
            transition = identifier(row["transition_id"], 32)
            path = RECEIPTS_REL / claim / f"{transition}.json"
            ended = aware(row["ended_at"])
            if (row.get("slot_id") != slot or row.get("receipt_path") != str(path)
                    or not isinstance(row.get("result"), dict) or row["result"].get("claim_id") != claim
                    or not aware(row["started_at"]) <= ended < aware(row["expires_at"]) or ended > current):
                raise ValueError("invalid_analyst_completion")
            # Only read immutable receipts which could be the latest proof.
            completed.append((ended, path, row))
        if day == current.date().isoformat() and clock in expected:
            if status not in ("claimed", "missed", "expired", "completed", "unchanged", "skipped"):
                expected[clock] = "unverified"
            else:
                expected[clock] = status
    latest = None
    if completed:
        ended, path, row = max(completed, key=lambda item: item[0])
        actual = root / path
        if (actual.resolve() != actual.absolute() or read_json(actual) != {
                key: value for key, value in row.items() if key != "receipt_path"}):
            raise ValueError("analyst_completion_receipt_mismatch")
        latest = ended.isoformat()
    return {"short_slots_today": expected, "historical_missed_short_slots": missed,
            "latest_verified_short_analyst_at": latest, "full_review_slots_et": list(ROUTINE_REFRESH_SLOTS)}


def _release(root, executing):
    selection = selected(root)
    revision = identifier(executing, 40)
    if selection["revision"] != revision or git(root, "rev-parse", "HEAD").decode().strip() != revision:
        raise ValueError("heartbeat_execution_release_mismatch")
    return revision, identifier(selection["receipt"], 64)


def publication(root, current, *, validate_workflow):
    from account_access import publication_guard
    from decision_publication import DECISION, snapshot_paths, verify
    from short_assessment import _validated_publication

    accepted = verify(root)
    if accepted["kind"] != "decision":
        raise ValueError("heartbeat_decision_required")
    if validate_workflow:
        decision = _validated_publication(root, current)
    else:
        decision = read_json(snapshot_paths(root, [DECISION])[DECISION])
    if (decision["market_gate"]["passed"] is not True or decision.get("account_conflicts") != []
            or decision.get("automatic_action_allowed") is not False):
        raise ValueError("heartbeat_publication_unreconciled")
    version = identifier(decision["account_input_version"], 64)
    with publication_guard(root, version):
        if verify(root) != accepted:
            raise ValueError("heartbeat_publication_changed")
    source_session = date.fromisoformat(decision["market_gate"]["expected_market_session"]).isoformat()
    return identifier(accepted["generation"], 64), aware(decision["generated_at"]), source_session


def worker_evidence(root, *, current, invoked_at, exit_code):
    if exit_code != 0:
        return {"status": "failed", "started_at": aware(invoked_at).isoformat(), "observed_at": current.isoformat()}
    state_file = root / REFRESH
    checksum = sha256_file(state_file)
    state = read_json(state_file)
    started, finished = aware(state["started_at"]), aware(state["completed_at"])
    if (state.get("outcome") != "passed" or state.get("account_publication_current") is not True
            or state.get("decision_created") is not True or state.get("hard_failures") != []
            or state.get("soft_failures") != [] or state.get("email_attempted") is not False
            or not aware(invoked_at) <= started <= finished <= current):
        raise ValueError("heartbeat_refresh_not_verified")
    generation, generated, source_session = publication(root, current, validate_workflow=True)
    if (not started <= generated <= finished or state["expected_market_session"] != source_session
            or source_session != latest_published_market_session(current).isoformat()
            or sha256_file(state_file) != checksum):
        raise ValueError("heartbeat_publication_not_bound_to_refresh")
    return {"status": "passed", "started_at": started.isoformat(), "completed_at": finished.isoformat(),
            "source_session": source_session, "generation": generation, "refresh_sha256": checksum}


def retained_worker(prior, revision, receipt):
    if prior.get("revision") != revision or prior.get("qualification") != receipt:
        return None
    worker = prior.get("worker")
    if worker is None:
        return None
    started = aware(worker["started_at"]).isoformat()
    if worker["status"] == "failed":
        return {"status": "failed", "started_at": started, "observed_at": aware(worker["observed_at"]).isoformat()}
    if worker["status"] != "passed":
        raise ValueError("invalid_worker_status")
    return {"status": "passed", "started_at": started, "completed_at": aware(worker["completed_at"]).isoformat(),
            "source_session": date.fromisoformat(worker["source_session"]).isoformat(),
            "generation": identifier(worker["generation"], 64), "refresh_sha256": identifier(worker["refresh_sha256"], 64)}


def observe(root, *, current, executing, invoked_at=None, exit_code=None):
    from daily_common import automation_incidents

    current = aware(current)
    root = root.resolve()
    revision, receipt = _release(root, executing)
    incidents = automation_incidents(read_json(root / ALERT, {}))
    work = short_work(root, current)
    if invoked_at is not None:
        worker = worker_evidence(root, current=current, invoked_at=invoked_at, exit_code=exit_code)
    else:
        prior = read_json(root / HEARTBEAT, {})
        worker = retained_worker(prior, revision, receipt)
    valid = False
    if worker and worker["status"] == "passed":
        if invoked_at is not None:
            valid = True
        elif (sha256_file(root / REFRESH) == worker["refresh_sha256"]
              and publication(root, current, validate_workflow=False)[0] == worker["generation"]):
            valid = True
    return {"schema": SCHEMA, "observed_at": current.isoformat(), "revision": revision,
            "qualification": receipt, "worker": worker, "publication_and_account_current": valid,
            "open_incidents": sum(row["active"] for row in incidents.values()), "work": work}


def record(root, *, current, executing, invoked_at=None, exit_code=None):
    """Called under the existing scheduler lock. Observation cannot invoke other work."""
    if executing is None:
        return
    current = aware(current)
    try:
        packet = observe(root, current=current, executing=executing, invoked_at=invoked_at, exit_code=exit_code)
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, AttributeError, ImportError, subprocess.SubprocessError):
        packet = {"schema": SCHEMA, "observed_at": current.isoformat(), "status": "evidence_unverified"}
    try:
        atomic_write_json(root / HEARTBEAT, packet)
    except OSError:
        # The last successfully written pulse expires at the observer.
        print("runtime_heartbeat=write_failed", flush=True)


def record_bounded(root, *, timeout, executing=None, invoked_at=None, exit_code=None):
    """Keep extra validation within the existing full-worker or poll time budget."""
    from run_runtime_scheduler import PRODUCTION_RUNTIME_ROOT
    revision = executing or os.environ.get("PHASE5R_RUNTIME_COMMIT")
    if not revision or root.resolve() != PRODUCTION_RUNTIME_ROOT.resolve():
        return
    stamp = datetime.now(ET)
    args = [sys.executable, str(Path(__file__).resolve()), "--local-poll"]
    if invoked_at is not None:
        args.extend(["--invoked-at", invoked_at, "--exit-code", str(exit_code)])
    try:
        env = {k: os.environ[k] for k in ("PATH", "HOME", "TMPDIR", "LANG") if k in os.environ}
        env["PHASE5R_RUNTIME_COMMIT"] = revision
        if timeout <= 0:
            raise subprocess.TimeoutExpired(args, 0)
        # A successful full worker revalidates the typed workflow and both rendered bodies.
        # Its caller supplies the time left on the original supervisor deadline.
        ceiling = 60 if invoked_at is not None and exit_code == 0 else 12
        subprocess.run(args, cwd=root, env=env, timeout=min(ceiling, timeout), check=True, capture_output=True)
    except (OSError, subprocess.SubprocessError):
        try:
            atomic_write_json(root / HEARTBEAT, {"schema": SCHEMA, "observed_at": stamp.isoformat(),
                                                "status": "evidence_unverified"})
        except OSError:
            print("runtime_heartbeat=write_failed", flush=True)


def handoff(packet, *, current, expected_release, fallback_since, reconciled_generation):
    """Consume an authenticated packet from the existing monitor's trusted channel."""
    reason = "evidence_unverified"
    try:
        current, since = aware(current), aware(fallback_since)
        expected_release = identifier(expected_release, 40)
        observed = aware(packet["observed_at"])
        if packet["schema"] != SCHEMA or not since <= current:
            raise ValueError
        if not timedelta(0) <= current - observed <= MAX_PULSE_AGE:
            reason = "heartbeat_stale_or_future"
        elif packet.get("revision") != expected_release:
            reason = "release_unverified"
        elif packet.get("publication_and_account_current") is not True:
            reason = "publication_or_account_unverified"
        else:
            worker = packet["worker"]
            analyst_at = packet["work"]["latest_verified_short_analyst_at"]
            slots = packet["work"]["short_slots_today"]
            if set(slots) != set(short_schedule(observed)):
                raise ValueError("heartbeat_schedule_mismatch")
            # Closed-market and pre-open wakes do not manufacture an analyst obligation.
            # The existing protocol admits an unchanged slot without a new analysis.
            due = [datetime.combine(observed.date(), time.fromisoformat(clock), ET)
                   for clock, status in slots.items() if status not in ("future", "unchanged", "skipped")]
            required_after = max((stamp for stamp in due if since <= stamp <= observed), default=None)
            if (worker["status"] != "passed" or not since <= aware(worker["started_at"])
                    <= aware(worker["completed_at"]) <= observed or
                    worker["source_session"] != latest_published_market_session(current).isoformat()):
                reason = "fresh_post_outage_refresh_required"
            elif type(packet["open_incidents"]) is not int or packet["open_incidents"] != 0:
                reason = "unresolved_operational_incidents"
            elif required_after and (analyst_at is None or not required_after <= aware(analyst_at) <= observed):
                reason = "post_outage_analyst_receipt_required"
            elif identifier(worker["generation"], 64) != reconciled_generation:
                reason = "external_reconciliation_required"
            else:
                reason = "verified_for_existing_monitor"
    except (KeyError, ValueError, TypeError, AttributeError):
        reason = "evidence_unverified"
    return {"handoff_ready": reason == "verified_for_existing_monitor", "reason": reason,
            "notification_authorized": False, "execution_authorized": False}


def main():
    if "--local-poll" in sys.argv[1:]:
        parser = argparse.ArgumentParser(description="Internal observation under the parent scheduler lock")
        parser.add_argument("--local-poll", action="store_true")
        parser.add_argument("--invoked-at")
        parser.add_argument("--exit-code", type=int)
        args = parser.parse_args()
        from daily_common import ROOT
        from run_runtime_scheduler import PRODUCTION_RUNTIME_ROOT
        if ROOT.resolve() != PRODUCTION_RUNTIME_ROOT.resolve():
            return 1
        record(ROOT, current=datetime.now(ET), executing=os.environ.get("PHASE5R_RUNTIME_COMMIT"),
               invoked_at=args.invoked_at, exit_code=args.exit_code)
        return 0
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--received", required=True, type=Path, help="Heartbeat from the trusted sender")
    parser.add_argument("--expected-release", required=True)
    parser.add_argument("--fallback-since", required=True)
    parser.add_argument("--reconciled-generation")
    args = parser.parse_args()
    try:
        packet = read_json(args.received)
    except (OSError, ValueError):
        packet = {}
    result = handoff(packet, current=datetime.now(ET), expected_release=args.expected_release,
                     fallback_since=args.fallback_since, reconciled_generation=args.reconciled_generation)
    print(json.dumps(result, sort_keys=True))
    return 0 if result["handoff_ready"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
