"""Match each due exchange-session window to a delivery or retained assessment receipt."""

from __future__ import annotations

from collections import Counter
from datetime import date, datetime, time, timedelta
from pathlib import Path
import re

from daily_common import (
    ET,
    canonical_sha256,
    is_us_market_session_date,
    read_csv,
    read_json,
)
from delivery_schedule import synthesis_windows
from investment_plans import regular_close
from short_assessment import RECEIPTS_REL, SLOT_GRACE, STATE_REL


def _at(day, clock):
    return datetime.combine(day, time.fromisoformat(clock), ET)


def next_window(notifications, after, kind):
    """Next configured exchange-session time; no assertion that a run will succeed."""
    if kind == "short_review":
        clocks = notifications.get("short_assessment_slots_et", [])
    else:
        clocks = notifications.get(
            "eod_publication_retry_slots_et", []
        ) + notifications.get("afternoon_refresh_slots_et", [])
    local = after.astimezone(ET)
    for offset in range(15):
        day = local.date() + timedelta(days=offset)
        if not is_us_market_session_date(day):
            continue
        close = regular_close(day.isoformat())
        for clock in sorted(set(clocks)):
            moment = _at(day, clock)
            if moment > local and (kind != "short_review" or moment < close):
                return moment.isoformat()
    return None


def _brief_result(root, day, window, rows, state, cutoff):
    from delivery_assessments import ARCHIVE_REL, _archived_receipt_baseline

    slot = window["id"]
    wanted = {
        "delivery_mode=scheduled_brief",
        "scheduled_slot=" + slot,
        "delivery_purpose_v1=brief:" + str(day) + ":" + slot,
    }
    receipts, pending = [], []
    start, end = (
        _at(day, window["start"]),
        _at(day, window["end"]) + timedelta(minutes=1),
    )
    for row in rows:
        if not wanted <= set(row.get("reason", "").split(";")):
            continue
        try:
            stamped = datetime.fromisoformat(row["timestamp"])
            if stamped.tzinfo is None:
                raise ValueError("missing timezone")
        except (ValueError, TypeError, KeyError):
            return {
                "disposition": "unverified_delivery",
                "failed_dependency": "delivery_timestamp_invalid",
            }
        if stamped > cutoff:
            continue
        if row.get("email_sent") == "yes" and row["status"] == "sent":
            receipts.append(row)
        elif row["status"].endswith(("send_claimed", "delivery_unknown")):
            pending.append(row)
    if len(receipts) == 1:
        row = receipts[0]
        verified = _archived_receipt_baseline(row, root=root)["status"]
        if verified in ("verified", "status_only"):
            archive = read_json(root / ARCHIVE_REL / (row["decision_sha256"] + ".json"))
            marks = {
                m
                for m in row["reason"].split(";")
                if m.startswith("publication_status=")
            }
            expected = "verified_decision" if verified == "verified" else "status_only"
            if (
                archive.get("decision_fingerprint") == row["decision_fingerprint"]
                and archive.get("cycle_date") == str(day)
                and (not marks or marks == {"publication_status=" + expected})
                and start <= datetime.fromisoformat(row["timestamp"]) < end
            ):
                return {
                    "disposition": "reviewed_decision"
                    if verified == "verified"
                    else "status_only_notice",
                    "failed_dependency": archive.get("failure_reason")
                    if verified == "status_only"
                    else None,
                    "receipt_at": row["timestamp"],
                    "decision_sha256": row["decision_sha256"],
                    "receipt_sha256": canonical_sha256(row),
                }
        return {
            "disposition": "unverified_delivery",
            "failed_dependency": "archived_delivery_and_slot_receipt_do_not_agree",
        }
    if receipts:
        return {
            "disposition": "unverified_delivery",
            "failed_dependency": "multiple_terminal_receipts_for_one_slot",
        }
    if pending:
        return {
            "disposition": "delivery_unknown",
            "failed_dependency": "send_claim_has_no_verified_terminal_receipt",
        }
    if cutoff < end:
        return {"disposition": "awaiting_delivery", "failed_dependency": None}
    recorded = state.get("delivery_windows", {}).get(slot, {})
    recorded_reason = None
    try:
        if datetime.fromisoformat(recorded["decision_window_closed_at"]) <= cutoff:
            recorded_reason = recorded.get("decision_terminal_reason")
    except (KeyError, ValueError, TypeError):
        pass
    return {
        "disposition": "missing_delivery",
        "failed_dependency": recorded_reason
        or "no_confirmed_delivery_in_scheduled_window",
        "window_ended_at": end.isoformat(),
    }


