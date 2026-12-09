from datetime import date, datetime
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from _support import SCRIPT_DIR  # noqa: F401
import market_data_adapter as adapter
from daily_common import ET
from market_evidence_clock import close_stamp, observed_clock


def raw(moment, price):
    return {"t": int(moment.timestamp()*1000), "o": price, "c": price, "h": price, "l": price, "v": 12}


def normalize(values, first, last):
    return adapter._normalized_bars(
        {"status": "DELAYED", "adjusted": False, "ticker": "QQQ", "resultsCount": len(values), "results": values},
        ticker="QQQ", start_date=first, end_date=last)


class TradeDateTests(unittest.TestCase):
    def test_december_cutover_retains_ohlcv_and_raw_clock(self):
        values = [raw(datetime(2026,12,4,tzinfo=ET), 654.41),
                  raw(datetime(2026,12,6,21,tzinfo=ET), 644.16),
                  raw(datetime(2026,12,7,21,tzinfo=ET), 649.73)]
        bars = normalize(values, date(2026,12,4), date(2026,12,8))
        self.assertEqual([str(b["session_date"]) for b in bars], ["2026-12-04","2026-12-07","2026-12-08"])
        self.assertEqual([(b["timestamp_ms"], b["close"]) for b in bars], [(v["t"],v["c"]) for v in values])

    def test_rejects_noncanonical_origins_ranges_and_duplicate_records(self):
        for day, hour in ((6,22),(7,0),(11,21)):
            stamp = raw(datetime(2026,12,day,hour,tzinfo=ET), 100)
            with self.subTest(day=day,hour=hour), self.assertRaises(adapter.MassiveB2Error):
                normalize([stamp],date(2026,12,4),date(2026,12,15))
        valid = raw(datetime(2026,12,7,21,tzinfo=ET), 100)
        for values,last in (([valid],date(2026,12,7)),([valid,valid],date(2026,12,8))):
            with self.assertRaises(adapter.MassiveB2Error):
                normalize(values,date(2026,12,4),last)

    def test_grouped_uses_its_own_date_keyed_end_stamp(self):
        import market_discovery
        day=date(2026,12,8)
        row={**raw(datetime(2026,12,8,20,tzinfo=ET),649.73),"T":"QQQ"}
        report={"status":"DELAYED","resultsCount":1,"results":[row],"adjusted":True}
        with patch.object(market_discovery,"MIN_GROUPED_ROWS",1):
            with patch.object(market_discovery,"now_et",return_value=datetime(2026,12,8,16,30,tzinfo=ET)):
                with self.assertRaises(market_discovery.DiscoveryError):
                    market_discovery.normalize_grouped(report, day)
            with patch.object(market_discovery,"now_et",return_value=datetime(2026,12,9,10,tzinfo=ET)):
                self.assertEqual(market_discovery.normalize_grouped(report, day)["session"], str(day))
                with self.assertRaises(market_discovery.DiscoveryError):
                    market_discovery.normalize_grouped(report, date(2026,12,7))

    def test_dst_and_source_window_completion_are_independent_of_regular_close(self):
        day = date(2027,3,15)
        self.assertEqual(adapter._custom_daily_session(raw(datetime(2027,3,14,21,tzinfo=ET), 99)["t"]), day)
        self.assertFalse(adapter.daily_window_complete(day, datetime(2027,3,15,16,15,tzinfo=ET)))
        self.assertFalse(adapter.daily_window_complete(day, datetime(2027,3,15,20,14,59,tzinfo=ET)))
        self.assertTrue(adapter.daily_window_complete(day, datetime(2027,3,15,20,15,tzinfo=ET)))
        self.assertTrue(adapter.daily_window_complete(day, datetime(2027,3,16,9,tzinfo=ET)))


