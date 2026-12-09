#!/usr/bin/env python3
"""Persist point-in-time recommendations and evaluate later market outcomes."""

from __future__ import annotations

from equity_naming import report_heading
import outcome_corrections
from market_splits import RAW_CLOSE_BASIS

import argparse
import csv
import json
import math
import os
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from daily_common import (
    DAILY_DECISION_JSON_PATH,
    ExclusiveFileLock,
    sha256_file,
    MARKET_SNAPSHOT_PATH,
    ROOT,
    atomic_write_csv,
    atomic_write_text,
    canonical_sha256,
    iso_now,
    is_us_market_session_date,
    read_csv,
    read_json,
)


SNAPSHOT_PATH = (
    ROOT / "04_research" / "company_research"
    / "recommendation_snapshots.local.jsonl"
)
HISTORY_PATH = ROOT / "03_source_data" / "equity_research" / "market_close_history.local.csv"
OUTCOME_PATH = (
    ROOT / "04_research" / "company_research"
    / "recommendation_outcomes.local.csv"
)
FEEDBACK_PATH = (
    ROOT / "04_research" / "company_research"
    / "recommendation_feedback.local.jsonl"
)
RETROSPECTIVE_PATH = ROOT / "08_reviews" / "current" / "retrospective.local.md"
HORIZONS = (1, 5, 20, 60)
HISTORY_FIELDS = [
    "market_session", "ticker", "close", "data_source", "data_timestamp",
    "price_basis",
]
OUTCOME_FIELDS = [
    "snapshot_id", "ticker", "recommendation_session", "classification",
    "confidence", "horizon_sessions", "evaluation_session", "entry_close",
    "evaluation_close", "absolute_return_pct", "spy_relative_return_pct",
    "qqq_relative_return_pct", "maximum_favorable_excursion_pct",
    "maximum_adverse_excursion_pct", "classification_changed_before_horizon",
    "price_basis", "corporate_action_review_required",
    "evaluation_basis", "source_market_session", "forecast_origin_session",
    "independent_observation_id", "primary_observation",
    "plan_id", "plan_version", "thesis_id", "thesis_version",
    "decision_fingerprint", "benchmark_comparison_basis", "plan_status", "plan_action",
    "input_observations_sha256", "result_id",
]
FEEDBACK_LABELS = {"helpful", "noisy", "wrong", "missed_event"}


