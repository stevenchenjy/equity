#!/usr/bin/env python3
"""Send one meaningful update per owner-attention window, with durable dedupe."""

from __future__ import annotations

from equity_naming import brand_name, subject_prefix

import argparse
from copy import deepcopy
import hashlib
import json
import os
import re
import smtplib
import ssl
import stat
from datetime import date, datetime
from email.message import EmailMessage
from email.utils import formataddr
from typing import Any, Callable

from active_config import load_active_config
from email_brief import EMAIL_BRIEF_VERSION, build_email_view, email_subject, render_email
from delivery_continuity import covered_by_last_delivery, delivery_meaning_key, delivery_notification_comparison
from delivery_archive import archive_validated_delivery
from delivery_schedule import (active_delivery_window, assessment_delivery_enabled,
                               intraday_alert_window_open, risk_review_alert_window)
from validation_cache import file_hash_validation
from research_opportunities import report_proof_scope
from daily_common import (
    ROOT,
    DAILY_BRIEF_HTML_PATH,
    DAILY_BRIEF_TEXT_PATH,
    DAILY_DECISION_JSON_PATH,
    DAILY_DELIVERY_LEDGER_PATH,
    DAILY_DELIVERY_LOCK_PATH,
    EMAIL_CONFIG_PATH,
    ExclusiveFileLock,
    append_csv_durable,
    canonical_sha256,
    cycle_date,
    delivery_guard,
    iso_now,
    is_us_market_session_date,
    last_completed_market_session,
    latest_published_market_session,
    log_daily_run,
    notification_delivery_policy,
    recommendation_notification_fingerprint,
    LEGACY_NOTIFICATION_MODE,
    WATCH_ACTION_NOTIFICATION_MODE,
    now_et,
    read_csv,
    read_json,
    sha256_file,
    weekly_summary_due_for_published_session,
)


BLOCKING_DELIVERY_STATUSES = {"send_claimed", "sent", "delivery_unknown"}
CORRECTION_DELIVERY_STATUSES = {
    "correction_send_claimed",
    "correction_sent",
    "correction_delivery_unknown",
}
OWNER_REVIEW_DELIVERY_STATUSES = {
    "owner_review_send_claimed",
    "owner_review_sent",
    "owner_review_delivery_unknown",
}
REQUIRED_CONFIG_KEYS = {
    "smtp_host",
    "smtp_port",
    "smtp_username",
    "smtp_app_password",
    "recipient_email",
    "sender_name",
}
LEDGER_FIELDS = [
    "timestamp",
    "cycle_date",
    "status",
    "reason",
    "decision_fingerprint",
    "decision_sha256",
    "brief_text_sha256",
    "brief_html_sha256",
    "message_count",
    "email_attempted",
    "email_sent",
    "smtp_config_read",
    "broker_connected",
    "broker_account_read",
    "order_code_created",
]


class ConfigError(ValueError):
    pass


def safe_header(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"{field}_invalid")
    if "\r" in value or "\n" in value:
        raise ConfigError(f"{field}_invalid")
    return value.strip()


def safe_email(value: Any, field: str) -> str:
    text = safe_header(value, field)
    if text.count("@") != 1 or text.startswith("@") or text.endswith("@") or " " in text:
        raise ConfigError(f"{field}_invalid")
    return text


def load_config() -> dict[str, Any]:
    """Open SMTP configuration only after eligibility and dedupe gates pass."""
    if not hasattr(os, "O_NOFOLLOW"):
        raise ConfigError("smtp_config_secure_open_unavailable")
    descriptor = -1
    try:
        descriptor = os.open(
            EMAIL_CONFIG_PATH,
            os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0),
        )
        metadata = os.fstat(descriptor)
        if (
            not stat.S_ISREG(metadata.st_mode)
            or metadata.st_nlink != 1
            or metadata.st_uid != os.getuid()
            or metadata.st_mode & 0o077
        ):
            raise ConfigError("smtp_config_permissions_invalid")
        with os.fdopen(descriptor, "r", encoding="utf-8") as handle:
            descriptor = -1
            config = json.load(handle)
    except FileNotFoundError as exc:
        raise ConfigError("smtp_config_missing") from exc
    except ConfigError:
        raise
    except (OSError, json.JSONDecodeError) as exc:
        raise ConfigError("smtp_config_unreadable") from exc
    finally:
        if descriptor >= 0:
            os.close(descriptor)
    if not isinstance(config, dict) or REQUIRED_CONFIG_KEYS - set(config):
        raise ConfigError("smtp_config_fields_missing")
    if config.get("smtp_host") != "smtp.gmail.com" or config.get("smtp_port") != 587:
        raise ConfigError("smtp_endpoint_not_allowed")
    config["smtp_username"] = safe_email(config["smtp_username"], "smtp_username")
    config["recipient_email"] = safe_email(config["recipient_email"], "recipient_email")
    config["sender_name"] = safe_header(config["sender_name"], "sender_name")
    config["smtp_app_password"] = safe_header(
        config["smtp_app_password"], "smtp_app_password"
    )
    return config


def cycle_is_blocked(
    rows: list[dict[str, str]], target_cycle: str
) -> tuple[bool, str]:
    statuses = {
        row.get("status", "").strip()
        for row in rows
        if row.get("cycle_date", "").strip() == target_cycle
    }
    blocked = sorted(statuses & BLOCKING_DELIVERY_STATUSES)
    return (bool(blocked), blocked[0] if blocked else "")


def _current_cycle_receipts(rows: list[dict[str, str]], target_cycle: str) -> list[dict[str, str]]:
    selected = []
    for row in rows:
        actual_date = ""
        try:
            stamp = datetime.fromisoformat(row.get("timestamp", "").replace("Z", "+00:00"))
            if stamp.tzinfo is not None:
                actual_date = stamp.astimezone(now_et().tzinfo).date().isoformat()
        except (ValueError, TypeError):
            pass
        if row.get("cycle_date", "").strip() == target_cycle or actual_date == target_cycle:
            selected.append(row)
    return selected


def _attempt_identity(row: dict[str, str]) -> tuple[str, ...] | None:
    digests = tuple(row.get(key, "") for key in (
        "decision_sha256", "brief_text_sha256", "brief_html_sha256"))
    if any(re.fullmatch(r"[0-9a-f]{64}", value) is None for value in digests):
        return None
    # An owner's separate explicit request can share identical contents.
    scope = tuple(part for part in row.get("reason", "").split(";")
                  if part.startswith(("scheduled_slot=", "owner_request_sha256=", "delivery_purpose_v1=")))
    prefix = row.get("status", "").removesuffix("send_claimed").removesuffix("sent")
    return (prefix, *digests, *scope)


