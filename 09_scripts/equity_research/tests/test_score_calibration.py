import gzip
import json
import tempfile
import unittest
from datetime import date
from pathlib import Path

from _support import PROJECT_ROOT
from score_calibration import calibration, replay, retain_calibration, technical_observations


class ProspectiveCalibrationTests(unittest.TestCase):
    def test_future_rows_and_overlapping_windows_do_not_inflate_review(self):
        def snapshot(key, ticker):
            return {"created_at": "2026-09-01T12:00:00-04:00", "snapshot_id": key, "ticker": ticker,
                    "classification": "WATCH", "prospective_scores": {"conviction": {"score": 8.4, "formula": "fixture"}}}
        def outcome(key, start, end, relative):
            return {"snapshot_id": key, "primary_observation": "yes", "horizon_sessions": "5",
                    "forecast_origin_session": start, "evaluation_session": end,
                    "spy_relative_return_pct": str(relative), "corporate_action_review_required": "no"}
        snapshots = [snapshot("a", "ABC"), snapshot("b", "DEF"), snapshot("c", "ABC")]
        outcomes = [outcome("a", "2026-09-02", "2026-09-09", 1), outcome("b", "2026-09-02", "2026-09-09", 3),
                    outcome("c", "2026-09-03", "2026-09-10", 20)]
        cutoff = date(2026, 9, 11)
        result = calibration(snapshots, outcomes, cutoff)
        band = result["bands"][0]
        self.assertEqual((band["nonoverlapping_windows"], band["distinct_issuers"], band["mean_block_spy_excess_pct"]), (1, 2, 2))
        self.assertEqual(result["sample_period_et"], ["2026-09-01", "2026-09-01"])
        self.assertEqual(result["coverage"]["scored_outcome_snapshots"], 3)
        self.assertEqual(result["coverage"]["missing_scored_outcome_pct"], 0)
        self.assertEqual(band["forward_window_period"], ["2026-09-02", "2026-09-10"])
        future = dict(snapshot("later", "XYZ"), created_at="2026-09-11T09:35:00-04:00")
        self.assertEqual(calibration([*snapshots, future], [*outcomes, outcome("later", "2026-09-14", "2026-09-21", 100)], cutoff), result)
        outcomes[0]["corporate_action_review_required"] = "yes"
        self.assertEqual({r["price_basis"] for r in calibration(snapshots, outcomes, cutoff)["bands"]},
                         {"raw_price_provisional", "corporate_actions_checked"})

    def test_packet_replays_without_current_prices_and_detects_replaced_bytes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            rows = [{"created_at": "2026-09-01T10:00:00-04:00", "snapshot_id": "legacy", "ticker": "A"}]
            cutoff = date(2026, 9, 11)
            summary = retain_calibration(root, rows, [], cutoff)
            path = root / summary["replay_packet"]
            with gzip.open(path, "rt") as f:
                packet = json.load(f)
            self.assertEqual(packet["result"], calibration(packet["inputs"]["snapshots"], packet["inputs"]["outcomes"], cutoff))
            self.assertEqual(replay(path), packet["result"])
            self.assertEqual(summary["coverage"]["missing_scored_outcome_pct"], 100)
            self.assertEqual(calibration([], [], cutoff)["coverage"]["missing_scored_outcome_pct"], None)
            self.assertEqual(summary["excluded"], {"no_contemporaneous_score": 1})
            with gzip.open(path, "wt") as f:
                json.dump({}, f)
            with self.assertRaisesRegex(ValueError, "integrity"):
                retain_calibration(root, rows, [], cutoff)

    def test_technical_observation_needs_a_bound_canonical_snapshot(self):
        self.assertEqual(technical_observations(PROJECT_ROOT, {}, "2026-09-01"), {})
