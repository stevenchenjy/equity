"""Prospective descriptive score evidence using the five-session forward close."""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date, datetime, time, timedelta
from pathlib import Path
from statistics import mean

from daily_common import (
    ET,
    canonical_sha256,
    is_us_market_session_date,
    latest_published_market_session,
    market_session_close,
    now_et,
    read_csv,
    read_json,
    sha256_file,
)
from track_recommendation_outcomes import number

VERSION = "prospective_score_calibration_v4"
HORIZON = 5


def technical_observations(root: Path, decision: dict, session: str) -> dict:
    """Use the screen function only on the candidate row matching the published quote."""
    from score_candidates import FORMULA_VERSION, score_row

    data = root / "03_source_data/equity_research"
    market = data / "market_data_snapshot.csv"
    binding = (
        decision.get("capital_decision", {}).get("source_bindings", {}).get(str(market.relative_to(root)))
    )
    gate = decision.get("market_gate", {})
    if gate.get("expected_market_session") != session or gate.get("complete_close_verified") is not True:
        return {}
    if not binding or not market.is_file() or sha256_file(market) != binding:
        return {}
    quotes = {r["ticker"]: r for r in read_csv(market)}
    candidates = data / "candidates_with_market_data.csv"
    if not candidates.is_file():
        return {}
    result = {}
    for candidate in read_csv(candidates):
        ticker = candidate["ticker"]
        quote = quotes.get(ticker, {})
        if quote.get("market_session_date") != session or any(
            candidate.get(k) != v for k, v in quote.items()
        ):
            continue
        scored = score_row(candidate, expected_market_session=session)
        if scored["action_label"] != "insufficient_data":
            result[ticker] = {
                "score": float(scored["total_score"]),
                "formula": FORMULA_VERSION,
                "inputs": candidate,
                "quote_set_sha256": binding,
            }
    return result


def aware_clock(value):
    parsed = datetime.fromisoformat(str(value))
    if parsed.utcoffset() is None:
        raise ValueError("Timezone required")
    return parsed.astimezone(ET)


def forward_window(created):
    days = []
    day = created.date()
    while len(days) <= HORIZON:
        day += timedelta(days=1)
        if is_us_market_session_date(day):
            days.append(day.isoformat())
    return days


def verified_native_outcomes(root, snapshots, outcomes, as_of=None):
    """Recover the availability clock only when the exact retained source rows still agree."""
    history = read_csv(root / "03_source_data/equity_research/market_close_history.local.csv")
    by_key = {(row["ticker"], row["market_session"]): row for row in history}
    snapshots = {row["snapshot_id"]: row for row in snapshots if row.get("prospective_scores")}
    verified = []
    for outcome in outcomes:
        snapshot = snapshots.get(outcome.get("snapshot_id"))
        if not snapshot or outcome.get("horizon_sessions") != str(HORIZON):
            continue
        try:
            days = forward_window(aware_clock(snapshot["created_at"]))
            if (outcome["forecast_origin_session"], outcome["evaluation_session"]) != (days[0], days[-1]):
                continue
            issuer = [by_key[snapshot["ticker"], day] for day in days]
            benchmarks = [
                by_key.get((symbol, day)) for symbol in ("SPY", "QQQ") for day in (days[0], days[-1])
            ]
            if not all(benchmarks[:2]):
                continue
            observations = issuer + benchmarks
            digests = [canonical_sha256(row) if row else None for row in observations]
            digest = canonical_sha256([canonical_sha256(snapshot), *digests])
            if digest != outcome.get("input_observations_sha256"):
                continue
            clocks = [aware_clock(row["data_timestamp"]) for row in observations if row]
            if any(
                aware_clock(row["data_timestamp"])
                < market_session_close(date.fromisoformat(row["market_session"]))
                for row in observations
                if row
            ):
                continue
        except (KeyError, ValueError, TypeError):
            continue
        witnessed = now_et()
        if max(clocks) > witnessed or (as_of is not None and witnessed > as_of):
            continue
        verified.append({
            **outcome,
            "available_at": witnessed.isoformat(),
            "price_evidence": {
                "availability_basis": "current_read_of_hash_verified_native_rows",
                "latest_provider_record_at": max(clocks).isoformat(),
                "verified_at": witnessed.isoformat(),
                "input_observations_sha256": digest,
            },
        })
    return verified