def _publication_failure(root, transition_path, claim_id, cutoff):
    """Use the last claim-bound publication receipt available at this cutoff."""
    from short_publication import SCHEMA

    latest = None
    for path in transition_path.parent.glob("publication-*.json"):
        if not re.fullmatch("publication-[0-9a-f]{64}", path.stem):
            continue
        if path.absolute() != path.resolve():
            raise ValueError("short_publication_receipt_path_invalid")
        receipt = read_json(path)
        finished = datetime.fromisoformat(receipt["completed_at"])
        if finished > cutoff:
            continue
        digest = canonical_sha256(
            {k: v for k, v in receipt.items() if k != "receipt_sha256"}
        )
        if (
            receipt.get("schema_version") != SCHEMA
            or receipt.get("claim_id") != claim_id
            or path.name != "publication-" + digest + ".json"
            or receipt.get("receipt_sha256") != digest
            or receipt.get("email_sent") is not False
            or receipt.get("trade_placed") is not False
        ):
            raise ValueError("short_publication_receipt_mismatch")
        if latest is None or latest[0] < finished:
            latest = (finished, receipt, str(path.relative_to(root)))
    if latest and latest[1].get("outcome") == "failed":
        return {
            "failed_dependency": latest[1]["reason"],
            "publication_receipt_path": latest[2],
            "publication_failed_at": latest[1]["completed_at"],
        }
    return {}


def _research_allocation(root, row):
    """Historical workload only. Never infer yesterday's holdings from today's."""
    import csv
    import hashlib
    import io
    from portfolio_archive import ARCHIVE_RELATIVE
    from run_full_universe_market_data import APPROVED_CANDIDATE_TICKERS

    positions = "05_risk_and_positions/current_positions.local.csv"
    digest = row.get("context", {}).get("input_bindings", {}).get("account_market", {}).get(positions)
    held = None
    if isinstance(digest, str) and re.fullmatch("[0-9a-f]{64}", digest):
        for path in (root / ARCHIVE_RELATIVE / "current_positions.local.csv" / digest, root / positions):
            try:
                if path.resolve() != path.absolute():
                    continue
                data = path.read_bytes()
                if hashlib.sha256(data).hexdigest() == digest:
                    records = csv.DictReader(io.StringIO(data.decode("utf-8")))
                    if "ticker" in (records.fieldnames or []):
                        held = {r["ticker"] for r in records}
                        break
            except (OSError, ValueError, KeyError, csv.Error):
                continue
    counts = Counter()
    result = row["result"]
    for item in result.get("items", []):
        ticker = item["ticker"]
        role = ("portfolio" if ticker == "PORTFOLIO" else "unknown" if held is None else
                "held" if ticker in held else "seed_nonheld" if ticker in APPROVED_CANDIDATE_TICKERS
                else "outsider")
        counts[role] += 1
    progress = row.get("analytical_progress")
    return {"processed_items": dict(counts), "positions_sha256": digest if held is not None else None,
            "outcome": result.get("outcome"), "accepted_amendments": len(result.get("accepted_amendments", [])),
            "changed_judgments": len(progress["changed_judgments"]) if progress else None}


