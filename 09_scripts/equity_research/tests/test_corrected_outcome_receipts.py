import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from _support import SCRIPT_DIR  # noqa: F401
import daily_common as dc
import track_recommendation_outcomes as tracker


class OutcomeCorrectionReceiptTests(unittest.TestCase):
    def test_retry_binds_previous_and_current_results_for_ticker_and_benchmark(self):
        for interruption in ("none", "history", "outcomes"):
            with self.subTest(interruption=interruption), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                with patch.multiple(tracker, HISTORY_PATH=root/"history.csv", MARKET_SNAPSHOT_PATH=root/"quotes.csv",
                                    OUTCOME_PATH=root/"results.csv", SNAPSHOT_PATH=root/"snapshots.jsonl"):
                    for ticker in ("AMD", "OTHER"):
                        tracker.append_jsonl(tracker.SNAPSHOT_PATH, {"ticker": ticker, "snapshot_id": ticker,
                            "market_session":"2026-11-23", "created_at":"2026-11-23T18:00:00-05:00"})
                    def quotes(day, prices, hour=18):
                        rows = [{"market_session_date": "2026-11-"+day, "ticker": ticker, "last_price": price,
                                 "data_source":"fixture", "data_quality_label":"ok",
                                 "data_timestamp":f"2026-11-{day}T{hour}:00:00-05:00"} for ticker, price in prices.items()]
                        dc.atomic_write_csv(tracker.MARKET_SNAPSHOT_PATH, list(rows[0]), rows)
                    for day in ("24", "25"):
                        quotes(day, {"AMD":"100", "OTHER":"100", "SPY":"100"})
                        history, _ = tracker.update_history()
                        old_results = {r["ticker"]:r for r in tracker.evaluate(history)}
                    old_digest = dc.sha256_file(tracker.OUTCOME_PATH)
                    quotes("25", {"AMD":"90", "OTHER":"100", "SPY":"98"}, 19)
                    target = tracker.HISTORY_PATH if interruption == "history" else tracker.OUTCOME_PATH
                    original_write = tracker.atomic_write_csv
                    def interrupted(path, *args, **kwargs):
                        if path == target:
                            raise KeyboardInterrupt()
                        return original_write(path, *args, **kwargs)
                    if interruption != "none":
                        with patch.object(tracker, "atomic_write_csv", side_effect=interrupted), self.assertRaises(KeyboardInterrupt):
                            history, _ = tracker.update_history()
                            tracker.evaluate(history)
                        # The interrupted input may already have rolled to the next session on wake.
                        quotes("27", {"OTHER":"101"})
                    history, _ = tracker.update_history()
                    new_results = tracker.evaluate(history)
                    directory = root/"market_close_corrections.local"
                    files = sorted((directory/"result_links").glob("*.json"))
                    self.assertEqual(len(files), 2)
                    receipts = {json.loads(p.read_text())["ticker"]:json.loads(p.read_text()) for p in files}
                    self.assertEqual({r["snapshot_id"] for r in receipts["AMD"]["affected_results"]}, {"AMD"})
                    self.assertEqual({r["snapshot_id"] for r in receipts["SPY"]["affected_results"]}, {"AMD","OTHER"})
                    for receipt in receipts.values():
                        self.assertEqual(receipt["previous_results_sha256"], old_digest)
                        self.assertEqual(receipt["market_session"], "2026-11-25")
                        version = root/"recommendation_outcome_versions.local"/(receipt["current_results_sha256"]+".csv")
                        self.assertEqual(dc.sha256_file(version), receipt["current_results_sha256"])
                        self.assertNotEqual(receipt["current_results_sha256"], old_digest)
                        revised = {r["snapshot_id"]: r for r in dc.read_csv(version) if r["horizon_sessions"]=="1"}
                        for row in receipt["affected_results"]:
                            self.assertEqual(row["previous_result_id"], old_results[row["snapshot_id"]]["result_id"])
                            self.assertEqual(row["current_result_id"], revised[row["snapshot_id"]]["result_id"])
                    self.assertTrue(any(r["absolute_return_pct"]=="-10.0000" for r in new_results))
                    before = [p.read_bytes() for p in files]
                    tracker.evaluate(tracker.update_history()[0])
                    self.assertEqual([p.read_bytes() for p in files], before)
