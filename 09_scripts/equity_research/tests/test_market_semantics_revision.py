import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest.mock import patch

from _support import SCRIPT_DIR
import daily_common as dc
import investment_plans as plans
import run_full_universe_market_data as market
import score_candidates as scores
import track_recommendation_outcomes as outcomes


NOW = datetime.fromisoformat("2026-11-30T18:00:00-05:00")


def indicator_case(new_shares, price_factor=1.0, confirmed=True):
    sessions = market.expected_history_sessions(NOW)
    bars = []
    for session in sessions:
        latest = session == sessions[-1]
        unit = price_factor / new_shares if latest else 1.0
        bars.append(dict(session_date=session, open=100 * unit, close=100 * unit,
                         high=102 * unit, low=98 * unit, volume=100000 * (new_shares if latest else 1)))
    events = []
    if new_shares != 1:
        events.append(dict(execution_date=str(sessions[-1]), split_to=new_shares, split_from=1))
    row = market.market_row_from_massive_bars("AMD", bars, NOW.isoformat(), NOW,
                                          split_events=events if confirmed else None)
    score = scores.score_row(dict(row, company_name="Fixture", theme="fixture", market_data_usable="yes",
                                  volatility_tier="medium", liquidity_tier="large", is_benchmark="no"))
    return row, score


class MarketSemanticsTests(unittest.TestCase):
    def test_forward_and_reverse_splits_preserve_indicator_and_score(self):
        baseline, baseline_score = indicator_case(1)
        for factor in (2, 0.5):
            with self.subTest(shares=factor):
                row, score = indicator_case(factor)
                self.assertEqual(row["data_quality_label"], "ok")
                self.assertEqual(row["intraday_change_pct"], baseline["intraday_change_pct"])
                self.assertEqual(row["relative_volume"], baseline["relative_volume"])
                self.assertEqual(float(row["fifty_two_week_high"]) * factor, float(baseline["fifty_two_week_high"]))
                self.assertEqual(float(row["last_price"]), 100 / factor)
                self.assertEqual(score["total_score"], baseline_score["total_score"])

    def test_real_loss_survives(self):
        row, score = indicator_case(1, price_factor=0.5)
        self.assertEqual(row["intraday_change_pct"], "-50.0000")
        self.assertEqual(score["trend_score"], "0.00")

    def test_unverified_split_coverage_cannot_yield_usable_indicators(self):
        row, score = indicator_case(2, confirmed=False)
        self.assertEqual(row["data_quality_label"], "insufficient_data")
        self.assertEqual(score["action_label"], "insufficient_data")

    def test_shortened_session_close_buffer_and_mourning_day(self):
        for clock, expected in (("13:14:59", "2026-11-25"), ("13:15:00", "2026-11-27"),
                                ("15:00:00", "2026-11-27")):
            with self.subTest(clock=clock):
                stamp = datetime.fromisoformat("2026-11-27T" + clock + "-05:00")
                self.assertEqual(str(dc.latest_published_market_session(stamp)), expected)
        self.assertFalse(dc.is_us_market_session_date(date(2025, 1, 9)))
        with self.assertRaises(ValueError):
            plans.regular_close("2025-01-09")
        self.assertEqual(plans.regular_close("2026-03-09").utcoffset().total_seconds(), -4 * 3600)
        with self.assertRaises(ValueError):
            plans.regular_close("2031-05-16")

    def test_price_correction_recalculates_and_preserves_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch.multiple(outcomes, HISTORY_PATH=root/"history.csv", MARKET_SNAPSHOT_PATH=root/"snapshot.csv",
                                SNAPSHOT_PATH=root/"recommendations.jsonl", OUTCOME_PATH=root/"results.csv"):
                row = dict(ticker="AMD", last_price="100", market_session_date="2026-11-24",
                           data_quality_label="ok", data_source="public", data_timestamp="2026-11-24T18:00:00-05:00")
                outcomes.append_jsonl(outcomes.SNAPSHOT_PATH, dict(snapshot_id="A", ticker="AMD",
                    market_session="2026-11-23", created_at="2026-11-23T18:00:00-05:00"))
                for day, price, observed in (("24", "100", "18"), ("25", "100", "18"), ("25", "90", "19")):
                    row.update(last_price=price, market_session_date="2026-11-"+day,
                               data_timestamp=f"2026-11-{day}T{observed}:00:00-05:00")
                    dc.atomic_write_csv(outcomes.MARKET_SNAPSHOT_PATH, list(row), [row])
                    history, _ = outcomes.update_history()
                    results = outcomes.evaluate(history)
                    if day == "25" and price == "100":
                        original_results = outcomes.OUTCOME_PATH.read_bytes()
                self.assertEqual(results[0]["absolute_return_pct"], "-10.0000")
                self.assertEqual(dc.read_csv(outcomes.HISTORY_PATH)[-1]["close"], "90.0000")
                evidence = list(root.rglob("*.json"))
                self.assertTrue(any("100.0000" in p.read_text() and "90.0000" in p.read_text() for p in evidence))
                self.assertTrue(any(p.read_bytes() == original_results for p in root.rglob("*.csv")))
                before = {str(p): p.read_bytes() for p in evidence}
                outcomes.update_history()
                self.assertEqual({str(p): p.read_bytes() for p in root.rglob("*.json")}, before)
