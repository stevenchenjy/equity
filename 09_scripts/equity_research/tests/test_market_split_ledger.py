from contextlib import ExitStack
from datetime import date, timedelta
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

from _support import SCRIPT_DIR  # noqa: F401
import market_backup
import market_splits
import run_full_universe_market_data as market
from daily_common import atomic_write_json, read_json, sha256_file
from market_data_adapter import MassiveBasicEODClient
import test_market_backup as backup_fixture
import test_market_refresh_failure_commit as fixture


def event(ticker, session, new, old=1):
    return {"ticker": ticker, "execution_date": str(session), "split_from": old, "split_to": new,
            "adjustment_type": "forward_split" if new > old else "reverse_split"}


class SplitLedgerTests(unittest.TestCase):
    def test_paged_provider_uses_disjoint_date_partitions(self):
        start, end = date(2026, 1, 1), date(2026, 1, 4)
        urls = []
        def get(path, headers, timeout):
            urls.append(path)
            if len(urls) == 1:
                return {"status": "OK", "next_url": "https://unexpected.example/pass", "results": []}
            day = parse_qs(urlsplit(path).query)["execution_date.lte"][0]
            return {"status": "OK", "results": [event("AMD", day, 2)]}
        client = MassiveBasicEODClient("test", http_get=get, sleep=lambda _: None)
        ledger = client.fetch_split_events(start, end)
        self.assertEqual([r["execution_date"] for r in market_splits.normalize(ledger, start, end, ["AMD"])["events"]["AMD"]],
                         ["2026-01-02", "2026-01-04"])
        self.assertTrue(all(url.startswith("/stocks/v1/splits?") for url in urls))
        ledger["pages"].pop()
        with self.assertRaisesRegex(ValueError, "coverage_unverified"):
            market_splits.normalize(ledger, start, end, ["AMD"])

    def test_credential_free_extension_requires_overlap_and_retained_source(self):
        base, end = backup_fixture.BASE, backup_fixture.END
        scope = ["AMD"]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bundle = backup_fixture.bundle(scope)
            client = Mock()
            client.fetch_split_events.return_value = {"status": "OK", "results": []}
            bundle["split_ledger"] = market_splits.load(root, client, base-timedelta(weeks=52), base, scope)
            atomic_write_json(root/market_backup.CURRENT, market_backup.pointer_for(root, bundle, "a"*64))
            rows = [{"symbol": "X", "executionDate": "10/15/2026", "ratio": "1 : 20"},
                    {"symbol": "AMD", "executionDate": "10/19/2026", "ratio": "2 : 1"}]
            payload = {"status": {"rCode": 200}, "data": {"asOf": "Mon, Oct 19, 2026",
                       "headers": {"executionDate": "EFFECTIVE DATE", "ratio": "RATIO"}, "rows": rows}}
            with patch.object(market_splits, "_nasdaq_calendar", return_value=payload):
                ledger = market_splits.load(root, None, end-timedelta(weeks=52), end, scope)
                self.assertEqual(ledger["events"]["AMD"][0]["split_to"], 2)
                market_splits.verify(root, dict(bundle, market_session=str(end), split_ledger=ledger))
                rows[0]["symbol"] = "AMD"
                with self.assertRaisesRegex(ValueError, "overlap_disagreement"):
                    market_splits.load(root, None, end-timedelta(weeks=52), end, scope)

    def test_normal_refresh_publishes_economic_indicators_and_retains_raw_bars(self):
        real_load = market_splits.load
        now = fixture.POST_CLOSE
        with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
            root = Path(tmp)
            harness = fixture.B2MarketRefreshFailureCommitTests()
            paths = harness._paths(root)
            harness._write_prior_outputs(paths)
            harness._patch_paths(stack, paths)
            stack.enter_context(patch.object(market_splits, "load", side_effect=real_load))
            sessions = market.expected_history_sessions(now)
            split_day = sessions[-1]
            def bars(ticker, **kwargs):
                series = []
                for day in sessions:
                    split = ticker == "AMD" and day == split_day
                    ratio = 2 if split else 1
                    series.append({"session_date": day, "open": 100/ratio, "high": 102/ratio,
                                   "low": 98/ratio, "close": 100/ratio, "volume": 1000*ratio})
                return series
            client = Mock()
            client.fetch_daily_bars.side_effect = bars
            client.fetch_split_events.return_value = {"status": "OK", "results": [event("AMD", split_day, 2)]}
            stack.enter_context(patch.object(market.MassiveBasicEODClient, "from_environment", return_value=client))
            stack.enter_context(patch.object(market, "now_et", return_value=now))
            self.assertEqual(market.main([]), 0)
            stored = market.read_csv(paths["snapshot"])
            row = next(r for r in stored if r["ticker"] == "AMD")
            self.assertEqual([row[k] for k in ("last_price", "previous_close", "intraday_change_pct",
                                               "relative_volume", "fifty_two_week_high")],
                             ["50.0000", "50.0000", "0.0000", "1.0000", "51.0000"])
            data = read_json(paths["snapshot"].with_name("tactical_price_history.local.json"))["tickers"]["AMD"]
            self.assertEqual(data["bars"][-2]["close"], 100)
            self.assertEqual(data["analytic_bars"][-2]["close"], 50)
            tickers = [r["ticker"] for r in stored]
            self.assertTrue(market_backup.verify_binding(root, tickers, stored, sha256_file(paths["snapshot"])))
            pointer = read_json(root / market_backup.CURRENT)
            bundle = read_json(root / market_backup.REL / pointer["history_path"])
            digest = bundle["split_ledger"]["source_response_sha256"]
            atomic_write_json(root / market_backup.REL / "splits" / (digest + ".json"), {})
            self.assertFalse(market_backup.verify_binding(root, tickers, stored, sha256_file(paths["snapshot"])))

    def test_reviewed_issuer_spinoff_blocks_even_cached_prior_for_affected_window_only(self):
        import hashlib
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "issuer-release.txt"
            source.write_text("Controlled issuer notice: AMD separates its subsidiary on November 20.")
            notice = {"ticker": "AMD", "effective_session": "2026-11-20", "kind": "spinoff",
                      "source_url": "https://issuer.example/notices/2026-11-20",
                      "source_path": source.name, "source_sha256": hashlib.sha256(source.read_bytes()).hexdigest()}
            path = root / "00_project_control/market_action_notices.json"
            atomic_write_json(path, {"schema_version": 1, "notices": [notice]})
            client = Mock()
            client.fetch_split_events.return_value = {"status": "OK", "results": []}
            start, end = date(2026, 1, 1), date(2026,11,30)
            market_splits.load(root, client, start, end, ["SPY"])
            with self.assertRaisesRegex(ValueError, "spinoff_price_series_unreconciled"):
                market_splits.load(root, client, start, end, ["AMD"])
            market_splits.load(root, client, start, date(2026,11,19), ["AMD"])
            source.write_text("changed")
            with self.assertRaisesRegex(ValueError, "notice_source_invalid"):
                market_splits.load(root, client, start, end, ["AMD"])

    def test_cash_dividend_ex_date_remains_price_only(self):
        now = fixture.POST_CLOSE
        sessions = market.expected_history_sessions(now)
        bars = [dict(session_date=day, open=100, high=100, low=100, close=100, volume=100)
                for day in sessions]
        bars[-1].update(open=99, high=99, low=99, close=99)
        row = market.market_row_from_massive_bars("AMD", bars, now.isoformat(), now, split_events=[])
        self.assertEqual((row["last_price"], row["intraday_change_pct"]), ("99.0000", "-1.0000"))
        self.assertEqual(row["last_share_change_session"], "")

    def test_out_of_contract_explicit_provider_spinoff_survives_empty_retry(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            client = Mock()
            start, end = date(2026,1,1), date(2026,11,30)
            client.fetch_split_events.return_value = {"status": "OK", "results": [
                {"ticker":"AMD", "execution_date":"2026-10-15", "adjustment_type":"spin_off"}]}
            with self.assertRaisesRegex(ValueError, "spinoff_price_series_unreconciled"):
                market_splits.load(root, client, start, end, ["AMD"])
            client.fetch_split_events.return_value = {"status":"OK", "results":[]}
            with self.assertRaisesRegex(ValueError, "spinoff_price_series_unreconciled"):
                market_splits.load(root, client, start, end, ["AMD"])
            market_splits.load(root, client, start, end, ["SPY"])