def recovered_prices(root, snapshots, outcomes, cutoff, as_of=None):
    """Use a verified later observation of missing closes. Never re-create a missing decision."""
    import market_backup

    quote_path = root / "03_source_data/equity_research/market_data_snapshot.csv"
    if not quote_path.is_file() or not (root / market_backup.CURRENT).is_file():
        return []
    rows = read_csv(quote_path)
    symbols = [row["ticker"] for row in rows]
    try:
        pointer_path = root / market_backup.CURRENT
        pointer_hash = sha256_file(pointer_path)
        pointer = read_json(pointer_path)
        bundle = market_backup.load_baseline(root, symbols)
        history_sha = pointer["history_sha256"]
        snapshot_hash = sha256_file(quote_path)
        if bundle.get("snapshot_sha256") != snapshot_hash:
            return []
        source_clock = aware_clock(bundle["generated_at"])
        published = market_backup.publication_clock(
            root, pointer_sha256=pointer_hash, snapshot_sha256=snapshot_hash
        )
        if published is None and (pointer.get("publication_id") or
                                  any((root / market_backup.REL / "publications").glob("*/receipt.json"))):
            return []
        if sha256_file(pointer_path) != pointer_hash:
            return []
        witnessed = now_et()
        observed = published or witnessed
        if source_clock > observed or observed > witnessed or (as_of is not None and observed > as_of):
            return []
    except (KeyError, OSError, TypeError, ValueError):
        return []
    bars = {
        symbol: {bar["session_date"]: number(bar.get("close")) for bar in series["bars"]}
        for symbol, series in bundle["tickers"].items()
    }
    resolved = {
        row["snapshot_id"]
        for row in outcomes
        if row.get("horizon_sessions") == str(HORIZON)
        and number(row.get("spy_relative_return_pct")) is not None
    }
    supplementary = []
    for snapshot in snapshots:
        if not snapshot.get("prospective_scores") or snapshot["snapshot_id"] in resolved:
            continue
        try:
            days = forward_window(aware_clock(snapshot["created_at"]))
        except (KeyError, ValueError, TypeError):
            continue
        symbol = snapshot["ticker"]
        if days[-1] >= cutoff.isoformat() or days[-1] > bundle["market_session"]:
            continue
        prices = [[day, bars.get(symbol, {}).get(day), bars.get("SPY", {}).get(day)] for day in days]
        if any(px is None or px <= 0 for row in prices for px in row[1:]):
            continue
        _, start, start_spy = prices[0]
        _, end, end_spy = prices[-1]
        supplementary.append(
            {
                "snapshot_id": snapshot["snapshot_id"],
                "ticker": symbol,
                "horizon_sessions": str(HORIZON),
                "forecast_origin_session": days[0],
                "evaluation_session": days[-1],
                "spy_relative_return_pct": round(100 * (end / start - end_spy / start_spy), 4),
                "corporate_action_review_required": "yes",
                "available_at": observed.isoformat(),
                "price_evidence": {
                    "history_sha256": history_sha,
                    "pointer_sha256": pointer_hash,
                    "snapshot_sha256": snapshot_hash,
                    "collection_started_at": bundle.get("collection_started_at") or source_clock.isoformat(),
                    "source_reported_at": source_clock.isoformat(),
                    "published_at": published.isoformat() if published else None,
                    "verified_at": witnessed.isoformat(),
                    "availability_basis": "hash_bound_published_receipt" if published else "current_read_of_verified_bundle",
                    "data_source": bundle["data_source"],
                    "origin_through_maturity_closes": prices,
                    "method": "subsequently_observed_raw_close_history",
                },
            }
        )
    return supplementary