def _short_result(root, moment, close, row, cutoff):
    slot = moment.strftime("%Y-%m-%d/%H:%M")
    try:
        recorded_at = datetime.fromisoformat(row["recorded_at"]) if row else None
        if recorded_at and recorded_at.tzinfo is None:
            raise ValueError("short_transition_clock_unverified")
    except (ValueError, TypeError, KeyError) as exc:
        return {"disposition": "unverified_review", "failed_dependency": str(exc)}
    if recorded_at and recorded_at > cutoff:
        # The mutable slot pointer can have advanced past a historical cutoff.
        # Recover only earlier transitions from its own archived claim identity.
        try:
            claim = row["claim_id"]
            if not isinstance(claim, str) or not re.fullmatch("[0-9a-f]{32}", claim):
                raise ValueError("invalid_short_claim_identity")
            folder = root / RECEIPTS_REL / claim
            if folder.resolve() != folder.absolute():
                raise ValueError("short_claim_receipt_path_invalid")
            earlier = []
            for path in folder.glob("*.json"):
                if not re.fullmatch("[0-9a-f]{32}", path.stem):
                    continue
                if path.resolve() != path.absolute():
                    raise ValueError("short_transition_receipt_path_invalid")
                prior = read_json(path)
                stamp = datetime.fromisoformat(prior["recorded_at"])
                if (
                    stamp <= cutoff
                    and prior["slot_id"] == slot
                    and prior["claim_id"] == claim
                ):
                    earlier.append(
                        (stamp, {**prior, "receipt_path": str(path.relative_to(root))})
                    )
            if earlier:
                recorded_at, row = max(earlier, key=lambda item: item[0])
        except (KeyError, ValueError, TypeError, OSError) as exc:
            return {"disposition": "unverified_review", "failed_dependency": str(exc)}
    if not recorded_at or recorded_at > cutoff:
        end = min(moment + SLOT_GRACE, close)
        return {
            "disposition": "awaiting_review" if cutoff < end else "missing_review",
            "failed_dependency": None
            if cutoff < end
            else "no_retained_short_review_transition_by_cutoff",
            "window_ended_at": end.isoformat(),
        }
    try:
        ids = [row[k] for k in ("claim_id", "transition_id")]
        if not all(isinstance(x, str) and re.fullmatch("[0-9a-f]{32}", x) for x in ids):
            raise ValueError("invalid_short_transition_identity")
        relative = RECEIPTS_REL / ids[0] / (ids[1] + ".json")
        actual = root / relative
        if (
            row.get("receipt_path") != str(relative)
            or actual.absolute() != actual.resolve()
            or row.get("slot_id") != slot
            or read_json(actual)
            != {k: v for k, v in row.items() if k != "receipt_path"}
        ):
            raise ValueError("short_transition_receipt_mismatch")
        status = row["status"]
        if status == "completed":
            if (
                not isinstance(row.get("result"), dict)
                or row["result"].get("claim_id") != ids[0]
                or not datetime.fromisoformat(row["started_at"])
                <= datetime.fromisoformat(row["ended_at"])
                < datetime.fromisoformat(row["expires_at"])
            ):
                raise ValueError("short_completion_not_bound_to_its_claim")
        dispositions = {
            "completed": "completed_review",
            "expired": "expired_review",
            "missed": "missing_review",
            "claimed": "in_progress",
            "pending_refresh_lock": "awaiting_refresh_lock",
            "failed": "failed_review",
            "unchanged": "unchanged_review",
            "skipped": "skipped_review",
        }
        disposition = dispositions[status]
        if status == "claimed" and cutoff >= datetime.fromisoformat(row["expires_at"]):
            disposition = "expired_awaiting_terminal_receipt"
        failed = None
        publication = {}
        if disposition == "completed_review":
            publication["analyst_work"] = _research_allocation(root, row)
        if disposition not in ("completed_review", "unchanged_review"):
            publication = _publication_failure(root, actual, ids[0], cutoff)
            failed = row.get("publication_validation_error") or row.get("reason")
            if not failed and disposition == "expired_awaiting_terminal_receipt":
                failed = "claim_expired_without_terminal_receipt"
        return {
            "disposition": disposition,
            "failed_dependency": failed,
            "receipt_at": row["recorded_at"],
            "receipt_path": str(relative),
            "terminal_reason": row.get("reason"),
            "initial_publication_error": row.get("publication_validation_error"),
            **publication,
        }
    except (ValueError, TypeError, KeyError, OSError) as exc:
        return {"disposition": "unverified_review", "failed_dependency": str(exc)}