def append_jsonl(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = (json.dumps(value, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8")
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    try:
        os.write(descriptor, payload)
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    rows: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            value = json.loads(line)
            if isinstance(value, dict):
                rows.append(value)
    return rows


def number(value: object) -> float | None:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


def classification(action: str) -> str:
    normalized = action.lower()
    if normalized == "reconcile_plan":
        return "RECONCILE"
    if normalized == "protect_review":
        return "PROTECTION_REVIEW"
    if "no_new" in normalized:
        return "NO_NEW_POSITION"
    if "ineligible" in normalized or "not_eligible" in normalized:
        return "WATCH"
    if "trim" in normalized or "reduce" in normalized:
        return "TRIM"
    if "exit" in normalized or "sell" in normalized:
        return "EXIT"
    if (
        "add" in normalized
        or "buy" in normalized
        or "eligible" in normalized
        or "core_allocation" in normalized
    ):
        return "ADD_REVIEW"
    if normalized in {"hold", "hold_existing", "hold_pending_research"}:
        return "HOLD"
    return "WATCH"


def forecast_origin(snapshot: dict[str, Any], sessions: list[str]) -> str | None:
    """Use the next observed close after creation, never backdate a forecast.

    Date-only policy is intentionally conservative even for intraday creation:
    it avoids assuming a regular 16:00 close on shortened sessions. Historical
    snapshots without an aware creation timestamp cannot prove availability.
    """
    try:
        created = datetime.fromisoformat(str(snapshot["created_at"]).replace("Z", "+00:00"))
        if created.tzinfo is None:
            return None
        creation_date = created.astimezone(ZoneInfo("America/New_York")).date().isoformat()
    except (KeyError, TypeError, ValueError):
        return None
    source_date = str(snapshot.get("market_session", ""))
    return next((day for day in sessions if day > creation_date and day >= source_date), None)


def observation_id(snapshot: dict[str, Any], origin: str) -> str:
    return canonical_sha256({
        "ticker": snapshot.get("ticker"),
        "forecast_origin_session": origin,
    })


def market_sessions(history_rows: list[dict[str, Any]]) -> list[str]:
    """Count exchange sessions, never compress a missing data day away."""
    dates = sorted({str(row.get("market_session", "")) for row in history_rows
                    if row.get("market_session")})
    if not dates:
        return []
    start, end = date.fromisoformat(dates[0]), date.fromisoformat(dates[-1])
    return [(start + timedelta(days=i)).isoformat()
            for i in range((end - start).days + 1)
            if is_us_market_session_date(start + timedelta(days=i))]


def linked_record(payload: Any, ticker: str) -> dict[str, Any]:
    """Accept report-level lists/maps while preserving absent historical links."""
    if isinstance(payload, list):
        return next((row for row in payload if isinstance(row, dict)
                     and str(row.get("ticker", "")).upper() == ticker), {})
    if isinstance(payload, dict):
        if ticker in payload and isinstance(payload[ticker], dict):
            return payload[ticker]
        for key in ("plans", "active_plans", "companies", "holdings", "rows", "views", "candidate_views"):
            result = linked_record(payload.get(key), ticker)
            if result:
                return result
    return {}


def update_history() -> tuple[list[dict[str, str]], str]:
    outcome_corrections.finish(HISTORY_PATH, OUTCOME_PATH)
    existing = {(row["market_session"], row["ticker"]): row for row in read_csv(HISTORY_PATH)}
    pending = list(outcome_corrections.pending(HISTORY_PATH))
    if pending:
        # A crash can occur after the immutable correction is recorded but
        # before either projection changes. Recover before accepting a new batch.
        for _, event in pending:
            change = event["correction"]
            observed = change["observation"]
            key = observed["market_session"], observed["ticker"]
            if existing.get(key) not in (change["previous"], observed):
                raise ValueError("history_changed_during_correction_recovery")
            existing[key] = observed
        history = [existing[key] for key in sorted(existing)]
        atomic_write_csv(HISTORY_PATH, HISTORY_FIELDS, history)
        evaluate(history)
    quotes = read_csv(MARKET_SNAPSHOT_PATH)
    current_session = ""
    observations = []
    for row in quotes:
        ticker = row.get("ticker", "").strip().upper()
        session = row.get("market_session_date", "").strip()
        close = number(row.get("last_price"))
        if ticker and session and close and close > 0 and row.get("data_quality_label") in {"ok", "partial"}:
            current_session = max(current_session, session)
            basis = row.get("price_basis", RAW_CLOSE_BASIS)
            if not isinstance(basis, str) or not basis.strip():
                raise ValueError("provider_close_basis_missing")
            observations.append((session, ticker, close, row.get("data_source", ""), row.get("data_timestamp", ""), basis))

    # A new primary response can correct a historical close as well as today's
    # row. Only revisit already-observed dates from the exact bound raw bundle.
    import market_backup
    root = MARKET_SNAPSHOT_PATH.parents[2]
    if quotes and (root / market_backup.CURRENT).exists():
        bundle = market_backup.load_baseline(root, [row["ticker"] for row in quotes])
        if bundle.get("snapshot_sha256") != sha256_file(MARKET_SNAPSHOT_PATH):
            raise ValueError("historical_close_source_binding_invalid")
        # A revision was knowable once the entire verified batch was published.
        # Imported receipt-less records can only be witnessed on this actual read.
        committed = market_backup.publication_clock(root,
            pointer_sha256=sha256_file(root / market_backup.CURRENT), snapshot_sha256=bundle["snapshot_sha256"])
        observed_at = committed.isoformat() if committed is not None else iso_now()
        if committed is not None and committed > datetime.now(committed.tzinfo):
            raise ValueError("historical_close_publication_in_future")
        observations = [(day, ticker, close, source, observed_at, basis)
                        for day, ticker, close, source, _, basis in observations]
        if bundle["data_source"] == market_backup.PRIMARY:
            for ticker, series in bundle["tickers"].items():
                for bar in series["bars"]:
                    key = (bar["session_date"], ticker)
                    if key in existing and key[0] < current_session:
                        observations.append((*key, bar["close"], bundle["data_source"], observed_at, RAW_CLOSE_BASIS))

    previous_results = None
    for session, ticker, close, source, timestamp, basis in observations:
        key = session, ticker
        prior = existing.get(key)
        updated = {"market_session": session, "ticker": ticker, "close": f"{close:.4f}",
                   "data_source": source, "data_timestamp": timestamp,
                   "price_basis": basis}
        if prior and number(prior["close"]) == number(updated["close"]) and prior["price_basis"] == basis:
            continue
        if prior:
            prior_time = datetime.fromisoformat(prior["data_timestamp"])
            replacement_time = datetime.fromisoformat(timestamp)
            if not prior_time.tzinfo or not replacement_time.tzinfo:
                raise ValueError("correction_observation_timezone_required")
            correction = {"schema_version": "close_correction_v1", "previous": prior,
                          "observation": updated, "applied": replacement_time >= prior_time}
            if correction["applied"] and previous_results is None:
                previous_results = outcome_corrections.retain_previous(OUTCOME_PATH)
            outcome_corrections.record(HISTORY_PATH, previous_results if correction["applied"] else None, correction)
            if not correction["applied"]:
                continue
        existing[key] = updated
    history = [existing[key] for key in sorted(existing)]
    atomic_write_csv(HISTORY_PATH, HISTORY_FIELDS, history)
    return history, current_session


def recommendation_rows(decision: dict[str, Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for role, source_rows in (
        ("held", decision.get("held_positions", [])),
        ("candidate", decision.get("watch_candidates", [])),
    ):
        for row in source_rows:
            if not isinstance(row, dict) or not row.get("ticker"):
                continue
            action = str(row.get("action") or row.get("label") or "watch")
            ticker = str(row["ticker"]).upper()
            plan = linked_record(decision.get("plan_continuity"), ticker)
            if action == "maintained_plan_review":
                action = str(plan.get("action", "reconcile_plan")) if plan.get("status") == "maintained" else "reconcile_plan"
            thesis = linked_record(decision.get("long_horizon_research"), ticker)
            thesis = thesis.get("maintained_view", thesis)
            rows.append({
                "ticker": ticker,
                "plan_id": row.get("plan_id") or plan.get("plan_id", ""),
                "plan_version": row.get("plan_version") or plan.get("version", plan.get("plan_version", "")),
                "thesis_id": row.get("thesis_id") or thesis.get("thesis_id", ""),
                "thesis_version": row.get("thesis_version") or thesis.get("thesis_version", thesis.get("version", "")),
                "role": role,
                "plan_status": plan.get("status", ""),
                "plan_action": plan.get("action", ""),
                "classification": classification(action),
                "action_label": action,
                "conviction_score": number(row.get("score")),
                "confidence": row.get("confidence", ""),
                "reference_price": row.get("current_price", ""),
                "valuation_bear_price": row.get("valuation_bear_price", ""),
                "valuation_applicability": row.get("valuation_applicability", ""),
                "valuation_base_price": row.get("valuation_base_price", ""),
                "valuation_bull_price": row.get("valuation_bull_price", ""),
                "maximum_review_price": row.get("maximum_review_price", ""),
                "suggested_whole_shares": row.get("suggested_whole_shares", ""),
                "sizing_tier": row.get("sizing_tier", ""),
                "gate_blockers": row.get("gate_blockers", ""),
                "holding_horizon": row.get("holding_horizon", ""),
                "invalidation": row.get("invalidation", ""),
                "strongest_positive_evidence": row.get("strongest_positive_evidence", ""),
                "strongest_negative_evidence": row.get("strongest_negative_evidence", ""),
                "source_url": row.get("valuation_source", ""),
                "human_confirmation_required": row.get("human_confirmation_required", "no"),
            })
    return rows


def persist_snapshots(decision: dict[str, Any], session: str) -> int:
    if not session:
        return 0
    existing_ids = {row.get("snapshot_id") for row in jsonl(SNAPSHOT_PATH)}
    from score_calibration import technical_observations
    from daily_common import sha256_file
    technical = technical_observations(ROOT, decision, session)
    decision_hash = canonical_sha256(decision)
    scoring_code = Path(__file__).with_name("account_common.py")
    conviction_formula = "account_aware:" + sha256_file(scoring_code)
    created = 0
    for recommendation in recommendation_rows(decision):
        identity = {
            "decision_fingerprint": decision.get("decision_fingerprint", ""),
            "market_session": session,
            "ticker": recommendation["ticker"],
            "role": recommendation["role"],
            "plan_id": recommendation["plan_id"],
            "plan_version": recommendation["plan_version"],
            "thesis_id": recommendation["thesis_id"],
            "thesis_version": recommendation["thesis_version"],
        }
        snapshot_id = canonical_sha256(identity)
        if snapshot_id in existing_ids:
            continue
        scores = {}
        if recommendation["ticker"] in technical:
            scores["technical"] = technical[recommendation["ticker"]]
        if recommendation["conviction_score"] is not None:
            scores["conviction"] = {"score": recommendation["conviction_score"], "formula": conviction_formula,
                                    "decision_sha256": decision_hash}
        captured_at = iso_now()
        for score in scores.values():
            score["captured_at"] = captured_at
        append_jsonl(SNAPSHOT_PATH, {
            "schema_version": "recommendation_snapshot_v2",
            "prospective_scores": scores,
            "snapshot_id": snapshot_id,
            "created_at": captured_at,
            "market_session": session,
            "decision_fingerprint": decision.get("decision_fingerprint", ""),
            **recommendation,
            "model_route": decision.get("model_assistance", {}).get("route", "no_call"),
            "model_cost_usd": decision.get("model_assistance", {}).get("cycle_cost_usd", 0.0),
            "price_basis": "completed_daily_close",
            "benchmarks": ["SPY", "QQQ"],
            "automatic_action_allowed": False,
            "broker_connected": False,
        })
        existing_ids.add(snapshot_id)
        created += 1
    return created


def evaluate(history_rows: list[dict[str, str]]) -> list[dict[str, str]]:
    by_ticker: dict[str, dict[str, float]] = {}
    sessions: set[str] = set()
    for row in history_rows:
        price = number(row.get("close"))
        if price is not None and price > 0:
            by_ticker.setdefault(row["ticker"], {})[row["market_session"]] = price
            sessions.add(row["market_session"])
    ordered_sessions = market_sessions(history_rows)
    bases = {(str(row.get("ticker")), str(row.get("market_session"))): str(row.get("price_basis", ""))
             for row in history_rows}
    observations = {(row["ticker"], row["market_session"]): canonical_sha256(row) for row in history_rows}
    snapshots = jsonl(SNAPSHOT_PATH)
    # Retain all source snapshots, but fix the primary representative by time
    # and ID, not by the eventual return. Roles share one future price path;
    # candidate-to-held changes and same-origin reruns are not new trials.
    primary: dict[str, str] = {}
    for snapshot in sorted(snapshots, key=lambda row: (str(row.get("created_at", "")), str(row.get("snapshot_id", "")))):
        origin = forecast_origin(snapshot, ordered_sessions)
        if origin:
            primary.setdefault(observation_id(snapshot, origin), str(snapshot.get("snapshot_id", "")))
    results: list[dict[str, str]] = []
    for snapshot in snapshots:
        ticker = str(snapshot.get("ticker", ""))
        start = forecast_origin(snapshot, ordered_sessions)
        if ticker not in by_ticker or start not in by_ticker[ticker] or start not in ordered_sessions:
            continue
        start_index = ordered_sessions.index(start)
        entry = by_ticker[ticker][start]
        for horizon in HORIZONS:
            if start_index + horizon >= len(ordered_sessions):
                continue
            target_session = ordered_sessions[start_index + horizon]
            evaluation = by_ticker[ticker].get(target_session)
            if evaluation is None:
                continue
            window_sessions = ordered_sessions[start_index + 1:start_index + horizon + 1]
            window_prices = [by_ticker[ticker][day] for day in window_sessions if day in by_ticker[ticker]]
            price_bases = {bases.get((ticker, day)) for day in [start, *window_sessions]}
            if len(window_prices) != horizon or len(price_bases) != 1:
                continue
            absolute = (evaluation / entry - 1.0) * 100.0
            relative: dict[str, str] = {}
            for benchmark in ("SPY", "QQQ"):
                benchmark_entry = by_ticker.get(benchmark, {}).get(start)
                benchmark_end = by_ticker.get(benchmark, {}).get(target_session)
                same_basis = bool(bases.get((ticker, start))) and len({bases.get((symbol, day))
                    for symbol in (ticker, benchmark) for day in (start, target_session)}) == 1
                relative[benchmark] = (
                    f"{absolute - (benchmark_end / benchmark_entry - 1.0) * 100.0:.4f}"
                    if benchmark_entry and benchmark_end and same_basis else ""
                )
            changed = any(
                later.get("ticker") == ticker
                and start < str(forecast_origin(later, ordered_sessions) or "") <= target_session
                and later.get("classification") != snapshot.get("classification")
                for later in snapshots
            )
            inputs = [observations[ticker, day] for day in [start, *window_sessions]]
            inputs.extend(observations.get((symbol, day)) for symbol in ("SPY", "QQQ")
                          for day in (start, target_session))
            results.append({
                "input_observations_sha256": canonical_sha256([canonical_sha256(snapshot), *inputs]),
                "snapshot_id": str(snapshot["snapshot_id"]),
                "ticker": ticker,
                "recommendation_session": start,
                "classification": str(snapshot.get("classification", "")),
                "confidence": str(snapshot.get("confidence", "")),
                "horizon_sessions": str(horizon),
                "evaluation_session": target_session,
                "entry_close": f"{entry:.4f}",
                "evaluation_close": f"{evaluation:.4f}",
                "absolute_return_pct": f"{absolute:.4f}",
                "spy_relative_return_pct": relative["SPY"],
                "qqq_relative_return_pct": relative["QQQ"],
                "maximum_favorable_excursion_pct": f"{(max([entry, *window_prices]) / entry - 1.0) * 100.0:.4f}",
                "maximum_adverse_excursion_pct": f"{(min([entry, *window_prices]) / entry - 1.0) * 100.0:.4f}",
                "classification_changed_before_horizon": "yes" if changed else "no",
                "price_basis": "completed_daily_close",
                "corporate_action_review_required": "yes",
                "evaluation_basis": "forward_next_session_close_v2; not_execution_or_total_return",
                "source_market_session": str(snapshot.get("market_session", "")),
                "forecast_origin_session": str(start),
                "independent_observation_id": observation_id(snapshot, str(start)),
                "primary_observation": "yes" if primary[observation_id(snapshot, str(start))] == snapshot["snapshot_id"] else "no",
                "plan_status": str(snapshot.get("plan_status", "")),
                "plan_action": str(snapshot.get("plan_action", "")),
                "plan_id": str(snapshot.get("plan_id", "")),
                "plan_version": str(snapshot.get("plan_version", "")),
                "thesis_id": str(snapshot.get("thesis_id", "")),
                "thesis_version": str(snapshot.get("thesis_version", "")),
                "decision_fingerprint": str(snapshot.get("decision_fingerprint", "")),
                "benchmark_comparison_basis": "matched_provider_price_basis_only; not_total_return",
            })
            results[-1]["result_id"] = canonical_sha256(results[-1])
    results.sort(key=lambda row: (row["recommendation_session"], row["ticker"], int(row["horizon_sessions"])))
    # The old derived returns used the source close as a forecast origin.
    # Preserve them verbatim once; do not mutate the immutable input snapshots.
    if OUTCOME_PATH.exists():
        header = OUTCOME_PATH.read_text(encoding="utf-8").splitlines()[:1]
        if header and "evaluation_basis" not in header[0]:
            archive = OUTCOME_PATH.with_name(OUTCOME_PATH.stem + ".pre_forward_v2.csv")
            payload = OUTCOME_PATH.read_bytes()
            try:
                descriptor = os.open(archive, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            except FileExistsError:
                if archive.read_bytes() != payload:
                    raise RuntimeError("legacy outcome archive conflict; refusing overwrite")
            else:
                with os.fdopen(descriptor, "wb") as handle:
                    handle.write(payload)
                    handle.flush()
                    os.fsync(handle.fileno())
    outcome_corrections.prepare(HISTORY_PATH, OUTCOME_PATH, OUTCOME_FIELDS, results)
    atomic_write_csv(OUTCOME_PATH, OUTCOME_FIELDS, results)
    outcome_corrections.finish(HISTORY_PATH, OUTCOME_PATH)
    return results


def write_retrospective() -> None:
    from workflow_evaluation import outcome_coverage
    snapshots = jsonl(SNAPSHOT_PATH)
    material = [row for row in snapshots if row.get("human_confirmation_required") == "yes"]
    feedback = jsonl(FEEDBACK_PATH)
    sessions = {row.get("market_session") for row in snapshots if row.get("market_session")}
    outcomes = read_csv(OUTCOME_PATH)
    primary_outcomes = [row for row in outcomes if row.get("primary_observation") == "yes"]
    coverage = outcome_coverage(snapshots, outcomes, read_csv(HISTORY_PATH))
    lines = [
        report_heading("recommendation_outcomes"),
        "",
        f"Generated: `{iso_now()}`",
        "",
        f"- Point-in-time snapshots: `{len(snapshots)}`.",
        f"- Distinct source market sessions: `{len(sessions)}`; snapshot rows are not independent trials.",
        f"- Forward outcome rows: `{len(outcomes)}`; primary ticker/origin/horizon rows: `{len(primary_outcomes)}`.",
        f"- Material review snapshots: `{len(material)}`.",
        f"- Unique matured ticker/origin observations: `{coverage['unique_matured_observations']}`.",
        f"- Distinct material instruction versions: `{coverage['unique_material_instruction_versions']}`; repeated snapshots do not create completed reviews.",
        f"- Human feedback records: `{len(feedback)}`.",
        "- Evaluation remains close-based; every result is marked for corporate-action review.",
        "- Origin is the next observed close after the aware creation date; missing timestamps or future closes remain pending.",
        "- Same-origin observations across overlapping horizons or correlated issuers are not statistically independent.",
        "- Human feedback is optional and does not block tracking or research measurement.",
        "- [Thesis-based process and business review](workflow_evaluation.local.md#thesis-based-learning) is maintained in the existing workflow evaluation; price paths here do not assess business realization.",
    ]
    lines.extend(["", "| Horizon (sessions) | Matured observations | Pending or missing data |", "|---:|---:|---:|"])
    for horizon in coverage["horizons"]:
        lines.append(f"| {horizon['horizon_sessions']} | {horizon['matured']} | {horizon['pending_or_missing']} |")
    lines.extend(["", "No completed review meeting, profitable strategy, execution return, or independent statistical sample is inferred from counts."])
    atomic_write_text(RETROSPECTIVE_PATH, "\n".join(lines) + "\n")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--record-feedback", nargs=2, metavar=("SNAPSHOT_ID", "LABEL"))
    args = parser.parse_args()
    if args.record_feedback:
        snapshot_id, label = args.record_feedback
        if label not in FEEDBACK_LABELS:
            raise ValueError("feedback label must be helpful, noisy, wrong, or missed_event")
        known_ids = {row.get("snapshot_id") for row in jsonl(SNAPSHOT_PATH)}
        if snapshot_id not in known_ids:
            raise ValueError("unknown recommendation snapshot id")
        append_jsonl(FEEDBACK_PATH, {
            "recorded_at": iso_now(), "snapshot_id": snapshot_id, "label": label,
        })
        write_retrospective()
        print("feedback_recorded=true")
        return 0
    decision = read_json(DAILY_DECISION_JSON_PATH)
    with ExclusiveFileLock(HISTORY_PATH.parent / "recommendation_outcomes.local.lock"):
        history, session = update_history()
        created = persist_snapshots(decision, session)
        outcomes = evaluate(history)
        write_retrospective()
    print(
        f"recommendation_snapshots_created={created} outcomes={len(outcomes)} "
        "price_basis=completed_daily_close model_cost_usd=0 broker_connected=false"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