def calibration(snapshots: list[dict], outcomes: list[dict], cutoff: date, as_of=None, evaluated_at=None) -> dict:
    """Seal issuer/score cohorts by time before examining outcomes. Compare exact exchange closes."""
    as_of = as_of or datetime.combine(cutoff, time.min, ET)
    observations, observation_dates, cohorts = {}, {}, {}
    missing = Counter()
    groups = defaultdict(list)
    for row in snapshots:
        try:
            clock = aware_clock(row.get("created_at"))
        except (ValueError, TypeError):
            missing["unverified_snapshot_clock"] += 1
            continue
        if clock.date() < cutoff and clock <= as_of:
            observations[row["snapshot_id"]] = row
            observation_dates[row["snapshot_id"]] = clock.date().isoformat()
    selectors = sorted(observations.values(), key=lambda r: (aware_clock(r["created_at"]), r["snapshot_id"]))
    for row in selectors:
        scores = row.get("prospective_scores", {})
        if not isinstance(scores, dict) or not scores:
            missing["no_contemporaneous_score"] += 1
            continue
        if row["ticker"] == "SPY":
            missing["benchmark_self_comparison"] += 1
            continue
        observed = aware_clock(row["created_at"])
        days = forward_window(observed)
        qualified = False
        for name, capture in scores.items():
            if not isinstance(capture, dict):
                continue
            score = number(capture.get("score"))
            if score is None or not 0 <= score <= 10 or not capture.get("formula"):
                continue
            try:
                seal = aware_clock(capture.get("captured_at", row["created_at"]))
                if seal > observed or seal.date() >= date.fromisoformat(days[0]):
                    continue
                if name == "technical" and capture.get("inputs"):
                    inputs = capture["inputs"]
                    if (
                        inputs.get("market_session_date")
                        != latest_published_market_session(observed).isoformat()
                        or aware_clock(inputs["data_timestamp"]) > seal
                    ):
                        continue
            except (KeyError, ValueError, TypeError):
                continue
            key = (row["ticker"], days[0], name, capture["formula"])
            if key not in cohorts:
                cohorts[key] = (row, days[-1], score, seal)
                qualified = True
        if not qualified:
            missing["duplicate_or_invalid_original_score"] += 1
    by_id = defaultdict(list)
    for row in outcomes:
        if row.get("horizon_sessions") == str(HORIZON):
            by_id[row["snapshot_id"]].append(row)
    scored_outcomes = set()
    matched = []
    for (symbol, origin, name, formula), (snapshot, target, score, seal) in cohorts.items():
        key = snapshot["snapshot_id"]
        candidates = [
            r
            for r in by_id.get(key, [])
            if r.get("forecast_origin_session") == origin
            and r.get("evaluation_session") == target
            and target < cutoff.isoformat()
            and r.get("ticker") == symbol
        ]
        if len(candidates) != 1:
            missing["pending_missing_or_duplicate_forward_window"] += 1
            continue
        outcome = candidates[0]
        try:
            available = aware_clock(outcome.get("available_at"))
            if available > as_of or available < market_session_close(date.fromisoformat(target)):
                raise ValueError
        except (TypeError, ValueError):
            missing["unverified_outcome_availability"] += 1
            continue
        relative = number(outcome.get("spy_relative_return_pct"))
        if relative is None:
            missing["unverified_benchmark"] += 1
            continue
        scored_outcomes.add(key)
        lower = min(8, 2 * int(score // 2))
        basis = (
            "corporate_actions_checked"
            if outcome.get("corporate_action_review_required") == "no"
            else "raw_price_provisional"
        )
        groups[name, formula, snapshot["classification"], lower, basis].append(
            (origin, target, symbol, relative)
        )
        matched.append(
            {
                "ticker": symbol,
                "snapshot_id": key,
                "score": name,
                "formula": formula,
                "value": score,
                "captured_at": seal.isoformat(),
                "forecast_origin_session": origin,
                "evaluation_session": target,
                "spy_excess_pct": relative,
                "outcome_available_at": outcome.get("available_at"),
                "price_evidence": outcome.get("price_evidence") or outcome.get("input_observations_sha256"),
            }
        )
    bands = []
    for (name, formula, decision, lower, basis), rows in sorted(groups.items()):
        # Non-overlapping date blocks. Cross-sectional names share market exposure.
        by_window = defaultdict(list)
        for origin, end, ticker, relative in rows:
            by_window[origin, end].append(relative)
        last_end = ""
        blocks = []
        for (origin, end), returns in sorted(by_window.items()):
            if origin >= last_end:
                blocks.append(mean(returns))
                last_end = end
        bands.append(
            {
                "score": name,
                "formula": formula,
                "decision": decision,
                "band_lower": lower,
                "band_upper": lower + 2,
                "price_basis": basis,
                "observations": len(rows),
                "distinct_issuers": len({r[2] for r in rows}),
                "forward_window_period": [min(r[0] for r in rows), max(r[1] for r in rows)],
                "nonoverlapping_windows": len(blocks),
                "mean_block_spy_excess_pct": round(mean(blocks), 4),
                "block_range_pct": [round(min(blocks), 4), round(max(blocks), 4)],
            }
        )
    dates = sorted(observation_dates.values())
    coverage = {
        "sealed_score_cohorts": len(cohorts),
        "matched_score_cohorts": len(matched),
        "captured_score_snapshots": sum(bool(r.get("prospective_scores")) for r in observations.values()),
        "scored_outcome_snapshots": len(scored_outcomes),
        "missing_scored_outcome_pct": round(
            100 * (len(observations) - len(scored_outcomes)) / len(observations), 2
        )
        if observations
        else None,
    }
    report = {
        "sample_period_et": [dates[0], dates[-1]] if dates else [],
        "coverage": coverage,
        "version": VERSION,
        "cutoff_exclusive_et": cutoff.isoformat(),
        "evidence_cutoff_at": as_of.isoformat(),
        "evaluated_at": (evaluated_at or as_of).isoformat(),
        "horizon_sessions": HORIZON,
        "benchmark": "SPY matched price change",
        "snapshots_in_scope": len(observations),
        "excluded": dict(missing),
        "matches": matched,
        "bands": bands,
        "status": "descriptive_only" if bands else "awaiting_qualified_outcomes",
        "costs": "gross price changes; no executions, turnover or trading costs observed",
        "uncertainty": "Observed ranges across non-overlapping windows. Repeated issuers and common market exposures preclude independent-trial confidence claims.",
    }
    report["result_sha256"] = canonical_sha256(report)
    return report


def retain_calibration(root: Path, snapshots: list[dict], outcomes: list[dict], cutoff: date) -> dict:
    """Keep the row projection used in this dated evaluation, including unresolved observations."""
    import gzip
    import json
    import os
    import tempfile

    snapshot_keys = ("snapshot_id", "created_at", "classification", "ticker", "prospective_scores")
    outcome_keys = (
        "snapshot_id",
        "ticker",
        "available_at",
        "input_observations_sha256",
        "price_evidence",
        "horizon_sessions",
        "primary_observation",
        "forecast_origin_session",
        "evaluation_session",
        "spy_relative_return_pct",
        "corporate_action_review_required",
    )
    # Future rows are excluded at evaluation time. Bind the exact observed inputs for a later replay.
    historical_cutoff = datetime.combine(cutoff, time.min, ET) if now_et().date() != cutoff else None
    outcomes = verified_native_outcomes(root, snapshots, outcomes, historical_cutoff)
    outcomes.extend(recovered_prices(root, snapshots, outcomes, cutoff, historical_cutoff))
    evaluated_at = now_et()
    as_of = historical_cutoff or evaluated_at
    inputs = {
        "as_of": as_of.isoformat(),
        "evaluated_at": evaluated_at.isoformat(),
        "snapshots": [{k: row[k] for k in snapshot_keys if k in row} for row in snapshots],
        "outcomes": [{k: row[k] for k in outcome_keys if k in row} for row in outcomes],
        "cutoff": cutoff.isoformat(),
        "method_sha256": sha256_file(Path(__file__)),
    }
    result = calibration(inputs["snapshots"], inputs["outcomes"], cutoff, as_of, evaluated_at)
    packet = {"inputs": inputs, "result": result}
    digest = canonical_sha256(packet)
    dest = root / "08_reviews/score_calibration.local" / (digest + ".json.gz")
    dest.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if dest.exists():
        with gzip.open(dest, "rt", encoding="utf-8") as f:
            if canonical_sha256(json.load(f)) != digest:
                raise ValueError("score_calibration_archive_integrity_error")
    else:
        with tempfile.NamedTemporaryFile(dir=dest.parent, delete=False) as tmp:
            try:
                with gzip.GzipFile(fileobj=tmp, mode="wb", mtime=0) as bundle:
                    bundle.write(json.dumps(packet, separators=(",", ":")).encode())
                tmp.flush()
                os.fsync(tmp.fileno())
                try:
                    os.link(tmp.name, dest)
                except FileExistsError:
                    with gzip.open(dest, "rt", encoding="utf-8") as f:
                        if canonical_sha256(json.load(f)) != digest:
                            raise ValueError("score_calibration_archive_integrity_error")
            finally:
                os.unlink(tmp.name)
    return {**result, "replay_packet": str(dest.relative_to(root)), "packet_sha256": digest}


def replay(path: Path) -> dict:
    import gzip
    import json

    with gzip.open(path, "rt", encoding="utf-8") as f:
        packet = json.load(f)
    if path.name != canonical_sha256(packet) + ".json.gz":
        raise ValueError("score_calibration_archive_integrity_error")
    inputs = packet["inputs"]
    if inputs["method_sha256"] != sha256_file(Path(__file__)):
        raise ValueError("score_calibration_requires_original_method_revision")
    result = calibration(
        inputs["snapshots"],
        inputs["outcomes"],
        date.fromisoformat(inputs["cutoff"]),
        aware_clock(inputs["as_of"]),
        aware_clock(inputs["evaluated_at"]),
    )
    if result != packet["result"]:
        raise ValueError("score_calibration_replay_disagrees")
    return result


if __name__ == "__main__":
    import argparse
    import json

    parser = argparse.ArgumentParser(description="Replay the original prospective score observations")
    parser.add_argument("--replay", type=Path, required=True)
    print(json.dumps(replay(parser.parse_args().replay), indent=2))
