"""Extend the private archived account reconstruction and audit explicit trade links."""

import argparse
from datetime import datetime
from zoneinfo import ZoneInfo
import json
from pathlib import Path
import sqlite3
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "history"))
from archive import Reader, DEFAULT, RUNTIME, AX, E, PLANS, safe, canonical

PRIOR = HERE.parents[1] / "phase_iv/account"
LIVE = Path.home() / "Library/Application Support/EquityAccountResearch"
CUTOFF = "2026-12-01"


def write(path, rows):
    path.write_text(json.dumps(rows, sort_keys=True, indent=2) + "\n")


def account_key_links(reader):
    plans = reader.obj(PLANS)["records"]
    by_key = {(x["plan_id"], x["version"], x["record_hash"]): x for x in plans}
    confirmed = reader.csv(AX + "confirmed_execution_report.csv")
    actual = {
        x["execution_id"]: x
        for x in confirmed
        if x["order_status"] == "filled"
        and x["canonical_state_applied"] == "yes"
        and x["fill_date"][:10] <= CUTOFF
    }
    linked = []
    sent = {
        x["decision_sha256"]: x
        for x in reader.csv(E + "daily_delivery_ledger.csv")
        if x["email_sent"] == "yes"
    }
    feedback = reader.obj("feedback_records.json")
    for record in feedback:
        entry = actual.get(record.get("execution_id"))
        if (
            not entry
            or not record.get("production_effect")
            or record["stage"] != "applied"
        ):
            continue
        if record["recorded_at"][:10] > CUTOFF:
            continue
        ref = record.get("plan")
        email = record.get("email_version_id")
        item = dict(
            execution_id=entry["execution_id"],
            symbol=entry["ticker"],
            side=entry["side"],
            fill_date=entry["fill_date"],
            shares=entry["shares"],
            fill_price=entry["fill_price"],
            fees=entry["fees"],
            link="none",
        )
        if ref:
            plan = by_key.get((ref["plan_id"], ref["version"], ref["record_hash"]))
            if (
                plan is None
                or canonical({k: v for k, v in plan.items() if k != "record_hash"})
                != ref["record_hash"]
                or plan["ticker"] != entry["ticker"]
            ):
                raise ValueError("Invalid applied plan link")
            item.update(
                link="versioned_plan",
                reference=ref["record_hash"],
                instruction=plan["action"],
                decision_at=plan["recorded_at"],
            )
        elif email:
            path = E + "sent_decisions.local/" + email + ".json"
            if email not in sent or reader.manifest.get(path) != email:
                raise ValueError("Invalid applied email link")
            item.update(
                link="delivery_envelope",
                reference=email,
                decision_at=sent[email]["timestamp"],
            )
        else:
            continue
        fill_date = record["feedback"]["date"]
        clock = record["feedback"].get("time", "")
        when = datetime.fromisoformat(item["decision_at"]).astimezone(
            ZoneInfo("America/New_York")
        )
        if when.date().isoformat() != fill_date:
            timing = (
                "before_fill" if when.date().isoformat() < fill_date else "after_fill"
            )
        elif clock and record.get("event_time_precision") not in {"date", "date_only"}:
            timing = (
                "before_fill"
                if when.strftime("%H:%M") < clock[:5]
                else (
                    "after_fill"
                    if when.strftime("%H:%M") > clock[:5]
                    else "same_minute"
                )
            )
        else:
            timing = "same_date_unknown"
        item["binding_timing"] = timing
        linked.append(item)
    return actual, linked


def metric(root):
    c = sqlite3.connect(f"file:{root}/performance.sqlite3?mode=ro", uri=True)
    try:
        return {
            name: {tuple(x) for x in c.execute("SELECT * FROM " + name)}
            for name in ["baseline", "facts", "snapshot_supplements"]
        }
    finally:
        c.close()


def run(state, source, collect=False, runtime=RUNTIME, live=LIVE):
    state = safe(state)
    old = state / "baseline"
    current = state / "current"
    vintage = live / "vintages/2026-12-01.sqlite3"
    for target in [old, current]:
        if not (target / "performance.sqlite3").exists():
            subprocess.run(
                [
                    sys.executable,
                    str(PRIOR / "capture.py"),
                    "--state",
                    str(target),
                    "--from-vintage",
                    str(vintage),
                ],
                check=True,
                stdout=subprocess.DEVNULL,
            )
    if collect:
        subprocess.run(
            [
                sys.executable,
                str(PRIOR / "capture.py"),
                "--state",
                str(current),
                "--runtime",
                str(runtime),
            ],
            check=True,
            stdout=subprocess.DEVNULL,
        )
    for folder in (old, current):
        obs = json.loads((folder / "observations.json").read_text())
        if any(x["at"][:10] > CUTOFF for x in obs):
            raise ValueError(
                "A future account observation requires a new historical vintage"
            )
    before = metric(old)
    after = metric(current)
    if not all(before[k] <= after[k] for k in before):
        raise ValueError("Changed historical accounting evidence")
    old_coverage = json.loads((old / "coverage.json").read_text())
    if old_coverage != json.loads((PRIOR / "coverage.json").read_text()):
        raise ValueError("Prior public coverage differs")
    prior_intervals = json.loads((old / "intervals.json").read_text())
    new_intervals = json.loads((current / "intervals.json").read_text())
    preserved = sum(x in new_intervals for x in prior_intervals)
    if preserved != len(prior_intervals):
        raise ValueError("Prior measured interval changed")
    r = Reader(source)
    actual, links = account_key_links(r)
    write(state / "trade_links.json", links)
    import collections

    result = {
        "prior_interval_rows_reproduced": preserved,
        "phase_iv_source_rows_preserved": True,
        "new_broker_observations": json.loads((current / "coverage.json").read_text())[
            "unique_broker_observations"
        ]
        - old_coverage["unique_broker_observations"],
        "coverage": json.loads((current / "coverage.json").read_text()),
        "historical_confirmed_fills": len(actual),
        "feedback_fill_ids_with_source_links": len(links),
        "exact_versioned_plan_links": sum(x["link"] == "versioned_plan" for x in links),
        "delivery_envelope_only_links": sum(
            x["link"] == "delivery_envelope" for x in links
        ),
        "link_chronology": dict(
            collections.Counter(x["link"] + "_" + x["binding_timing"] for x in links)
        ),
        "unlinked_confirmed_fills": len(actual) - len(links),
    }
    return result


if __name__ == "__main__":
    a = argparse.ArgumentParser()
    a.add_argument("--state", type=Path, default=DEFAULT / "account")
    a.add_argument("--history", type=Path, default=DEFAULT)
    a.add_argument("--collect", action="store_true")
    a.add_argument("--output", type=Path, default=HERE / "coverage.json")
    args = a.parse_args()
    write(args.output, run(args.state, args.history, args.collect))
