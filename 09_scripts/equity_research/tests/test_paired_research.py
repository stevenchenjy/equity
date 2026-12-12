"""Paired research may inform a hold without creating deployable quantities."""
import unittest
from unittest.mock import patch

from _support import SCRIPT_DIR  # noqa: F401
import paired_research as research


class PairedResearchTests(unittest.TestCase):
    def setUp(self):
        common = dict(session="2026-10-15", horizon_years=2, annual_hurdle=.12, basis="discounted",
                      price=100, issuer_news_complete=False)
        self.old = dict(**common, ticker="AAA", role="incumbent", peer="BBB",
                        scenario_prices=dict(bear=20, base=50, bull=80))
        self.new = dict(**common, ticker="BBB", role="challenger", peer="AAA",
                        scenario_prices=dict(bear=10, base=40, bull=70))
        self.data = dict(held_positions=[dict(ticker="AAA", current_shares=.3)],
                         long_horizon_research=dict(views={"AAA":{}}, candidate_views={"BBB":{}}),
                         capital_decision=dict(portfolio_comparison={}))

    def test_fractional_comparison_costs_and_display_are_separate_from_orders(self):
        result = research.matched(self.old, self.new, .3)
        self.assertEqual(result["conclusion"], "retain_over_switch")
        self.assertFalse(result["whole_share_switch_possible"])
        self.assertEqual(result["funded_shares"], 0)
        self.assertFalse(result["capital_authority"])
        self.assertEqual(result["outcomes"]["base"], dict(retain_usd=15, switch_usd=11.88, difference_usd=-3.12))
        self.assertIn("News review incomplete", research.lines(result))
        self.assertIn("0.5% per switch leg", research.lines(result))
        self.new["scenario_prices"]["bull"] = 120
        mixed = research.matched(self.old, self.new, .3)
        self.assertEqual(mixed["conclusion"], "mixed_tradeoff")
        self.assertIn("bear -$3.03, base -$3.12, bull +$11.64", research.lines(mixed))
        self.assertIn(mixed["scenario_policy"], research.lines(mixed))
        self.assertFalse(mixed["capital_authority"])
        self.assertEqual(mixed["funded_shares"], 0)
        self.new["scenario_prices"].update(bear=30, base=80)
        preferred = research.matched(self.old, self.new, .3)
        self.assertEqual(preferred["conclusion"], "challenger_for_review")
        self.assertFalse(preferred["capital_authority"])

    def test_mismatched_clocks_hurdles_and_one_sided_requests_fail(self):
        for change in (dict(peer="CCC"), dict(session="2026-10-14"), dict(horizon_years=3),
                       dict(basis="undiscounted"), dict(annual_hurdle=.15)):
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, "not_comparable"):
                research.matched(self.old, {**self.new, **change}, 1)

    def test_recheck_expiry_changed_source_and_funding_independence(self):
        comparison = self.data["capital_decision"]["portfolio_comparison"]
        with patch.object(research, "_read", side_effect=[self.new, self.old]*2):
            research.attach(comparison, self.data, None, None)
            self.assertEqual(len(comparison["research_comparisons"]), 1)
            self.data["account"] = dict(cash_available=0)
            research.validate_published_pairs(self.data, None, None)
        for missing in (None, ValueError("study_quote_unverified")):
            with patch.object(research, "_read", side_effect=[missing, self.old]):
                with self.assertRaisesRegex(ValueError, "study_changed_or_expired"):
                    research.validate_published_pairs(self.data, None, None)

    def test_daily_session_timestamp_is_independent_of_last_trade_clock(self):
        from datetime import datetime
        for session, hour in (("2026-12-11", 16), ("2026-11-27", 13)):
            start = datetime.fromisoformat(session + "T09:30:00-05:00")
            end = start.replace(hour=hour, minute=0).timestamp()
            regular = dict(start=start.timestamp(), end=end)
            meta = dict(regularMarketTime=end+3, currentTradingPeriod=dict(regular=regular))
            valid = lambda stamp: research._session_bar(dict(meta=meta, timestamp=[stamp]), start.date())
            self.assertTrue(valid(start.timestamp()))
            self.assertTrue(valid(end+3))
            self.assertFalse(valid(start.timestamp()-86400))
            self.assertFalse(valid(start.timestamp()+1))
            regular["start"] -= 86400
            self.assertFalse(valid(start.timestamp()))
            regular["start"] = start.timestamp()
            meta["regularMarketTime"] = end-61
            self.assertFalse(valid(start.timestamp()))
            regular["end"] = meta["regularMarketTime"]
            self.assertFalse(valid(start.timestamp()))
