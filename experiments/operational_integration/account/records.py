"""Capture current local execution references and verify record and timestamp bindings."""

import csv
import hashlib
import io
import json
from datetime import date, datetime
import sqlite3
from contextlib import closing
from zoneinfo import ZoneInfo

EASTERN = ZoneInfo("America/New_York")
PLANS = "05_risk_and_positions/investment_plans.local.json"
FILLS = "06_execution_records/confirmed_execution_report.csv"
DELIVERY = "07_automation/email_delivery/daily_delivery_ledger.csv"
JOURNAL = "06_execution_records/dashboard_feedback.local/journal.sqlite3"


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def canonical(data):
    return json.dumps(
        data, ensure_ascii=False, separators=(",", ":"), sort_keys=True
    ).encode()


def relation(row, record, at):
    when = datetime.fromisoformat(at)
    if when.utcoffset() is None:
        return "unknown"
    when = when.astimezone(EASTERN)
    fill_day = date.fromisoformat(row["fill_date"][:10])
    if when.date() != fill_day:
        return "before_fill" if when.date() < fill_day else "after_fill"
    feedback = record.get("feedback") or {}
    clock = feedback.get("time")
    if (
        not clock
        or feedback.get("date") != fill_day.isoformat()
        or record.get("event_time_precision") in {"date", "date_only"}
    ):
        return "same_date_unknown"
    from datetime import time

    fill_time = time.fromisoformat(clock)
    left = (when.hour, when.minute)
    right = (fill_time.hour, fill_time.minute)
    return (
        "before_fill"
        if left < right
        else "after_fill"
        if left > right
        else "same_minute"
    )


def inspect_links(fills, plans, feedback, sent, envelope, cutoff):
    by_key = {(p["plan_id"], p["version"], p["record_hash"]): p for p in plans}
    eligible = {}
    for f in fills:
        if (
            f["order_status"] != "filled"
            or f["canonical_state_applied"] != "yes"
            or f["fill_date"][:10] > cutoff
        ):
            continue
        if f["execution_id"] in eligible:
            raise ValueError("duplicate canonical execution id")
        eligible[f["execution_id"]] = f
    matches = []
    for record in feedback:
        f = eligible.get(record.get("execution_id"))
        if (
            not f
            or record.get("stage") != "applied"
            or not record.get("production_effect")
            or record["recorded_at"][:10] > cutoff
        ):
            continue
        ref = record.get("plan")
        mail = record.get("email_version_id")
        if ref:
            plan = by_key.get((ref["plan_id"], ref["version"], ref["record_hash"]))
            if (
                not plan
                or digest(
                    canonical({k: v for k, v in plan.items() if k != "record_hash"})
                )
                != ref["record_hash"]
                or f["ticker"] != plan["ticker"]
            ):
                raise ValueError("invalid versioned execution reference")
            decision_at, classification, reference = (
                plan["recorded_at"],
                "versioned_plan",
                ref["record_hash"],
            )
            instruction = plan["action"]
        elif mail:
            if mail not in sent or digest(envelope(mail)) != mail:
                raise ValueError("invalid delivery reference")
            decision_at, classification, reference = (
                sent[mail]["timestamp"],
                "delivery_envelope",
                mail,
            )
            instruction = None
        else:
            continue
        matches.append(
            {
                "execution_id": f["execution_id"],
                "reference": reference,
                "binding": classification,
                "chronology": relation(f, record, decision_at),
                "instruction": instruction,
                "attributable_pnl": None,
            }
        )
    return eligible, matches


def live_links(runtime, private_dir, at):
    material = private_dir / "lineage-source"
    material.mkdir(mode=0o700)
    manifest = {}

    def retain(label, raw):
        key = digest(raw)
        dest = material / key
        if not dest.exists():
            dest.write_bytes(raw)
        manifest[label] = key
        return raw

    def read(rel):
        return retain(rel, (runtime / rel).read_bytes())

    def rows(rel):
        return list(csv.DictReader(io.StringIO(read(rel).decode("utf-8-sig"))))

    fills = rows(FILLS)
    plans = json.loads(read(PLANS))["records"]
    sent = {x["decision_sha256"]: x for x in rows(DELIVERY) if x["email_sent"] == "yes"}
    with closing(
        sqlite3.connect((runtime / JOURNAL).as_uri() + "?mode=ro", uri=True)
    ) as db:
        feedback = [
            json.loads(x[0]) for x in db.execute("select body from records order by id")
        ]
    retain("feedback", canonical(feedback))

    def envelope(key):
        if len(key) != 64 or any(c not in "0123456789abcdef" for c in key):
            raise ValueError("invalid delivery digest")
        return read(
            "07_automation/email_delivery/sent_decisions.local/" + key + ".json"
        )

    result = inspect_links(
        fills,
        plans,
        feedback,
        sent,
        envelope,
        at.astimezone(EASTERN).date().isoformat(),
    )
    (material / "manifest.json").write_bytes(canonical(manifest))
    return result