def slot_coverage(root: Path, cutoff, *, start=None):
    notes = read_json(
        root / "00_project_control/active_production_config.json", {}
    ).get("notifications", {})
    effective = notes.get("delivery_assessment_effective_from")
    if not effective or not notes.get("mandatory_daily_briefs"):
        return {"status": "unconfigured", "slots": [], "counts": {}}
    cutoff = cutoff.astimezone(ET)
    first = max(start or date.fromisoformat(effective), date.fromisoformat(effective))
    day = first
    by_day = {}
    for row in read_csv(
        root / "07_automation/email_delivery/daily_delivery_ledger.csv"
    ):
        by_day.setdefault(row.get("cycle_date"), []).append(row)
    scheduler = read_json(
        root / "00_project_control/run_logs/daily_scheduler_state.local.json", {}
    ).get("dates", {})
    shorts = read_json(root / STATE_REL, {}).get("slots", {})
    slots = []
    while day <= cutoff.date():
        if is_us_market_session_date(day):
            close = regular_close(str(day))
            for window in synthesis_windows(notes, day):
                moment = _at(day, window["start"])
                if moment <= cutoff:
                    observed = _brief_result(
                        root,
                        day,
                        window,
                        by_day.get(str(day), []),
                        scheduler.get(str(day), {}),
                        cutoff,
                    )
                    slots.append(
                        dict(
                            kind="mandatory_brief",
                            slot_id=str(day) + "/" + window["id"],
                            scheduled_at=moment.isoformat(),
                            **observed,
                        )
                    )
            for clock in notes.get("short_assessment_slots_et", []):
                moment = _at(day, clock)
                if moment < close and moment <= cutoff:
                    key = str(day) + "/" + clock
                    observed = _short_result(
                        root, moment, close, shorts.get(key), cutoff
                    )
                    slots.append(
                        dict(
                            kind="short_review",
                            slot_id=key,
                            scheduled_at=moment.isoformat(),
                            **observed,
                        )
                    )
        day += timedelta(days=1)
    for row in slots:
        if row["failed_dependency"]:
            kind = "short_review" if row["kind"] == "short_review" else "full_refresh"
            observed = datetime.fromisoformat(
                row.get("publication_failed_at")
                or row.get("receipt_at")
                or row.get("window_ended_at")
                or row["scheduled_at"]
            )
            row["next_recovery_kind"] = kind
            row["next_configured_recovery_at"] = next_window(notes, observed, kind)
    slots.sort(key=lambda row: (row["scheduled_at"], row["kind"]))
    work = [r["analyst_work"] for r in slots if "analyst_work" in r]
    processed = Counter()
    for receipt in work:
        processed.update(receipt["processed_items"])
    return {
        "status": "reviewed",
        "analyst_work": {"processed_items": dict(processed),
                         "accepted_amendments": sum(r["accepted_amendments"] for r in work),
                         "changed_judgments": sum(r["changed_judgments"] or 0 for r in work),
                         "unmeasured_claims": sum(r["changed_judgments"] is None for r in work)},
        "from": str(first),
        "through": cutoff.isoformat(),
        "slots": slots,
        "counts": dict(sorted(Counter(r["disposition"] for r in slots).items())),
        "next_full_refresh_at": next_window(notes, cutoff, "full_refresh"),
        "next_short_review_at": next_window(notes, cutoff, "short_review"),
    }


def render_coverage(report):
    if not report or report["status"] != "reviewed":
        return []
    lines = [
        "",
        "## Scheduled decision and short-review coverage",
        "",
        "Due exchange-session slots from "
        + report["from"]
        + " through "
        + report["through"]
        + ". "
        + ", ".join(
            k.replace("_", " ") + " " + str(v) for k, v in report["counts"].items()
        )
        + ".",
        "Next configured full refresh "
        + str(report["next_full_refresh_at"])
        + ". Next configured short review "
        + str(report["next_short_review_at"])
        + ".",
        "The JSON report retains the receipt and disposition for each due slot. Recent slots follow.",
        "",
        "| Scheduled ET | Window | Disposition | Failed dependency | Next configured recovery ET |",
        "|---|---|---|---|---|",
    ]
    if work := report.get("analyst_work"):
        counts = work["processed_items"]
        lines[4:4] = [
            f"Completed short claims covered {counts.get('held', 0)} held items, "
            f"{counts.get('outsider', 0)} outside the seed, {counts.get('seed_nonheld', 0)} unheld seed items, "
            f"{counts.get('portfolio', 0)} portfolio items and {counts.get('unknown', 0)} with unknown ownership.",
            f"Accepted amendments totaled {work['accepted_amendments']}. "
            f"Verified structured judgment changes totaled {work['changed_judgments']}. "
            f"{work['unmeasured_claims']} older claims lack this progress measure."
        ]
    for row in report["slots"][-14:]:
        cells = [
            row["scheduled_at"],
            row["slot_id"].split("/")[-1] + " " + row["kind"],
            row["disposition"],
            row.get("failed_dependency") or "—",
            row.get("next_configured_recovery_at") or "—",
        ]
        lines.append(
            "| " + " | ".join(str(c).replace("|", "\\|") for c in cells) + " |"
        )
    return lines