def unresolved_delivery_is_blocked(rows: list[dict[str, str]], target_cycle: str) -> tuple[bool, str]:
    """Every ordinary purpose shares unresolved-claim and SMTP-unknown fences."""
    cycle_rows = _current_cycle_receipts(rows, target_cycle)
    if any(row.get("status", "").endswith("delivery_unknown") for row in cycle_rows):
        return True, "delivery_unknown"
    for index, row in enumerate(cycle_rows):
        if not row.get("status", "").endswith("send_claimed"):
            continue
        identity = _attempt_identity(row)
        resolved = identity is not None and any(
            later.get("status", "").endswith("sent") and _attempt_identity(later) == identity
            for later in cycle_rows[index + 1:])
        if not resolved:
            return True, "send_claimed"
    return False, ""


def scheduled_window_is_blocked(rows: list[dict[str, str]], target_cycle: str,
                                slot: str) -> tuple[bool, str]:
    """New slots do not erase unknown sends or reinterpret historical receipts."""
    blocked, reason = unresolved_delivery_is_blocked(rows, target_cycle)
    if blocked:
        return blocked, reason
    cycle_rows = _current_cycle_receipts(rows, target_cycle)
    for row in cycle_rows:
        if row.get("status", "").strip() != "sent":
            continue
        slots = [part.removeprefix("scheduled_slot=") for part in row.get("reason", "").split(";")
                 if part.startswith("scheduled_slot=")]
        # Old unscoped successful sends retain their original full-day fence.
        if len(slots) != 1 or slots[0] not in {"morning", "afternoon"} or slots[0] == slot:
            return True, "sent"
    return False, ""


def delivery_policy(
    *,
    is_weekend: bool,
    material_event: bool,
    decision_changed: bool,
    account_conflict: bool,
    weekly_summary_due: bool = False,
    fundamental_weakening: bool = False,
    first_material_baseline: bool = False,
    regular_delivery_mode: str = LEGACY_NOTIFICATION_MODE,
    notification_changed: bool = False,
) -> tuple[bool, str]:
    return notification_delivery_policy(
        is_weekend=is_weekend,
        weekly_summary_due=weekly_summary_due,
        material_event=material_event,
        decision_changed=decision_changed,
        account_conflict=account_conflict,
        fundamental_weakening=fundamental_weakening,
        first_material_baseline=first_material_baseline,
        regular_delivery_mode=regular_delivery_mode,
        notification_changed=notification_changed,
    )


def validate_owner_review(decision: dict[str, Any], request_id: str) -> None:
    """Bind one real owner request to a recent, explicitly dated review."""
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{7,127}", request_id):
        raise ValueError("owner_review_request_id_invalid")
    review = decision.get("owner_requested_research")
    if (not isinstance(review, dict)
            or review.get("mode") != "explicit_one_off_research"
            or review.get("request_id") != request_id
            or not decision.get("decision_fingerprint")
            or review.get("decision_fingerprint") != decision["decision_fingerprint"]):
        raise ValueError("owner_review_request_mismatch")
    try:
        reviewed_at = datetime.fromisoformat(str(review["reviewed_at"]).replace("Z", "+00:00"))
        market_as_of = date.fromisoformat(str(review["market_as_of"]))
    except (KeyError, ValueError, TypeError) as exc:
        raise ValueError("owner_review_timestamp_invalid") from exc
    current = now_et()
    if reviewed_at.tzinfo is None:
        raise ValueError("owner_review_timestamp_invalid")
    age_seconds = (current - reviewed_at).total_seconds()
    if (reviewed_at.astimezone(current.tzinfo).date() != current.date()
            or not 0 <= age_seconds <= 6 * 60 * 60):
        raise ValueError("owner_review_not_recent")
    if (not is_us_market_session_date(market_as_of)
            or not latest_published_market_session(current) <= market_as_of <= last_completed_market_session(current)):
        raise ValueError("owner_review_market_date_out_of_range")
    # Owner delivery cannot fall back to unbound legacy text/HTML artifacts.
    if decision.get("email_brief_version") != EMAIL_BRIEF_VERSION:
        raise ValueError("owner_review_requires_bound_brief")


def _publication_files():
    from decision_publication import DECISION, TEXT, HTML, snapshot_paths
    explicit = (DAILY_DECISION_JSON_PATH, DAILY_BRIEF_TEXT_PATH, DAILY_BRIEF_HTML_PATH)
    names = (DECISION, TEXT, HTML)
    if explicit != tuple(ROOT / name for name in names):
        return explicit  # Callers may inject explicit offline artifact paths.
    pinned = snapshot_paths(ROOT, names)
    return tuple(pinned[name] for name in names)


