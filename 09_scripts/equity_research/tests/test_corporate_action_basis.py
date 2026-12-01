from datetime import datetime
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from _support import SCRIPT_DIR  # noqa: F401
import daily_common as dc
import track_recommendation_outcomes as track


class CorrectedBasisTests(unittest.TestCase):
    def test_equal_price_changed_basis_records_revision_and_withholds_mixed_horizon(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            with patch.multiple(track, MARKET_SNAPSHOT_PATH=root/"prices.csv", HISTORY_PATH=root/"history.csv",
                                OUTCOME_PATH=root/"results.csv", SNAPSHOT_PATH=root/"snapshots.jsonl"):
                track.append_jsonl(track.SNAPSHOT_PATH, dict(snapshot_id="s", ticker="AMD", market_session="2026-11-23",
                                                             created_at="2026-11-23T18:00:00-05:00"))
                def write(day, basis, hour):
                    row=dict(ticker="AMD", last_price="100", data_quality_label="ok", data_source="source",
                             data_timestamp=f"2026-11-{day}T{hour}:00:00-05:00", market_session_date=f"2026-11-{day}",
                             price_basis=basis)
                    dc.atomic_write_csv(track.MARKET_SNAPSHOT_PATH,list(row),[row])
                    history,_=track.update_history()
                    return track.evaluate(history)
                write('24','reported_raw_close',17)
                initial=write('25','reported_raw_close',17)
                self.assertEqual(len(initial), 1)
                self.assertEqual(write('25','split_adjusted_close',18), [])
                links=list((root/"market_close_corrections.local/result_links").glob("*.json"))
                self.assertEqual(len(links), 1)
                receipt=dc.read_json(links[0]);self.assertEqual(receipt["affected_results"][0]["previous_result_id"],initial[0]["result_id"])
                self.assertIsNone(receipt["affected_results"][0]["current_result_id"])
                self.assertEqual(dc.read_csv(track.HISTORY_PATH)[-1]["price_basis"],"split_adjusted_close")
                self.assertEqual(write('25','split_adjusted_close',19), [])
                self.assertEqual(len(list((root/"market_close_corrections.local/result_links").glob("*.json"))),1)
