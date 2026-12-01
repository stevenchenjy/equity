"""Durable provenance linking close corrections to recalculated recommendation outcomes."""
from __future__ import annotations

import csv
import hashlib
import io
import os
from pathlib import Path
import re

from daily_common import atomic_write_json, atomic_write_text, canonical_sha256, read_csv, read_json, sha256_file


def _directory(history: Path) -> Path:
    return history.parent / "market_close_corrections.local"


def _version(outcomes: Path, digest: str) -> Path:
    if not re.fullmatch(r"[a-f0-9]{64}", digest):
        raise ValueError("outcome_revision_id_invalid")
    return outcomes.parent / "recommendation_outcome_versions.local" / (digest + ".csv")


def _retain(outcomes: Path, raw: bytes) -> str:
    digest = hashlib.sha256(raw).hexdigest()
    path = _version(outcomes, digest)
    if path.exists():
        if sha256_file(path) != digest:
            raise ValueError("retained_outcome_revision_changed")
    else:
        atomic_write_text(path, raw.decode("utf-8"))
    return digest


def retain_previous(outcomes: Path) -> str | None:
    return _retain(outcomes, outcomes.read_bytes()) if outcomes.exists() else None


def record(history: Path, previous: str | None, correction: dict) -> None:
    directory = _directory(history)
    identity = canonical_sha256(correction)
    path = directory / (identity + ".json")
    if path.exists():
        if read_json(path)["correction"] != correction:
            raise ValueError("retained_close_correction_changed")
        return
    atomic_write_json(path, {"correction": correction, "previous_results_sha256": previous})


def pending(history: Path):
    directory = _directory(history)
    for path in sorted(directory.glob("*.json")):
        if (directory / "result_links" / path.name).exists():
            continue
        event = read_json(path)
        change = event["correction"]
        if path.stem != canonical_sha256(change):
            raise ValueError("retained_close_correction_changed")
        if change["applied"]:
            yield path, event


def _affected(rows: list[dict], ticker: str, day: str) -> dict:
    affected = {}
    for row in rows:
        start = row.get("forecast_origin_session") or row.get("recommendation_session", "")
        end = row.get("evaluation_session", "")
        if ((row.get("ticker") == ticker and start <= day <= end)
                or (ticker in {"SPY", "QQQ"} and day in {start, end})):
            key = row["snapshot_id"], row["horizon_sessions"]
            if key in affected:
                raise ValueError("ambiguous_corrected_result_identity")
            affected[key] = row.get("result_id") or canonical_sha256(row)
    return affected


def prepare(history: Path, outcomes: Path, fieldnames: list[str], rows: list[dict]) -> None:
    events = list(pending(history))
    if not events:
        return
    effective = {(r["market_session"], r["ticker"]): r for r in read_csv(history)}
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=fieldnames, extrasaction="ignore", lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    current = _retain(outcomes, buffer.getvalue().encode())
    previous_rows = {}
    for path, event in events:
        observed = event["correction"]["observation"]
        ticker, day = observed["ticker"], observed["market_session"]
        if effective.get((day, ticker)) != observed:
            raise ValueError("correction_not_in_effective_history")
        previous = event["previous_results_sha256"]
        if previous and previous not in previous_rows:
            source = _version(outcomes, previous)
            if sha256_file(source) != previous:
                raise ValueError("retained_outcome_revision_changed")
            previous_rows[previous] = read_csv(source)
        before = _affected(previous_rows.get(previous, []), ticker, day)
        after = _affected(rows, ticker, day)
        receipt = {"schema_version": "recommendation_correction_result_link_v1",
                   "correction_id": path.stem, "ticker": ticker, "market_session": day,
                   "previous_results_sha256": previous, "current_results_sha256": current,
                   "affected_results": [
                       {"snapshot_id": key[0], "horizon_sessions": key[1],
                        "previous_result_id": before.get(key), "current_result_id": after.get(key)}
                       for key in sorted(before.keys() | after.keys())]}
        prepared = path.parent / "prepared" / path.name
        if prepared.exists() and read_json(prepared) != receipt:
            raise ValueError("prepared_correction_result_changed")
        atomic_write_json(prepared, receipt)


def finish(history: Path, outcomes: Path) -> None:
    directory = _directory(history)
    verified = set()
    active = None
    for path in sorted((directory / "prepared").glob("*.json")):
        receipt = read_json(path)
        if receipt["correction_id"] != path.stem:
            raise ValueError("prepared_correction_id_changed")
        current = receipt["current_results_sha256"]
        source = _version(outcomes, current)
        if current not in verified:
            if sha256_file(source) != current:
                raise ValueError("retained_outcome_revision_changed")
            verified.add(current)
        if active is None and outcomes.exists():
            active = sha256_file(outcomes)
        if active != current:
            if active != receipt["previous_results_sha256"]:
                raise ValueError("outcomes_changed_during_correction_recovery")
            atomic_write_text(outcomes, source.read_bytes().decode("utf-8"))
            active = current
        target = directory / "result_links" / path.name
        target.parent.mkdir(parents=True, exist_ok=True)
        os.replace(path, target)
