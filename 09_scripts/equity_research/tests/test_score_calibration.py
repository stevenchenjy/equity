import gzip
import json
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path

from _support import PROJECT_ROOT
from daily_common import atomic_write_json, sha256_file
from score_calibration import calibration, replay, retain_calibration, technical_observations, recovered_prices


class ProspectiveCalibrationTests(unittest.TestCase):
    def test_future_rows_and_overlapping_windows_do_not_inflate_review(self):
        def snapshot(key, ticker):
            return {"created_at": "2026-09-01T12:00:00-04:00", "snapshot_id": key, "ticker": ticker,
                    "classification": "WATCH", "prospective_scores": {"conviction": {"score": 8.4, "formula": "fixture"}}}
        def outcome(key, start, end, relative):
            return {"snapshot_id": key, "ticker": {"a": "ABC", "b": "DEF", "c": "ABC", "later": "XYZ"}[key], "primary_observation": "yes", "horizon_sessions": "5",
                    "forecast_origin_session": start, "evaluation_session": end, "available_at": end + "T16:15:00-04:00",
                    "spy_relative_return_pct": str(relative), "corporate_action_review_required": "no"}
        snapshots = [snapshot("a", "ABC"), snapshot("b", "DEF"), dict(snapshot("c", "ABC"), created_at="2026-09-02T12:00:00-04:00")]
        outcomes = [outcome("a", "2026-09-02", "2026-09-10", 1), outcome("b", "2026-09-02", "2026-09-10", 3),
                    outcome("c", "2026-09-03", "2026-09-11", 20)]
        cutoff = date(2026, 9, 12)
        result = calibration(snapshots, outcomes, cutoff)
        band = result["bands"][0]
        self.assertEqual((band["nonoverlapping_windows"], band["distinct_issuers"], band["mean_block_spy_excess_pct"]), (1, 2, 2))
        self.assertEqual(result["sample_period_et"], ["2026-09-01", "2026-09-02"])
        self.assertEqual(result["coverage"]["scored_outcome_snapshots"], 3)
        self.assertEqual(result["coverage"]["missing_scored_outcome_pct"], 0)
        self.assertEqual(band["forward_window_period"], ["2026-09-02", "2026-09-11"])
        future = dict(snapshot("later", "XYZ"), created_at="2026-09-12T09:35:00-04:00")
        self.assertEqual(calibration([*snapshots, future], [*outcomes, outcome("later", "2026-09-14", "2026-09-21", 100)], cutoff), result)
        outcomes[0]["corporate_action_review_required"] = "yes"
        self.assertEqual({r["price_basis"] for r in calibration(snapshots, outcomes, cutoff)["bands"]},
                         {"raw_price_provisional", "corporate_actions_checked"})

    def test_original_frozen_score_wins_even_after_unscored_primary(self):
        cutoff = date(2026, 9, 12)
        original = {"created_at": "2026-09-01T17:00:00-04:00", "snapshot_id": "score1", "ticker": "XYZ",
                    "classification": "HOLD", "prospective_scores": {"conviction": {"score": 6, "formula": "v1"}}}
        earlier = {**original, "created_at": "2026-09-01T09:00:00-04:00",
                   "snapshot_id": "prior_unscored", "prospective_scores": {}}
        later = {**original, "created_at": "2026-09-01T18:00:00-04:00", "snapshot_id": "later"}
        outcome = {"snapshot_id": "score1", "ticker": "XYZ", "forecast_origin_session": "2026-09-02",
                   "evaluation_session": "2026-09-10", "horizon_sessions": "5", "spy_relative_return_pct": 1,
                   "primary_observation": "no", "available_at": "2026-09-11T11:00:00-04:00"}
        actual = calibration([later, original, earlier], [outcome], cutoff)
        self.assertEqual([m["snapshot_id"] for m in actual["matches"]], ["score1"])
        for invalid in [dict(outcome, ticker="ZZZ"), dict(outcome, evaluation_session="2026-09-09"),
                        dict(outcome, available_at=None), dict(outcome, available_at="2026-09-10T10:00:00-04:00"),
                        dict(outcome, available_at="2026-09-12T10:00:00-04:00"),
                        dict(outcome, spy_relative_return_pct=""), dict(outcome, snapshot_id="later")]:
            with self.subTest(outcome=invalid):
                self.assertFalse(calibration([original, later], [invalid], cutoff)["matches"])
        late_score = {**original, "prospective_scores": {"conviction": {"score": 7, "formula": "v1",
                      "captured_at": "2026-09-11T12:00:00-04:00"}}}
        self.assertFalse(calibration([late_score], [outcome], cutoff)["matches"])

    def test_later_observed_provider_bundle_uses_its_true_clock_and_content_hash(self):
        import market_backup as backup
        from test_market_backup import bundle
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "03_source_data/equity_research/market_data_snapshot.csv"
            source.parent.mkdir(parents=True)
            source.write_text("ticker\nXYZ\nSPY\n")
            history = bundle(["XYZ", "SPY"])
            value = next(bar for bar in history["tickers"]["XYZ"]["bars"] if bar["session_date"] == "2026-09-10")
            value.update(close=102., high=102.)
            pointer = backup.pointer_for(root, history, sha256_file(source))
            atomic_write_json(root / backup.CURRENT, pointer)
            original = {"created_at": "2026-09-01T17:00:00-04:00", "snapshot_id": "frozen", "ticker": "XYZ",
                        "classification": "HOLD", "prospective_scores": {"conviction": {"score": 6, "formula": "v1"}}}
            cutoff = date(2026, 10, 20)
            from unittest.mock import patch
            completed = datetime.fromisoformat("2026-10-19T08:07:00-04:00")
            witnessed = datetime.fromisoformat("2026-10-19T09:00:00-04:00")
            def capture(clock=None, publication=completed):
                as_of = datetime.fromisoformat(clock) if clock else None
                with patch.object(backup, "publication_clock", return_value=publication, create=True) as receipt, \
                        patch("score_calibration.now_et", return_value=witnessed):
                    result = recovered_prices(root, [original], [], cutoff, as_of)
                    if result:
                        receipt.assert_called_once_with(root, pointer_sha256=sha256_file(root / backup.CURRENT),
                                                       snapshot_sha256=sha256_file(source))
                    return result
            self.assertEqual(capture("2026-10-19T08:06:59-04:00"), [])
            observed = capture("2026-10-19T08:07:00-04:00")
            self.assertEqual(observed[0]["price_evidence"]["history_sha256"], pointer["history_sha256"])
            self.assertEqual(observed[0]["price_evidence"]["collection_started_at"], history["generated_at"])
            self.assertEqual(observed[0]["price_evidence"]["verified_at"], witnessed.isoformat())
            self.assertEqual(observed[0]["available_at"], completed.isoformat())
            self.assertAlmostEqual(observed[0]["spy_relative_return_pct"], (102/101-1)*100, places=4)
            self.assertEqual(len(calibration([original], observed, cutoff)["matches"]), 1)
            self.assertFalse(capture("2026-10-19T08:30:00-04:00", publication=None))
            witness = capture(publication=None)[0]
            self.assertEqual(witness["available_at"], witnessed.isoformat())
            self.assertIsNone(witness["price_evidence"]["published_at"])
            prepared = root / backup.REL / "publications/20261019T080700000000/receipt.json"
            atomic_write_json(prepared, {"status": "prepared"})
            self.assertFalse(capture(publication=None))
            source.write_text("ticker\nXYZ\n")
            self.assertFalse(capture("2026-10-19T12:00:00-04:00"))

    def test_stale_or_unverified_market_gate_cannot_seal_technical_scores(self):
        from unittest.mock import patch
        for expected, verified in [("2026-09-02", True), ("2026-09-01", False)]:
            decision = {"market_gate": {"expected_market_session": expected, "complete_close_verified": verified}}
            with patch("score_candidates.score_row", side_effect=AssertionError("stale scoring")):
                self.assertFalse(technical_observations(PROJECT_ROOT, decision, "2026-09-01"))

    def test_packet_replays_without_current_prices_and_detects_replaced_bytes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            rows = [{"created_at": "2026-09-01T10:00:00-04:00", "snapshot_id": "legacy", "ticker": "A"}]
            cutoff = date(2026, 9, 11)
            summary = retain_calibration(root, rows, [], cutoff)
            path = root / summary["replay_packet"]
            with gzip.open(path, "rt") as f:
                packet = json.load(f)
            self.assertEqual(packet["result"], calibration(packet["inputs"]["snapshots"], packet["inputs"]["outcomes"], cutoff,
                             datetime.fromisoformat(packet["inputs"]["as_of"]), datetime.fromisoformat(packet["inputs"]["evaluated_at"])))
            self.assertEqual(replay(path), packet["result"])
            self.assertEqual(summary["coverage"]["missing_scored_outcome_pct"], 100)
            self.assertEqual(calibration([], [], cutoff)["coverage"]["missing_scored_outcome_pct"], None)
            self.assertEqual(summary["excluded"], {"no_contemporaneous_score": 1})
            with gzip.open(path, "wt") as f:
                json.dump({}, f)
            with self.assertRaisesRegex(ValueError, "integrity"):
                replay(path)

    def test_technical_observation_needs_a_bound_canonical_snapshot(self):
        self.assertEqual(technical_observations(PROJECT_ROOT, {}, "2026-09-01"), {})