class MarketClockTests(unittest.TestCase):
    def test_stale_bound_snapshot_mixed_dates_and_corruption(self):
        now = datetime(2026,12,9,10,tzinfo=ET)
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            f=root/"03_source_data/equity_research/market_data_snapshot.csv"
            f.parent.mkdir(parents=True)
            header="ticker,market_session_date,data_quality_label\n"
            f.write_text(header+"QQQ,2026-12-04,ok\n")
            with patch("market_evidence_clock.verify_binding",return_value=True) as verified:
                self.assertEqual(observed_clock(root,now),{"required":"2026-12-08","latest_validated":"2026-12-04"})
                self.assertEqual(verified.call_args.kwargs["as_of"],now)
            with patch("market_evidence_clock.verify_binding",return_value=False):
                self.assertIsNone(observed_clock(root,now)["latest_validated"])
            f.write_text(header+"QQQ,2026-12-04,ok\nSPY,2026-12-08,ok\n")
            with patch("market_evidence_clock.verify_binding",return_value=True):
                self.assertIsNone(observed_clock(root,now)["latest_validated"])

    def test_final_scheduled_text_html_and_historical_version(self):
        from email_brief import _render_maintained_scheduled
        decision={"email_brief_version":"equity_direct_action_email_v5",
                  "capital_decision":{"planning_cash":500},
                  "market_gate":{"expected_market_session":"2026-12-08","observed_market_session":"2026-12-04"}}
        with (patch("email_brief.email_subject",return_value="Daily research"),
              patch("attention_email.direct_subject",return_value="Holdings"),
              patch("attention_email.direct_cards",return_value=[])):
            _,text,html=_render_maintained_scheduled(decision,{})
            for output in (text,html):
                self.assertIn("Latest validated source close: 2026-12-04. Required market session: 2026-12-08",output)
                self.assertNotIn("Source close: 2026-12-08 (not live).",output)
            del decision["market_gate"]["observed_market_session"]
            _,old_text,old_html=_render_maintained_scheduled(decision,{})
            for output in (old_text,old_html):
                self.assertIn("Source close: 2026-12-08 (not live).",output)

    def test_market_receipt_proves_completion_not_acquisition_start(self):
        import hashlib
        import json
        import market_backup as feed
        before = "2026-12-09T11:56:38-05:00"
        observed = "2026-12-09T12:03:48.100008-05:00"
        snapshot = "03_source_data/equity_research/market_data_snapshot.csv"
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            pointer = root / feed.CURRENT
            pointer.parent.mkdir(parents=True)
            pointer.write_text("{}")
            digest = hashlib.sha256(pointer.read_bytes()).hexdigest()
            journal = root / feed.REL / "publications" / "20261209T120348089622" / "receipt.json"
            journal.parent.mkdir(parents=True)
            receipt = {"status":"published","prepared_at":before,"completed_at":observed,
                       "files":[{"path":feed.CURRENT,"after_sha256":digest},
                                {"path":snapshot,"after_sha256":"a"*64}]}
            def read():
                return feed.publication_clock(root,pointer_sha256=digest,snapshot_sha256="a"*64)
            journal.write_text(json.dumps(receipt))
            self.assertEqual(read(),datetime.fromisoformat(observed))
            for status in ("prepared", "rolled_back"):
                journal.write_text(json.dumps({**receipt,"status":status}))
                self.assertIsNone(read())
            receipt["files"][1]["after_sha256"] = "b"*64
            journal.write_text(json.dumps(receipt))
            self.assertIsNone(read())

    def test_owner_date_names_the_source_and_required_session(self):
        gate={"expected_market_session":"2026-12-08","observed_market_session":"2026-12-04"}
        self.assertIn("source close: 2026-12-04. Required market session: 2026-12-08",close_stamp({"market_gate":gate}))
        self.assertIn("unavailable",close_stamp({"market_gate":{**gate,"observed_market_session":None}}))
        self.assertEqual(close_stamp({"market_gate":{**gate,"observed_market_session":"2026-12-08"}}),
                         "Validated source close: 2026-12-08 (not live).")
