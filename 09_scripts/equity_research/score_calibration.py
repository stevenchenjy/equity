"""Prospective descriptive score evidence using the five-session forward close."""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date, datetime
from pathlib import Path
from statistics import mean

from daily_common import ET, canonical_sha256, read_csv, sha256_file
from track_recommendation_outcomes import number

VERSION = "prospective_score_calibration_v2"
HORIZON = 5


def technical_observations(root: Path, decision: dict, session: str) -> dict:
    """Use the screen function only on the candidate row matching the published quote."""
    from score_candidates import FORMULA_VERSION, score_row
    data = root / "03_source_data/equity_research"
    market = data / "market_data_snapshot.csv"
    binding = decision.get("capital_decision", {}).get("source_bindings", {}).get(str(market.relative_to(root)))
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
        if quote.get("market_session_date") != session or any(candidate.get(k) != v for k, v in quote.items()):
            continue
        scored = score_row(candidate, expected_market_session=session)
        if scored["action_label"] != "insufficient_data":
            result[ticker] = {"score": float(scored["total_score"]), "formula": FORMULA_VERSION,
                              "inputs": candidate, "quote_set_sha256": binding}
    return result


def calibration(snapshots: list[dict], outcomes: list[dict], cutoff: date) -> dict:
    """The cutoff excludes that day's closes and new observations, so a date needs no assumed close time."""
    observations = {}
    observation_dates = {}
    scored_outcomes = set()
    missing = Counter()
    groups = defaultdict(list)
    for row in snapshots:
        stamp = row.get("created_at", "")
        try:
            clock = datetime.fromisoformat(stamp)
            if clock.tzinfo is None:
                raise ValueError("unverified clock")
        except (ValueError, TypeError):
            missing["unverified_snapshot_clock"] += 1
            continue
        if clock.astimezone(ET).date() < cutoff:
            observations[row["snapshot_id"]] = row
            observation_dates[row["snapshot_id"]] = clock.astimezone(ET).date().isoformat()
    eligible = {}
    for row in outcomes:
        if (row.get("horizon_sessions") == str(HORIZON) and row.get("primary_observation") == "yes"
                and row.get("snapshot_id") in observations and row.get("evaluation_session", "") < cutoff.isoformat()
                and row.get("forecast_origin_session") and row["forecast_origin_session"] < row["evaluation_session"]):
            eligible[row["snapshot_id"]] = row
    for identity, snapshot in observations.items():
        scores = snapshot.get("prospective_scores", {})
        if not scores:
            missing["no_contemporaneous_score"] += 1
            continue
        outcome = eligible.get(identity)
        if not outcome:
            missing["pending_missing_or_duplicate_forward_window"] += 1
            continue
        relative = number(outcome.get("spy_relative_return_pct"))
        if relative is None:
            missing["unverified_benchmark"] += 1
            continue
        for name, capture in scores.items():
            score = number(capture.get("score"))
            if score is None or not 0 <= score <= 10:
                continue
            scored_outcomes.add(identity)
            lower = min(8, 2 * int(score // 2))
            basis = ("corporate_actions_checked" if outcome.get("corporate_action_review_required") == "no"
                     else "raw_price_provisional")
            key = (name, capture["formula"], snapshot["classification"], lower, basis)
            groups[key].append((outcome["forecast_origin_session"], outcome["evaluation_session"],
                                snapshot["ticker"], relative))
        if identity not in scored_outcomes:
            missing["no_valid_score_value"] += 1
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
        bands.append({"score": name, "formula": formula, "decision": decision, "band_lower": lower,
                      "band_upper": lower + 2, "price_basis": basis, "observations": len(rows), "distinct_issuers": len({r[2] for r in rows}),
                      "forward_window_period": [min(r[0] for r in rows), max(r[1] for r in rows)],
                      "nonoverlapping_windows": len(blocks), "mean_block_spy_excess_pct": round(mean(blocks), 4),
                      "block_range_pct": [round(min(blocks), 4), round(max(blocks), 4)]})
    dates = sorted(observation_dates.values())
    coverage = {"scored_outcome_snapshots": len(scored_outcomes),
                "missing_scored_outcome_pct": round(100 * (len(observations) - len(scored_outcomes)) / len(observations), 2) if observations else None}
    report = {"sample_period_et": [dates[0], dates[-1]] if dates else [], "coverage": coverage,
              "version": VERSION, "cutoff_exclusive_et": cutoff.isoformat(), "horizon_sessions": HORIZON,
              "benchmark": "SPY matched price change", "snapshots_in_scope": len(observations),
              "excluded": dict(missing), "bands": bands, "status": "descriptive_only" if bands else "awaiting_qualified_outcomes",
              "costs": "gross price changes; no executions, turnover or trading costs observed",
              "uncertainty": "Observed ranges across non-overlapping windows. Repeated issuers and common market exposures preclude independent-trial confidence claims."}
    report["result_sha256"] = canonical_sha256(report)
    return report


def retain_calibration(root: Path, snapshots: list[dict], outcomes: list[dict], cutoff: date) -> dict:
    """Keep the row projection used in this dated evaluation, including unresolved observations."""
    import gzip
    import json
    import os
    import tempfile
    snapshot_keys = ("snapshot_id", "created_at", "classification", "ticker", "prospective_scores")
    outcome_keys = ("snapshot_id", "horizon_sessions", "primary_observation", "forecast_origin_session",
                    "evaluation_session", "spy_relative_return_pct", "corporate_action_review_required")
    # Future rows are excluded at evaluation time. Bind the exact observed inputs for a later replay.
    inputs = {"snapshots": [{k: row[k] for k in snapshot_keys if k in row} for row in snapshots],
              "outcomes": [{k: row[k] for k in outcome_keys if k in row} for row in outcomes],
              "cutoff": cutoff.isoformat(), "method_sha256": sha256_file(Path(__file__))}
    result = calibration(inputs["snapshots"], inputs["outcomes"], cutoff)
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
    result = calibration(inputs["snapshots"], inputs["outcomes"], date.fromisoformat(inputs["cutoff"]))
    if result != packet["result"]:
        raise ValueError("score_calibration_replay_disagrees")
    return result


if __name__ == "__main__":
    import argparse
    import json
    parser = argparse.ArgumentParser(description="Replay the original prospective score observations")
    parser.add_argument("--replay", type=Path, required=True)
    print(json.dumps(replay(parser.parse_args().replay), indent=2))