@file_hash_validation()
def validate_decision(
    *, correction: bool = False, owner_review_request_id: str | None = None,
    snapshot_hashes: dict[str, str] | None = None,
    snapshot_briefs: dict[str, str] | None = None,
    snapshot_bytes: dict[str, bytes] | None = None,
) -> dict[str, Any]:
    # Retain exactly the bytes parsed for every delivery mode. A concurrent
    # producer may replace the canonical files after this validation returns.
    decision_path, text_path, html_path = _publication_files()
    decision_bytes = decision_path.read_bytes()
    decision = json.loads(decision_bytes)
    decision_cycle_text = str(decision.get("cycle_date", ""))
    try:
        decision_cycle = date.fromisoformat(decision_cycle_text)
    except ValueError as exc:
        raise ValueError("decision_cycle_invalid") from exc
    current = now_et()
    if correction or owner_review_request_id is not None:
        correction_age_days = (current.date() - decision_cycle).days
        if correction_age_days not in {0, 1}:
            raise ValueError("correction_cycle_out_of_range")
        try:
            validation_current = datetime.fromisoformat(str(decision["generated_at"]))
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError("decision_generated_at_invalid") from exc
        if validation_current.date() != decision_cycle:
            raise ValueError("decision_generated_at_cycle_mismatch")
        if owner_review_request_id is not None:
            if validation_current.tzinfo is None or validation_current > current:
                raise ValueError("decision_generated_at_invalid")
            validate_owner_review(decision, owner_review_request_id)
    else:
        if decision_cycle_text != cycle_date():
            raise ValueError("decision_cycle_mismatch")
        validation_current = current
    if decision.get("automatic_action_allowed") is not False:
        raise ValueError("automatic_action_boundary_invalid")
    list_fields = (
        "material_events",
        "account_conflicts",
        "eligible_action_review_candidates",
        "eligible_new_position_review_candidates",
    )
    if any(not isinstance(decision.get(field), list) for field in list_fields):
        raise ValueError("decision_notification_inputs_invalid")
    fundamental_gate = decision.get("fundamental_gate")
    market_gate = decision.get("market_gate")
    evaluation = decision.get("notification_policy_evaluation")
    if (
        not isinstance(fundamental_gate, dict)
        or not isinstance(market_gate, dict)
        or not isinstance(evaluation, dict)
    ):
        raise ValueError("decision_notification_inputs_invalid")
    weakening_tickers = fundamental_gate.get("weakening_tickers")
    if not isinstance(weakening_tickers, list):
        raise ValueError("decision_notification_inputs_invalid")
    prior_decision_present = evaluation.get("prior_decision_present")
    if type(prior_decision_present) is not bool:
        raise ValueError("decision_notification_inputs_invalid")
    base_trigger = bool(
        decision["eligible_action_review_candidates"]
        or decision["eligible_new_position_review_candidates"]
        or decision["account_conflicts"]
        or decision["material_events"]
        or weakening_tickers
    )
    first_material_baseline = bool(not prior_decision_present and base_trigger)
    try:
        published_session = date.fromisoformat(
            str(market_gate["expected_market_session"])
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("decision_notification_inputs_invalid") from exc
    expected_evaluation = {
        "is_weekend": validation_current.weekday() >= 5,
        "weekly_summary_due": weekly_summary_due_for_published_session(
            validation_current,
            published_session,
        ),
        "prior_decision_present": prior_decision_present,
        "first_material_baseline": first_material_baseline,
        "long_term_fundamental_weakening": bool(weakening_tickers),
        "scheduler_time_gate_applied": False,
    }
    if evaluation != expected_evaluation:
        raise ValueError("decision_notification_evaluation_mismatch")
    config = load_active_config()
    expected_notification_policy = {
        "event_driven": config["notifications"]["event_driven"],
        "weekly_summary_weekday": config["notifications"][
            "weekly_summary_weekday"
        ],
        "unchanged_daily_email": config["notifications"][
            "unchanged_daily_email"
        ],
    }
    stored_policy = decision.get("notification_policy")
    if not isinstance(stored_policy, dict):
        raise ValueError("decision_notification_policy_mismatch")
    stored_mode = stored_policy.get("regular_delivery_mode", LEGACY_NOTIFICATION_MODE)
    active_mode = config["notifications"].get("regular_delivery_mode", LEGACY_NOTIFICATION_MODE)
    if "regular_delivery_mode" in stored_policy:
        expected_notification_policy["regular_delivery_mode"] = stored_mode
    if stored_policy != expected_notification_policy or stored_mode not in {LEGACY_NOTIFICATION_MODE, WATCH_ACTION_NOTIFICATION_MODE}:
        raise ValueError("decision_notification_policy_mismatch")
    # Explicit historical research retains the policy truth of its original
    # artifact. Ordinary delivery must follow the active configured cadence.
    if not correction and owner_review_request_id is None and stored_mode != active_mode:
        raise ValueError("decision_notification_mode_requires_refresh")
    notification_changed = False
    if stored_mode == WATCH_ACTION_NOTIFICATION_MODE:
        comparison = decision.get("notification_change")
        if not isinstance(comparison, dict):
            raise ValueError("decision_notification_change_missing")
        prior = comparison.get("prior_fingerprint")
        if (not isinstance(prior, str)
                or (prior and re.fullmatch(r"[0-9a-f]{64}", prior) is None)
                or comparison.get("comparison_source") not in {"prior_state", "same_cycle_anchor", "prior_decision_migration", "initial_baseline", "last_delivery"}
                or type(comparison.get("changed")) is not bool):
            raise ValueError("decision_notification_change_invalid")
        if comparison.get("comparison_source") == "last_delivery":
            try:
                compared_at = datetime.fromisoformat(comparison["compared_at"])
                generated_at = datetime.fromisoformat(decision["generated_at"])
                if (compared_at.tzinfo is None or generated_at.tzinfo is None
                        or not generated_at <= compared_at <= current
                        or compared_at.date() != decision_cycle):
                    raise ValueError("invalid_delivery_comparison_timestamp")
            except (KeyError, TypeError, ValueError) as exc:
                raise ValueError("decision_notification_change_invalid") from exc
            expected_comparison = delivery_notification_comparison(
                decision, {}, rows=read_csv(DAILY_DELIVERY_LEDGER_PATH), current=compared_at,
                archive_dir=DAILY_DELIVERY_LEDGER_PATH.parent / "sent_decisions.local",
            )
            if comparison != expected_comparison:
                raise ValueError("decision_notification_change_mismatch")
            notification_changed = comparison["changed"]
        else:
            fingerprint = recommendation_notification_fingerprint(decision)
            notification_changed = bool(prior) and fingerprint != prior
            if comparison.get("fingerprint") != fingerprint or comparison["changed"] is not notification_changed:
                raise ValueError("decision_notification_change_mismatch")
    policy_send, policy_reason = delivery_policy(
        is_weekend=expected_evaluation["is_weekend"],
        weekly_summary_due=expected_evaluation["weekly_summary_due"],
        material_event=bool(decision["material_events"]),
        decision_changed=decision.get("decision_changed") is True,
        account_conflict=bool(decision["account_conflicts"]),
        fundamental_weakening=bool(weakening_tickers),
        first_material_baseline=first_material_baseline,
        regular_delivery_mode=stored_mode,
        notification_changed=notification_changed,
    )
    if decision.get("send_recommended") is not policy_send:
        raise ValueError("decision_delivery_policy_mismatch")
    if decision.get("send_reason") != policy_reason:
        raise ValueError("decision_delivery_reason_mismatch")
    boundaries = decision.get("boundaries", {})
    if any(
        boundaries.get(key) is not False
        for key in (
            "broker_connected",
            "broker_account_read",
            "order_code_created",
            "trade_placed",
        )
    ):
        raise ValueError("prohibited_action_boundary_invalid")
    if not text_path.exists() or not html_path.exists():
        raise ValueError("daily_brief_missing")
    text_bytes = text_path.read_bytes()
    html_bytes = html_path.read_bytes()
    brief_text, brief_html = text_bytes.decode("utf-8"), html_bytes.decode("utf-8")
    if not brief_text.strip():
        raise ValueError("daily_text_brief_empty")
    if not brief_html.strip():
        raise ValueError("daily_html_brief_empty")
    version = decision.get("email_brief_version")
    if (decision.get("decision_code") == "maintained_plan_review" or "plan_continuity" in decision) and decision.get("workflow_integrity") is None:
        raise ValueError("maintained_workflow_contract_missing")
    if decision.get("workflow_integrity") is not None:
        from workflow_integrity import validate_published_workflow
        # Historical notification-policy evaluation is allowed for corrections;
        # expiry, source freshness and current plans always use the real clock.
        validate_published_workflow(decision, root=ROOT, current=current)
    from delivery_followthrough import validate_followthrough
    validate_followthrough(decision, root=ROOT, current=current)
    if version is not None:
        if version != EMAIL_BRIEF_VERSION:
            raise ValueError("daily_brief_version_unsupported")
        _, expected_text, expected_html = render_email(decision)
        if brief_text != expected_text or brief_html != expected_html:
            raise ValueError("daily_brief_decision_mismatch")
    if snapshot_hashes is not None:
        snapshot_hashes.update({
            "decision_sha256": hashlib.sha256(decision_bytes).hexdigest(),
            "brief_text_sha256": hashlib.sha256(text_bytes).hexdigest(),
            "brief_html_sha256": hashlib.sha256(html_bytes).hexdigest(),
        })
    if snapshot_briefs is not None:
        snapshot_briefs.update(text=brief_text, html=brief_html)
    if snapshot_bytes is not None:
        snapshot_bytes.update(decision_sha256=decision_bytes,
            brief_text_sha256=text_bytes, brief_html_sha256=html_bytes)
    return decision


def build_message(
    config: dict[str, Any],
    decision: dict[str, Any],
    *,
    correction: bool = False,
    owner_review: bool = False,
    snapshot_briefs: dict[str, str] | None = None,
) -> EmailMessage:
    if decision.get("schema_version") == "equity_risk_review_delivery_v1":
        from delivery_assessments import render_risk_review_alert
        purpose_subject, body_text, body_html = render_risk_review_alert(decision)
        subject = safe_header(purpose_subject, "subject")
    elif decision.get("delivery_assessment") is not None:
        from delivery_assessments import render_intraday_alert
        purpose_subject, body_text, body_html = render_intraday_alert(decision)
        subject = safe_header(purpose_subject, "subject")
    elif decision.get("email_brief_version") == EMAIL_BRIEF_VERSION:
        subject = safe_header(
            email_subject(decision, correction=correction, owner_review=owner_review), "subject"
        )
    else:
        headline = safe_header(decision.get("headline"), "headline")
        prefix = subject_prefix(correction=correction, owner_review=owner_review)
        subject = safe_header(f"{prefix} {headline} — {decision['cycle_date']}", "subject")
    message = EmailMessage()
    message["Subject"] = subject
    # The public naming policy owns presentation; legacy SMTP sender_name is
    # retained for config compatibility, never used as the display authority.
    message["From"] = formataddr((safe_header(brand_name(), "display_brand"), config["smtp_username"]))
    message["To"] = config["recipient_email"]
    if decision.get("schema_version") == "equity_risk_review_delivery_v1":
        if snapshot_briefs is None or (body_text, body_html) != (snapshot_briefs["text"], snapshot_briefs["html"]):
            raise ValueError("risk_review_brief_snapshot_mismatch")
    elif decision.get("delivery_assessment") is not None:
        if snapshot_briefs is not None and (body_text != snapshot_briefs["text"] or body_html != snapshot_briefs["html"]):
            raise ValueError("intraday_brief_snapshot_mismatch")
    elif decision.get("email_brief_version") == EMAIL_BRIEF_VERSION:
        # All bound delivery modes render the validated in-memory decision.
        _, body_text, body_html = render_email(decision)
    elif snapshot_briefs is not None:
        body_text, body_html = snapshot_briefs["text"], snapshot_briefs["html"]
    else:
        _, text_path, html_path = _publication_files()
        body_text = text_path.read_text(encoding="utf-8")
        body_html = html_path.read_text(encoding="utf-8")
    message.set_content(body_text)
    message.add_alternative(body_html, subtype="html")
    secret = str(config["smtp_app_password"])
    if secret and secret.encode("utf-8") in message.as_bytes():
        raise RuntimeError("secret_in_message_blocked")
    return message


def append_delivery(
    *,
    status: str,
    reason: str,
    decision: dict[str, Any],
    email_attempted: str,
    email_sent: str,
    smtp_config_read: str,
    message_count: str,
    content_hashes: dict[str, str] | None = None,
) -> None:
    hashes = content_hashes
    if hashes is None:
        hashes = dict(zip(("decision_sha256", "brief_text_sha256", "brief_html_sha256"),
                          (sha256_file(path) for path in _publication_files()), strict=True))
    append_csv_durable(
        DAILY_DELIVERY_LEDGER_PATH,
        LEDGER_FIELDS,
        {
            "timestamp": iso_now(),
            "cycle_date": decision["cycle_date"],
            "status": status,
            "reason": reason,
            "decision_fingerprint": decision.get("decision_fingerprint", ""),
            "decision_sha256": hashes["decision_sha256"],
            "brief_text_sha256": hashes["brief_text_sha256"],
            "brief_html_sha256": hashes["brief_html_sha256"],
            "message_count": message_count,
            "email_attempted": email_attempted,
            "email_sent": email_sent,
            "smtp_config_read": smtp_config_read,
            "broker_connected": "no",
            "broker_account_read": "no",
            "order_code_created": "no",
        },
    )


def correction_eligibility(
    rows: list[dict[str, str]],
    target_cycle: str,
) -> tuple[bool, str]:
    cycle_rows = [
        row for row in rows if row.get("cycle_date", "").strip() == target_cycle
    ]
    sent_rows = [row for row in cycle_rows if row.get("status", "").strip() == "sent"]
    if not sent_rows:
        return False, "no_prior_sent_delivery"
    prior = sent_rows[-1]
    current_hashes = tuple(sha256_file(path) for path in _publication_files())
    if any(
        row.get("status", "").strip() in CORRECTION_DELIVERY_STATUSES
        and (
            row.get("decision_sha256", ""),
            row.get("brief_text_sha256", ""),
            row.get("brief_html_sha256", ""),
        ) == current_hashes
        for row in cycle_rows
    ):
        return False, "existing_identical_correction_delivery"
    prior_hashes = (
        prior.get("decision_sha256", ""),
        prior.get("brief_text_sha256", ""),
        prior.get("brief_html_sha256", ""),
    )
    if current_hashes == prior_hashes:
        return False, "correction_content_unchanged"
    return True, "explicit_changed_content_correction"


def owner_review_request_key(request_id: str) -> str:
    # Keep the append-only ledger's existing CSV schema intact.
    return "owner_request_sha256=" + hashlib.sha256(request_id.encode("utf-8")).hexdigest()


def owner_review_coverage_key(decision: dict[str, Any]) -> str:
    """Bind an owner review to its exact underlying canonical decision.

    Preserve all dates, gates, events, account/order facts and action content.
    Only the separately dated owner appendix is excluded. This deliberately
    favors a fresh review over suppression when any canonical content changes.
    The reason marker keeps the append-only delivery ledger schema unchanged.
    """
    canonical = {key: value for key, value in decision.items()
                 if key != "owner_requested_research"}
    return "owner_review_coverage_sha256=" + canonical_sha256({
        "schema_version": "owner_review_coverage_v1", "decision": canonical,
    })


def owner_review_eligibility(
    rows: list[dict[str, str]], request_id: str
) -> tuple[bool, str]:
    key = owner_review_request_key(request_id)
    if any(
        row.get("status", "").strip() in OWNER_REVIEW_DELIVERY_STATUSES
        and key in row.get("reason", "").split(";")
        for row in rows
    ):
        return False, "existing_owner_review_request"
    return True, "explicit_owner_review_request"


def routine_covered_by_owner_review(rows: list[dict[str, str]], decision: dict[str, Any]) -> bool:
    """Cover same-day routine screening and exactly reviewed critical content.

    Use actual send/claim date in ET, never the older canonical cycle_date of a
    premarket review. Durable claims and uncertain sends also prevent duplicates.
    This does not carry analyst prices forward or change decision eligibility.
    """
    current = now_et()
    same_day_owner_rows = []
    for row in rows:
        if row.get("status", "").strip() not in OWNER_REVIEW_DELIVERY_STATUSES:
            continue
        try:
            stamp = datetime.fromisoformat(row.get("timestamp", "").replace("Z", "+00:00"))
        except (TypeError, ValueError):
            continue
        if (stamp.tzinfo is not None and stamp <= current
                and stamp.astimezone(current.tzinfo).date() == current.date()):
            same_day_owner_rows.append(row)
    if not same_day_owner_rows:
        return False
    coverage_key = owner_review_coverage_key(decision)
    if any(coverage_key in row.get("reason", "").split(";")
           for row in same_day_owner_rows):
        return True
    # Historical rows have no coverage marker. Retain their conservative
    # behavior: any critical content remains eligible for normal checks.
    if (decision.get("account_conflicts") or decision.get("material_events")
            or decision.get("fundamental_gate", {}).get("weakening_tickers")
            or any(decision.get(key, {}).get("passed") is not True
                   for key in ("market_gate", "evidence_gate", "fundamental_gate"))
            or build_email_view(decision)["plans"]):
        return False
    return True


def capture_failure_brief(artifact: dict[str, Any], *, snapshot_hashes=None, snapshot_briefs=None,
                          snapshot_bytes=None) -> dict[str, Any]:
    """A current typed status observation carries no prices, positions or orders."""
    from delivery_assessments import render_failure_brief, validate_failure_brief
    validate_failure_brief(artifact, root=ROOT, current=now_et())
    _, plain, document = render_failure_brief(artifact)
    contents = {"decision_sha256": (json.dumps(artifact, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode(),
        "brief_text_sha256": plain.encode(), "brief_html_sha256": document.encode()}
    if snapshot_hashes is not None:
        snapshot_hashes.update({key: hashlib.sha256(raw).hexdigest() for key, raw in contents.items()})
    if snapshot_briefs is not None:
        snapshot_briefs.update(text=plain, html=document)
    if snapshot_bytes is not None:
        snapshot_bytes.update(contents)
    return artifact


def capture_risk_review_alert(artifact: dict[str, Any], *, snapshot_hashes=None, snapshot_briefs=None,
                              snapshot_bytes=None) -> dict[str, Any]:
    from delivery_assessments import validate_risk_review_envelope, render_risk_review_alert
    from risk_review_alerts import validate_current
    validate_risk_review_envelope(artifact)
    validate_current(artifact["risk_review_alert"], root=ROOT, current=now_et())
    _, plain, document = render_risk_review_alert(artifact)
    contents = {"decision_sha256": (json.dumps(artifact, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode(),
        "brief_text_sha256": plain.encode(), "brief_html_sha256": document.encode()}
    if snapshot_hashes is not None:
        snapshot_hashes.update({key: hashlib.sha256(raw).hexdigest() for key, raw in contents.items()})
    if snapshot_briefs is not None:
        snapshot_briefs.update(text=plain, html=document)
    if snapshot_bytes is not None:
        snapshot_bytes.update(contents)
    return artifact


def assessment_delivery_guard(mode: str, scheduled_slot: str | None) -> tuple[bool, str]:
    """New routine purposes retain operation controls and have their own clocks."""
    if mode not in {"scheduled_brief", "intraday_alert", "risk_review_alert"}:
        return False, "delivery_purpose_invalid"
    current = now_et()
    notifications = load_active_config()["notifications"]
    if mode == "risk_review_alert":
        if scheduled_slot is not None or risk_review_alert_window(notifications, current) is None:
            return False, "outside_risk_review_check"
    elif not assessment_delivery_enabled(notifications, current, alerts=mode == "intraday_alert"):
        return False, "assessment_delivery_not_effective"
    enabled, reason, _, _ = delivery_guard()
    if not enabled and reason not in {"before_daily_decision_time", "outside_delivery_window"}:
        return False, reason
    if mode == "risk_review_alert":
        return True, "risk_review_check_open"
    if mode == "intraday_alert":
        if scheduled_slot is not None:
            return False, "intraday_alert_has_no_scheduled_slot"
        return (True, "market_open_advice_check") if intraday_alert_window_open(current) else (False, "outside_regular_market_session")
    window = active_delivery_window(notifications, current)
    if (not enabled or not is_us_market_session_date(current.date())
            or scheduled_slot is None or window is None or window["id"] != scheduled_slot):
        return False, "outside_delivery_window"
    return True, "scheduled_brief_window_open"


@report_proof_scope()
def send_once(
    smtp_factory: Callable[..., Any] = smtplib.SMTP,
    *,
    correction: bool = False,
    owner_review_request_id: str | None = None,
    scheduled_slot: str | None = None,
    limited_status: bool = False,
    delivery_mode: str | None = None,
    failure_reason: str | None = None,
) -> int:
    owner_review = owner_review_request_id is not None
    if (correction and owner_review) or (scheduled_slot is not None and (correction or owner_review)):
        raise ValueError("delivery_modes_mutually_exclusive")
    if limited_status and (correction or owner_review or scheduled_slot is None):
        raise ValueError("limited_status_requires_scheduled_window")
    if delivery_mode is not None and (correction or owner_review):
        raise ValueError("routine_purpose_cannot_override_owner_or_correction")
    if failure_reason is not None and (delivery_mode != "scheduled_brief" or limited_status):
        raise ValueError("failure_brief_requires_scheduled_purpose")

    def check_limited_handoff():
        if limited_status and failure_reason is None:
            from run_daily_decision_pipeline import refresh_readiness
            ready, reason = refresh_readiness(scheduled_slot)
            if not ready or reason != "daily_refresh_limited_status_ready":
                raise ValueError("limited_status_handoff_not_current")
    run_mode = ("explicit_owner_review" if owner_review
                else "explicit_correction_resend" if correction else delivery_mode or "send")
    enabled, guard_reason, _, _ = delivery_guard()
    if delivery_mode is not None:
        enabled, guard_reason = assessment_delivery_guard(delivery_mode, scheduled_slot)
    if (correction or owner_review) and guard_reason in {"before_daily_decision_time", "outside_delivery_window"}:
        enabled = True
        guard_reason = "explicit_request_clock_override"
    if scheduled_slot is not None and delivery_mode is None:
        window = active_delivery_window(load_active_config()["notifications"], now_et())
        if window is None or window["id"] != scheduled_slot:
            enabled, guard_reason = False, "outside_delivery_window"
    if not enabled:
        log_daily_run(
            component="daily_sender",
            run_mode=run_mode,
            outcome="blocked",
            reason=guard_reason,
        )
        print(f"email_sent=false reason={guard_reason} smtp_config_read=false")
        return 2

    try:
        check_limited_handoff()
        if delivery_mode == "risk_review_alert":
            from risk_review_alerts import build
            decision = build(ROOT, now_et())
        elif failure_reason is not None:
            from delivery_assessments import build_failure_brief
            decision = capture_failure_brief(build_failure_brief(ROOT, now_et(), scheduled_slot, failure_reason))
        else:
            decision = (validate_decision(owner_review_request_id=owner_review_request_id)
                        if owner_review else validate_decision(correction=correction))
    except (OSError, ValueError) as exc:
        reason = str(exc) if str(exc) else "decision_validation_failed"
        if delivery_mode == "scheduled_brief" and failure_reason is None:
            # A mandatory status checkpoint is not permission to reuse an old
            # success. Build a new typed observation with no trading fields.
            failure_reason = reason if re.fullmatch(r"[a-zA-Z0-9_:.-]{1,180}", reason) else "decision_validation_failed"
            try:
                from delivery_assessments import build_failure_brief
                decision = capture_failure_brief(build_failure_brief(ROOT, now_et(), scheduled_slot, failure_reason))
            except (OSError, ValueError, KeyError, TypeError) as fallback_error:
                log_daily_run(component="daily_sender", run_mode=run_mode, outcome="blocked", reason=str(fallback_error))
                print(f"email_sent=false reason={fallback_error} smtp_config_read=false")
                return 2
            log_daily_run(component="daily_sender", run_mode=run_mode, outcome="status_only", reason=reason)
        else:
            log_daily_run(component="daily_sender", run_mode=run_mode, outcome="blocked", reason=reason)
            print(f"email_sent=false reason={reason} smtp_config_read=false")
            return 2
    if not owner_review and delivery_mode is None and decision.get("send_recommended") is not True:
        log_daily_run(
            component="daily_sender",
            run_mode=run_mode,
            outcome="suppressed",
            reason=str(decision.get("send_reason", "decision_suppressed")),
        )
        print(
            f"email_sent=false reason={decision.get('send_reason', 'decision_suppressed')} "
            "smtp_config_read=false"
        )
        return 0

    target_cycle = str(decision["cycle_date"])
    content_hashes: dict[str, str] = {}
    snapshot_briefs: dict[str, str] = {}
    snapshot_bytes: dict[str, bytes] = {}
    purpose_evaluation: dict[str, Any] = {}
    with ExclusiveFileLock(DAILY_DELIVERY_LOCK_PATH):
        delivery_rows = read_csv(DAILY_DELIVERY_LEDGER_PATH)
        if delivery_mode is not None:
            from delivery_assessments import delivery_eligibility
            blocked, prior_status = unresolved_delivery_is_blocked(delivery_rows, target_cycle)
            if not blocked:
                try:
                    purpose_evaluation = delivery_eligibility(decision, root=ROOT, current=now_et(),
                        rows=delivery_rows, mode=delivery_mode, scheduled_slot=scheduled_slot)
                    if (delivery_mode == "scheduled_brief" and purpose_evaluation.get("eligible") is not True
                            and purpose_evaluation.get("purpose_completed") is not True and failure_reason is None):
                        from delivery_assessments import build_failure_brief
                        observed_reason = str(purpose_evaluation.get("reason", "current_publication_unverified"))
                        failure_reason = observed_reason if re.fullmatch(r"[a-zA-Z0-9_:.-]{1,180}", observed_reason) else "current_publication_unverified"
                        decision = capture_failure_brief(build_failure_brief(ROOT, now_et(), scheduled_slot, failure_reason))
                        purpose_evaluation = delivery_eligibility(decision, root=ROOT, current=now_et(),
                            rows=delivery_rows, mode=delivery_mode, scheduled_slot=scheduled_slot)
                    blocked = purpose_evaluation.get("eligible") is not True
                    prior_status = str(purpose_evaluation.get("reason", "delivery_purpose_not_eligible"))
                except (OSError, ValueError, KeyError, TypeError) as exc:
                    blocked, prior_status = True, str(exc) or "delivery_assessment_invalid"
        elif owner_review:
            allowed, prior_status = owner_review_eligibility(
                delivery_rows, owner_review_request_id
            )
            blocked = not allowed
        elif correction:
            correction_allowed, correction_reason = correction_eligibility(
                delivery_rows, target_cycle
            )
            blocked = not correction_allowed
            prior_status = correction_reason
        else:
            blocked, prior_status = (scheduled_window_is_blocked(delivery_rows, target_cycle, scheduled_slot)
                                     if scheduled_slot is not None else cycle_is_blocked(delivery_rows, target_cycle))
            if not blocked and covered_by_last_delivery(delivery_rows, decision, current=now_et(),
                    archive_dir=DAILY_DELIVERY_LEDGER_PATH.parent / "sent_decisions.local"):
                blocked, prior_status = True, "last_delivery_already_covers_plan"
            if (not blocked and not decision.get("workflow_integrity")
                    and routine_covered_by_owner_review(delivery_rows, decision)):
                blocked, prior_status = True, "owner_review_already_covers_today"
        if blocked:
            log_daily_run(
                component="daily_sender",
                run_mode=run_mode,
                outcome="deduplicated",
                reason=prior_status if correction or owner_review else f"existing_{prior_status}",
            )
            print(
                f"email_sent=false reason={prior_status if correction or owner_review else f'existing_{prior_status}'} "
                "smtp_config_read=false"
                + (" delivery_purpose_complete=true" if purpose_evaluation.get("purpose_completed") is True else "")
            )
            return 0

        try:
            check_limited_handoff()
            if delivery_mode == "risk_review_alert":
                from risk_review_alerts import validate_current
                revalidated = validate_current(decision, root=ROOT, current=now_et())
            elif failure_reason is not None:
                revalidated = capture_failure_brief(decision, snapshot_hashes=content_hashes,
                    snapshot_briefs=snapshot_briefs, snapshot_bytes=snapshot_bytes)
            else:
                revalidated = validate_decision(correction=correction, owner_review_request_id=owner_review_request_id,
                    snapshot_hashes=content_hashes, snapshot_briefs=snapshot_briefs, snapshot_bytes=snapshot_bytes)
            if revalidated != decision:
                raise ValueError("owner_review_changed_before_claim" if owner_review else "decision_changed_before_claim")
        except (OSError, ValueError) as exc:
            log_daily_run(component="daily_sender", run_mode=run_mode,
                          outcome="blocked", reason=str(exc))
            print(f"email_sent=false reason={exc} smtp_config_read=false")
            return 2

        try:
            if delivery_mode == "risk_review_alert":
                from delivery_assessments import risk_review_envelope
                decision = capture_risk_review_alert(risk_review_envelope(decision, purpose_evaluation),
                    snapshot_hashes=content_hashes, snapshot_briefs=snapshot_briefs, snapshot_bytes=snapshot_bytes)
            elif delivery_mode == "intraday_alert":
                # Retain the exact original publication for provenance before
                # archiving the separate, purpose-bound actual alert body.
                archive_validated_delivery(DAILY_DELIVERY_LEDGER_PATH.parent / "sent_decisions.local",
                    contents=snapshot_bytes, hashes=content_hashes)
                from delivery_assessments import delivery_envelope, render_intraday_alert, validate_envelope
                envelope = delivery_envelope(decision, purpose_evaluation,
                    canonical_decision_sha256=content_hashes["decision_sha256"], mode=delivery_mode)
                decision = deepcopy(decision)
                decision["delivery_assessment"] = envelope
                validate_envelope(decision)
                _, plain, document = render_intraday_alert(decision)
                snapshot_briefs = {"text": plain, "html": document}
                snapshot_bytes = {
                    "decision_sha256": (json.dumps(decision, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode(),
                    "brief_text_sha256": plain.encode(), "brief_html_sha256": document.encode()}
                content_hashes = {key: hashlib.sha256(raw).hexdigest() for key, raw in snapshot_bytes.items()}
            archive_validated_delivery(DAILY_DELIVERY_LEDGER_PATH.parent / "sent_decisions.local",
                contents=snapshot_bytes, hashes=content_hashes)
        except (OSError, ValueError):
            log_daily_run(component="daily_sender", run_mode=run_mode,
                          outcome="blocked", reason="delivery_archive_failed")
            print("email_sent=false reason=delivery_archive_failed smtp_config_read=false")
            return 2

        try:
            config = load_config()
            message = build_message(config, decision, correction=correction, owner_review=owner_review,
                                    snapshot_briefs=snapshot_briefs)
        except (ConfigError, OSError, ValueError, RuntimeError):
            log_daily_run(
                component="daily_sender",
                run_mode=run_mode,
                outcome="blocked",
                reason="pre_smtp_validation_failed",
                smtp_config_read="yes",
            )
            print(
                "email_sent=false reason=pre_smtp_validation_failed "
                "smtp_config_read=true"
            )
            return 2

        status_prefix = "owner_review_" if owner_review else "correction_" if correction else ""
        reason_prefix = "explicit_owner_review_" if owner_review else "explicit_correction_" if correction else ""
        request_suffix = (
            ";" + owner_review_request_key(owner_review_request_id)
            + ";" + owner_review_coverage_key(decision)
        ) if owner_review else ""
        if delivery_mode != "risk_review_alert":
            request_suffix += ";" + delivery_meaning_key(decision)
        if delivery_mode is not None:
            request_suffix += ";delivery_mode=" + delivery_mode
            request_suffix += ";delivery_purpose_v1=" + purpose_evaluation["purpose_key"]
            request_suffix += ";" + purpose_evaluation["meaning_key"]
        if scheduled_slot is not None:
            request_suffix += ";scheduled_slot=" + scheduled_slot
        if limited_status and failure_reason is None:
            request_suffix += ";refresh_handoff=limited_status_only"
        publication_status = ("risk_review" if delivery_mode == "risk_review_alert" else
                              "status_only" if failure_reason is not None else
                              "limited_status" if limited_status else "verified_decision")
        request_suffix += ";publication_status=" + publication_status
        # Claim one immutable account-version snapshot. Later fills belong to
        # the next publication; intake never waits for SMTP/network activity.
        from account_access import account_lock
        with account_lock(ROOT, shared=True):
            try:
                check_limited_handoff()
                if delivery_mode == "risk_review_alert":
                    capture_risk_review_alert(decision)
                elif failure_reason is not None:
                    capture_failure_brief(decision)
                if decision.get("workflow_integrity") is not None:
                    from workflow_integrity import validate_published_workflow
                    validate_published_workflow(decision, root=ROOT, current=now_et())
            except (OSError, ValueError) as exc:
                log_daily_run(component="daily_sender", run_mode=run_mode, outcome="blocked", reason=str(exc))
                print(f"email_sent=false reason={exc} smtp_config_read=true")
                return 2
            try:
                if failure_reason is None and delivery_mode != "risk_review_alert":
                    from delivery_followthrough import validate_followthrough
                    validate_followthrough(decision, root=ROOT, current=now_et())
            except (OSError, ValueError) as exc:
                log_daily_run(component="daily_sender", run_mode=run_mode, outcome="blocked", reason=str(exc))
                print(f"email_sent=false reason={exc} smtp_config_read=true")
                return 2
            # A long validation must not deliver after the owner's usable window.
            if delivery_mode is not None:
                enabled_now, reason_now = assessment_delivery_guard(delivery_mode, scheduled_slot)
                if not enabled_now:
                    log_daily_run(component="daily_sender", run_mode=run_mode, outcome="blocked", reason=reason_now)
                    print(f"email_sent=false reason={reason_now} smtp_config_read=true")
                    return 2
                try:
                    latest = delivery_eligibility(decision, root=ROOT, current=now_et(), rows=delivery_rows,
                        mode=delivery_mode, scheduled_slot=scheduled_slot)
                    if (latest.get("eligible") is not True or any(latest.get(key) != purpose_evaluation.get(key)
                            for key in ("purpose_key", "meaning_key", "policy_sha256")
                            if key in latest or key in purpose_evaluation)):
                        raise ValueError(str(latest.get("reason", "delivery_assessment_changed_before_claim")))
                except (OSError, ValueError, KeyError, TypeError) as exc:
                    log_daily_run(component="daily_sender", run_mode=run_mode, outcome="blocked", reason=str(exc))
                    print(f"email_sent=false reason={exc} smtp_config_read=true")
                    return 2
            elif scheduled_slot is not None:
                enabled_now, reason_now, _, _ = delivery_guard()
                window = active_delivery_window(load_active_config()["notifications"], now_et())
                if not enabled_now or window is None or window["id"] != scheduled_slot:
                    reason = reason_now if not enabled_now else "outside_delivery_window"
                    log_daily_run(component="daily_sender", run_mode=run_mode, outcome="blocked", reason=reason)
                    print(f"email_sent=false reason={reason} smtp_config_read=true")
                    return 2
            # This durable claim is intentionally written before any SMTP operation.
            append_delivery(
                status=status_prefix + "send_claimed",
                reason=reason_prefix + "pre_smtp_durable_claim" + request_suffix,
                decision=decision,
                email_attempted="no",
                email_sent="no",
                smtp_config_read="yes",
                message_count="0",
                content_hashes=content_hashes,
            )
        try:
            with smtp_factory("smtp.gmail.com", 587, timeout=30) as client:
                client.ehlo()
                client.starttls(context=ssl.create_default_context())
                client.ehlo()
                client.login(config["smtp_username"], config["smtp_app_password"])
                client.send_message(message)
        except Exception:
            append_delivery(
                status=status_prefix + "delivery_unknown",
                reason=reason_prefix + "smtp_exception_after_claim" + request_suffix,
                decision=decision,
                email_attempted="yes",
                email_sent="unknown",
                smtp_config_read="yes",
                message_count="0_or_1",
                content_hashes=content_hashes,
            )
            log_daily_run(
                component="daily_sender",
                run_mode=run_mode,
                outcome="delivery_unknown",
                reason="smtp_exception_after_claim",
                email_attempted="yes",
                email_sent="unknown",
                smtp_config_read="yes",
            )
            print(
                "email_sent=unknown reason=smtp_exception_after_claim "
                "automatic_retry=false"
            )
            return 1

        append_delivery(
            status=status_prefix + "sent",
            reason=reason_prefix + "smtp_send_completed" + request_suffix,
            decision=decision,
            email_attempted="yes",
            email_sent="yes",
            smtp_config_read="yes",
            message_count="1",
            content_hashes=content_hashes,
        )
        log_daily_run(
            component="daily_sender",
            run_mode=run_mode,
            outcome="sent",
            reason="smtp_send_completed",
            email_attempted="yes",
            email_sent="yes",
            smtp_config_read="yes",
        )
        print(
            "email_sent=true message_count=1 automatic_retry=false "
            f"correction={str(correction).lower()} owner_review={str(owner_review).lower()} "
            f"publication_status={publication_status}"
        )
        return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--send", action="store_true")
    mode.add_argument("--resend-correction", action="store_true")
    mode.add_argument("--send-owner-review", metavar="REQUEST_ID",
                      help="Send one explicitly requested, dated owner review; never scheduled")
    mode.add_argument("--check", action="store_true")
    parser.add_argument("--delivery-window", choices=("morning", "afternoon", "legacy_daily"),
                        help="Stable ordinary delivery purpose; never an arbitrary retry ID")
    parser.add_argument("--limited-status", action="store_true",
                        help="Internal: require exact current zero-order soft-failure handoff")
    parser.add_argument("--delivery-purpose", choices=("scheduled_brief", "intraday_alert", "risk_review_alert"),
                        help="Internal ordinary assessment purpose; never an owner-review override")
    parser.add_argument("--failure-status", metavar="REASON",
                        help="Internal: a separately validated current failure brief, with no order instructions")
    args = parser.parse_args()
    if args.delivery_window and not args.send:
        parser.error("--delivery-window requires --send")
    if args.limited_status and not args.send:
        parser.error("--limited-status requires --send")
    if (args.delivery_purpose or args.failure_status) and not args.send:
        parser.error("assessment delivery purposes require --send")
    if args.delivery_purpose in {"intraday_alert", "risk_review_alert"} and args.delivery_window:
        parser.error("independent alerts do not have a scheduled delivery window")
    if args.check:
        enabled, reason, _, _ = delivery_guard()
        print(
            f"safe_check_passed=true delivery_enabled={str(enabled).lower()} "
            f"reason={reason} smtp_config_read=false email_attempted=false"
        )
        return 0
    slot = args.delivery_window
    purpose = args.delivery_purpose
    if args.send and slot is None and purpose not in {"intraday_alert", "risk_review_alert"}:
        window = active_delivery_window(load_active_config()["notifications"], now_et())
        if window is None:
            print("email_sent=false reason=outside_delivery_window smtp_config_read=false")
            return 2
        slot = window["id"]
    if args.send and purpose is None and assessment_delivery_enabled(load_active_config()["notifications"], now_et()):
        purpose = "scheduled_brief"
    return send_once(correction=args.resend_correction, owner_review_request_id=args.send_owner_review,
                     scheduled_slot=slot, limited_status=args.limited_status,
                     delivery_mode=purpose, failure_reason=args.failure_status)


if __name__ == "__main__":
    raise SystemExit(main())
