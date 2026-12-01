from __future__ import annotations

import copy
import csv
import json
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from _support import SCRIPT_DIR  # noqa: F401
from account_access import capture_version
from daily_common import canonical_sha256
import intraday_prices as feed
import intraday_portfolio_risk as risk
from investment_plans import SCHEMA as PLAN_SCHEMA
from test_investment_plans import record
from test_intraday_prices import seed_admitted_history


class IntradayPortfolioRiskTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.now = datetime.fromisoformat("2026-10-22T11:00:30-04:00")
        source = SCRIPT_DIR.parents[1]
        for relative in (risk.INPUTS[0], risk.INPUTS[1]):
            self.write(relative, json.loads((source / relative).read_text()))
        self.csv(risk.INPUTS[2], [
            {"ticker": "SPY", "sector": "ETF", "is_benchmark": "yes"},
            {"ticker": "AAA", "sector": "Technology", "is_benchmark": "no"},
        ])
        account = {"account_total_value": 9999, "prior_account_value": 1000, "new_external_cash": 1500,
            "cash_available": 100, "cash_reserved": 0, "investment_horizon_years": 1,
            "cash_needed_within_three_years": "no", "core_allocation_target_pct": 30,
            "active_stock_target_pct": 70, "active_stock_hard_cap_pct": 70,
            "cash_target_pct": 0, "single_stock_default_cap_pct": None, "single_stock_hard_cap_pct": None,
            "last_updated": "2026-10-20T11:00:00-04:00", "cash_basis": "ledger_estimate", "core_minimum_pct": 30}
        self.write(risk.INPUTS[3], account)
        self.csv(risk.INPUTS[4], [{"ticker": "SPY", "shares_optional": "2"}, {"ticker": "AAA", "shares_optional": "1"}])
        self.write(risk.INPUTS[5], {"schema_version": "phase5r_open_orders_v1", "as_of": "2026-10-01T11:00:00-04:00",
            "orders": [], "complete": False, "cash_confirmed": False,
            "existing_tactical_risk_confirmed": False, "existing_tactical_risk_usd": None})
        authority = {"schema_version": "equity_account_record_authority_v1", "mode": "owner_local_ledger",
            "approved_at": "2026-10-01T11:00:00-04:00", "owner_instruction": "Use local records for conditional manual plans.",
            "automatic_execution": False, "broker_observation_claimed": False}
        authority["content_sha256"] = canonical_sha256(authority)
        self.write(risk.POLICY_PATH, authority)
        (self.root / "receipt.json").write_bytes(b"receipt")
        self.plans()
        self.csv(feed.BASELINE, [{"ticker": "SPY", "last_price": "100", "market_session_date": "2026-10-21", "data_quality_label": "ok"},
            {"ticker": "AAA", "last_price": "100", "market_session_date": "2026-10-21", "data_quality_label": "ok"}])
        seed_admitted_history(self.root)
        self.symbols = {"AAA": "stocks", "SPY": "etf"}

    def write(self, relative, value):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value, sort_keys=True))

    def csv(self, relative, rows):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
            writer.writeheader(); writer.writerows(rows)

    def plans(self, *, tactical=False, review_due=False, fund=False):
        records = []
        holdings = (("SPY", "broad_core", 2), ("AAA", "tactical" if tactical else "long_term_growth", 1))
        if fund:
            holdings += (("VGT", "long_term_growth", 2),)
        for ticker, role, shares in holdings:
            row = record(ticker=ticker, role=role)
            row.update(recorded_at="2026-10-22T09:00:00-04:00", effective_at="2026-10-22T09:00:00-04:00",
                account_observed_at="2026-10-20T11:00:00-04:00", review_at="2026-10-22T10:00:00-04:00" if review_due else "2026-10-22T15:45:00-04:00",
                valid_until="2026-10-22T16:00:00-04:00", expected_shares=shares,
                proposed_change_shares=shares if role == "tactical" else 0,
                action="protect_review" if role == "tactical" else "hold", order_draft=None,
                time_exit_at="2026-10-22T15:45:00-04:00" if role == "tactical" else None)
            if role == "tactical":
                row["order_draft"] = {"side": "sell", "type": "STOP", "stop_price": 95, "quantity": shares,
                    "time_in_force": "DAY", "session_date": "2026-10-22"}
            row.update(version=1, supersedes=None, previous_hash=records[-1]["record_hash"] if records else "")
            row["record_hash"] = canonical_sha256(row)
            records.append(row)
        self.write(risk.INPUTS[6], {"schema_version": PLAN_SCHEMA, "records": records})

    def snapshot(self, *, broken=None, prices=None):
        prices = prices or {"SPY": 98.0, "AAA": 90.0}
        def get(url):
            ticker = url.split("/quote/")[1].split("/")[0]
            price = prices[ticker]
            data = {"status": {"rCode": 200, "bCodeMessage": None}, "data": {"symbol": ticker,
                "assetClass": self.symbols[ticker].upper(), "marketStatus": "Open", "primaryData": {
                    "lastSalePrice": "$%.2f" % price, "netChange": "%+.2f" % (price - 100),
                    "percentageChange": "%+.2f%%" % (price - 100), "isRealTime": True,
                    "currency": "USD", "lastTradeTimestamp": "Oct 22, 2026 11:00:00 AM ET"}}}
            if ticker == broken:
                data["data"]["primaryData"]["isRealTime"] = False
            return json.dumps(data).encode()
        client = feed.NasdaqIntradayClient(self.root, get=get, sleep=lambda _: None, now=lambda: self.now)
        return feed.collect(self.root, self.symbols, account_version=capture_version(self.root), claim_id="claim-risk", current=self.now, client=client)

    def supplemental_fund(self):
        # Same real mismatch as the deployed VGT observation: fund identity is
        # supplemental and deliberately does not expand the candidate seed.
        from instrument_metadata import RELATIVE
        self.write(RELATIVE, {"schema_version": "equity_supplemental_instrument_metadata_v1",
            "instruments": [{"ticker": "VGT", "asset_class": "etf", "name": "Synthetic held sector fund",
                "source_url": "https://example.test/fund", "reviewed_on": "2026-10-21"}]})
        self.csv(risk.INPUTS[4], [{"ticker": "SPY", "shares_optional": "2"},
            {"ticker": "AAA", "shares_optional": "1"}, {"ticker": "VGT", "shares_optional": "2"}])
        self.csv(feed.BASELINE, [{"ticker": ticker, "last_price": "100", "market_session_date": "2026-10-21",
            "data_quality_label": "ok"} for ticker in ("SPY", "AAA", "VGT")])
        seed_admitted_history(self.root)
        self.plans(fund=True)
        self.symbols["VGT"] = "etf"
        return RELATIVE

    def test_intraday_marks_and_thresholds_withheld_after_unreconciled_share_change(self):
        self.plans(tactical=True)
        self.csv(feed.BASELINE, [{"ticker": ticker, "last_price": "100", "market_session_date": "2026-10-21",
            "data_quality_label": "ok", "last_share_change_session": "2026-10-21" if ticker=="AAA" else ""}
            for ticker in ("SPY","AAA")])
        seed_admitted_history(self.root)
        assessed = risk.assess(self.root, self.snapshot(), self.now)
        self.assertEqual(assessed["status"], "unavailable")
        self.assertIn("account_held_share_units_unreconciled", assessed["dependencies"])
        self.assertFalse(any(row.get("status") == "price_condition_met_reassessment_required"
                             for row in assessed["plan_conditions"]))

    def test_supplemental_held_fund_uses_collector_identity_and_is_not_core_or_stock(self):
        relative = self.supplemental_fund()
        from intraday_assessment import held_symbols
        seed_before = (self.root / risk.INPUTS[2]).read_bytes()
        snapshot = self.snapshot(prices={"SPY": 98, "AAA": 90, "VGT": 110})
        result = risk.assess(self.root, snapshot, self.now)
        self.assertEqual(result["status"], "current", result)
        self.assertEqual(held_symbols(self.root), self.symbols)
        self.assertEqual(result["portfolio_nav"], 606)
        self.assertEqual(result["baseline_portfolio_nav"], 600)
        self.assertEqual({x["ticker"]: x["sleeve"] for x in result["positions"]},
                         {"SPY": "core", "AAA": "stock", "VGT": "other_etf"})
        self.assertAlmostEqual(result["allocation"]["stock_weight_pct"], 90 / 606 * 100)
        self.assertAlmostEqual(result["allocation"]["other_etf_weight_pct"], 220 / 606 * 100)
        self.assertEqual(result["allocation"]["core_tickers"], ["QQQM", "SPY"])
        self.assertEqual(result["concentration"]["largest_stock_ticker"], "AAA")
        self.assertIn(relative, {s["path"] for s in result["source_bindings"]})
        self.assertEqual((self.root / risk.INPUTS[2]).read_bytes(), seed_before)
        self.assertEqual(risk.validate_assessment(self.root, result), result)
        self.assertFalse(result["trading_eligibility_granted"])
        self.assertFalse(result["email_authorized"])

    def test_missing_conflicting_or_duplicate_identity_cannot_default_to_stock(self):
        relative = self.supplemental_fund()
        snapshot = self.snapshot(prices={"SPY": 98, "AAA": 90, "VGT": 110})
        (self.root / relative).unlink()
        with self.assertRaisesRegex(ValueError, "instrument_metadata_missing:VGT"):
            risk.assess(self.root, snapshot, self.now)
        self.supplemental_fund()
        self.csv(risk.INPUTS[2], [{"ticker": "SPY", "sector": "ETF", "is_benchmark": "yes"},
            {"ticker": "AAA", "sector": "Technology", "is_benchmark": "no"},
            {"ticker": "VGT", "sector": "Technology", "is_benchmark": "no"}])
        with self.assertRaisesRegex(ValueError, "classification_conflict"):
            risk.assess(self.root, snapshot, self.now)
        self.csv(risk.INPUTS[2], [{"ticker": "SPY", "sector": "ETF", "is_benchmark": "yes"},
            {"ticker": "AAA", "sector": "Technology", "is_benchmark": "no"},
            {"ticker": "AAA", "sector": "Technology", "is_benchmark": "no"}])
        from intraday_assessment import held_symbols
        for operation in (lambda: risk.assess(self.root, snapshot, self.now), lambda: held_symbols(self.root)):
            with self.assertRaisesRegex(ValueError, "duplicate_universe_symbol"):
                operation()

    def test_changed_supplemental_metadata_invalidates_retained_marks(self):
        relative = self.supplemental_fund()
        result = risk.assess(self.root, self.snapshot(prices={"SPY": 98, "AAA": 90, "VGT": 110}), self.now)
        value = json.loads((self.root / relative).read_text())
        value["instruments"][0]["reviewed_on"] = "2026-10-22"
        self.write(relative, value)
        with self.assertRaisesRegex(ValueError, "source_changed"):
            risk.validate_assessment(self.root, result)
        projected = risk.projection(self.root, result, self.now)
        self.assertIsNone(projected["portfolio_nav"])
        self.assertFalse(projected["trading_eligibility_granted"])
        # Reclassifying the fund to stocks cannot relabel the retained ETF quote.
        value["instruments"][0]["asset_class"] = "stocks"
        self.write(relative, value)
        rejected = risk.assess(self.root, feed.load_latest(self.root), self.now)
        self.assertEqual(rejected["status"], "unavailable")
        self.assertIn("intraday_risk_held_price_scope_missing_or_conflicting", rejected["dependencies"])

    def test_supplemental_fund_does_not_bypass_coverage_expiry_or_account_gates(self):
        self.supplemental_fund()
        prices = {"SPY": 98, "AAA": 90, "VGT": 110}
        partial = risk.assess(self.root, self.snapshot(broken="VGT", prices=prices), self.now)
        self.assertEqual(partial["status"], "partial")
        self.assertIsNone(partial["portfolio_nav"])
        snapshot = self.snapshot(prices=prices)
        expired = risk.assess(self.root, snapshot, self.now + timedelta(minutes=6))
        self.assertNotEqual(expired["status"], "current")
        self.assertIsNone(expired["portfolio_nav"])
        account = json.loads((self.root / risk.INPUTS[3]).read_text())
        account["cash_available"] += 1
        self.write(risk.INPUTS[3], account)
        changed = risk.assess(self.root, snapshot, self.now)
        self.assertNotEqual(changed["status"], "current")
        self.assertIsNone(changed["portfolio_nav"])

    def test_complete_mark_includes_cash_and_all_inventory_not_stale_account_nav(self):
        snapshot = self.snapshot()
        result = risk.assess(self.root, snapshot, self.now)
        self.assertEqual(result["status"], "current", result)
        self.assertEqual(result["portfolio_nav"], 386)
        self.assertEqual(result["baseline_portfolio_nav"], 400)
        self.assertEqual(result["value_change_usd"], -14)
        self.assertEqual(result["value_change_pct"], -3.5)
        self.assertFalse(result["performance_is_actual"])
        self.assertEqual(result["cash_usd"], 100)
        self.assertEqual(result["concentration"]["single_stock_cap_pct"], None)
        self.assertIsNone(result["tactical_limits"]["max_position_pct"])
        self.assertEqual(result["reassessment_triggers"], [])
        self.assertFalse(result["email_authorized"])
        self.assertEqual(result["new_order_quantities"], 0)
        self.assertEqual(result["tactical_limits"]["existing_planned_risk_usd"], 0)
        self.assertEqual(result["tactical_limits"]["ordinary_risk_pct"], .5)
        self.assertEqual(result["tactical_limits"]["event_risk_pct"], .25)
        self.assertEqual(risk.validate_assessment(self.root, result), result)

    def test_current_null_tactical_name_cap_is_explicit_and_obsolete_caps_rejected(self):
        self.assertIsNone(risk._context(self.root, self.now)["tactical"]["max_position_pct"])
        original = json.loads((self.root / risk.INPUTS[1]).read_text())
        for value in (5, 100, "none", "missing"):
            policy = copy.deepcopy(original)
            if value == "missing":
                policy.pop("max_position_pct")
            else:
                policy["max_position_pct"] = value
            self.write(risk.INPUTS[1], policy)
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "tactical_policy_invalid"):
                risk._context(self.root, self.now)

    def test_fractional_held_exposure_survives_marking_and_plan_context(self):
        self.csv(risk.INPUTS[4], [{"ticker": "SPY", "shares_optional": "2"},
                                  {"ticker": "AAA", "shares_optional": "0.24681"}])
        result = risk.assess(self.root, self.snapshot(), self.now)
        self.assertEqual(result["status"], "current")
        self.assertEqual(result["portfolio_nav"], 318.2129)
        self.assertEqual(result["baseline_portfolio_nav"], 324.681)
        self.assertEqual(result["new_order_quantities"], 0)
        self.assertEqual(risk.validate_assessment(self.root, result), result)

    def test_missing_or_delayed_single_holding_cannot_make_portfolio_percent(self):
        result = risk.assess(self.root, self.snapshot(broken="AAA"), self.now)
        self.assertEqual(result["status"], "partial")
        self.assertIsNone(result["portfolio_nav"])
        self.assertIsNone(result["value_change_pct"])
        self.assertEqual(result["positions"], [])
        self.assertTrue(result["dependencies"])
        self.assertEqual(risk.validate_assessment(self.root, result), result)

    def test_expired_live_projection_suppresses_totals_but_retained_asof_validates(self):
        result = risk.assess(self.root, self.snapshot(), self.now)
        later = self.now + timedelta(minutes=6)
        self.assertEqual(risk.validate_assessment(self.root, result, current=later), result)
        projected = risk.projection(self.root, result, later)
        self.assertEqual(projected["status"], "expired")
        self.assertIsNone(projected["portfolio_nav"])
        self.assertIsNone(projected["value_change_pct"])
        self.assertEqual(projected["allocation"], {})
        self.assertTrue(all(x["price"] is None for x in projected["positions"]))
        self.assertEqual(result["portfolio_nav"], 386)

    def test_expired_marks_withhold_tactical_percentage_derived_from_marked_nav(self):
        orders = json.loads((self.root / risk.INPUTS[5]).read_text())
        orders.update(existing_tactical_risk_confirmed=True, existing_tactical_risk_usd=10)
        self.write(risk.INPUTS[5], orders)
        result = risk.assess(self.root, self.snapshot(), self.now)
        self.assertGreater(result["tactical_limits"]["combined_planned_risk_pct"], 2)
        self.assertTrue(any(x["kind"] == "tactical_budget" for x in result["reassessment_triggers"]))
        expired = risk.projection(self.root, result, self.now + timedelta(minutes=6))
        self.assertIsNone(expired["tactical_limits"]["combined_planned_risk_pct"])
        self.assertEqual(expired["tactical_limits"]["combined_status"], "unverified")
        self.assertFalse(any(x["kind"] == "tactical_budget" for x in expired["reassessment_triggers"]))
        self.assertEqual(expired["tactical_limits"]["existing_planned_risk_usd"], 10)
        self.assertEqual(expired["tactical_limits"]["combined_risk_pct"], 2)

    def test_actual_account_change_suppresses_previous_mark_and_does_not_revalue_new_cash_as_profit(self):
        result = risk.assess(self.root, self.snapshot(), self.now)
        account = json.loads((self.root / risk.INPUTS[3]).read_text())
        account["cash_available"] += 100
        self.write(risk.INPUTS[3], account)
        projected = risk.projection(self.root, result, self.now)
        self.assertEqual(projected["status"], "unavailable")
        self.assertIsNone(projected["value_change_pct"])
        self.assertIsNone(projected["portfolio_nav"])

    def test_future_account_observation_cannot_be_used_for_an_earlier_assessment(self):
        account = json.loads((self.root / risk.INPUTS[3]).read_text())
        account["last_updated"] = "2026-10-22T12:00:00-04:00"
        self.write(risk.INPUTS[3], account)
        with self.assertRaisesRegex(ValueError, "account_observation_after_assessment"):
            risk.assess(self.root, self.snapshot(), self.now)

    def test_current_stop_reference_is_reassessment_only_and_due_plan_is_not_renewed(self):
        self.plans(tactical=True)
        result = risk.assess(self.root, self.snapshot(), self.now)
        crossed = [x for x in result["reassessment_triggers"] if x["kind"] == "recorded_stop_review"]
        self.assertEqual(len(crossed), 1)
        self.assertEqual(crossed[0]["reference_price"], 95)
        self.assertEqual(crossed[0]["observed_price"], 90)
        self.assertEqual(crossed[0]["status"], "price_condition_met_reassessment_required")
        self.assertIsNone(result["tactical_limits"]["existing_planned_risk_usd"])
        self.assertFalse(result["trading_eligibility_granted"])
        self.plans(tactical=True, review_due=True)
        due = risk.assess(self.root, self.snapshot(), self.now)
        self.assertFalse(any(x["kind"] == "recorded_stop_review" for x in due["reassessment_triggers"]))
        self.assertTrue(any(x["status"] == "review_due" for x in due["reassessment_triggers"]))

    def test_structured_company_price_conditions_do_not_clear_entry_gates(self):
        payload = json.loads((self.root / risk.INPUTS[6]).read_text())
        row = payload["records"][1]
        row["strategy_horizon"] = "long_term_growth"
        row["purpose"] = {key: "Current source-bound company case; independent gates remain required."
            for key in ("strategy", "holding_period_justification", "entry_validity", "failure_condition", "exit_rule")}
        row["purpose"]["sources"] = row["sources"]
        row["reviewed_allocation"] = {key: "Sourced allocation judgment." for key in
            ("rationale", "downside_case", "portfolio_overlap", "alternatives")}
        row["reviewed_allocation"].update(target_position_pct=20, maximum_entry_price=100,
            invalidation_price=95, reassessment_price=120, reviewed_at=row["recorded_at"], sources=row["sources"])
        row["record_hash"] = canonical_sha256({k: v for k, v in row.items() if k != "record_hash"})
        self.write(risk.INPUTS[6], payload)
        result = risk.assess(self.root, self.snapshot(), self.now)
        triggers = [x for x in result["reassessment_triggers"] if x["kind"].startswith("reviewed_allocation_")]
        self.assertEqual({x["kind"] for x in triggers}, {"reviewed_allocation_invalidation_price", "reviewed_allocation_maximum_entry_price"})
        self.assertTrue(all(x["status"] == "price_condition_met_reassessment_required" for x in triggers))
        self.assertFalse(result["trading_eligibility_granted"])
        self.assertFalse(result["email_authorized"])
        self.assertEqual(result["new_order_quantities"], 0)

    def test_plan_deadline_inside_price_freshness_does_not_preserve_a_price_instruction(self):
        self.plans(tactical=True)
        payload = json.loads((self.root / risk.INPUTS[6]).read_text())
        chain = ""
        for row in payload["records"]:
            row["review_at"] = "2026-10-22T11:01:00-04:00"
            row["previous_hash"] = chain
            row["record_hash"] = canonical_sha256({k: v for k, v in row.items() if k != "record_hash"})
            chain = row["record_hash"]
        self.write(risk.INPUTS[6], payload)
        result = risk.assess(self.root, self.snapshot(), self.now)
        self.assertTrue(any(x["kind"] == "recorded_stop_review" for x in result["reassessment_triggers"]))
        current = risk.projection(self.root, result, datetime.fromisoformat("2026-10-22T11:02:00-04:00"))
        self.assertEqual(current["status"], "current")
        self.assertTrue(any(x["status"] == "review_due" for x in current["reassessment_triggers"]))
        self.assertFalse(any(x["kind"] == "recorded_stop_review" for x in current["reassessment_triggers"]))
        expired = risk.projection(self.root, result, self.now + timedelta(minutes=6))
        self.assertEqual(expired["status"], "expired")
        self.assertTrue(any(x["status"] == "review_due" for x in expired["reassessment_triggers"]))
        self.assertIsNone(expired["portfolio_nav"])
        self.assertTrue(any(x["kind"] == "recorded_stop_review" for x in result["reassessment_triggers"]))

    def test_raw_response_tamper_or_arithmetic_reseal_cannot_validate(self):
        snapshot = self.snapshot()
        result = risk.assess(self.root, snapshot, self.now)
        forged = copy.deepcopy(result)
        forged["portfolio_nav"] = 500
        forged["assessment_sha256"] = canonical_sha256({k: v for k, v in forged.items() if k != "assessment_sha256"})
        with self.assertRaisesRegex(ValueError, "recomposition_mismatch"):
            risk.validate_assessment(self.root, forged)
        self.assertIsNone(risk.projection(self.root, forged, self.now)["portfolio_nav"])
        source = self.root / snapshot["rows"]["AAA"]["source"]["response"]["path"]
        source.write_bytes(b"changed")
        with self.assertRaises(ValueError):
            risk.validate_assessment(self.root, result)
        self.assertIsNone(risk.projection(self.root, result, self.now)["portfolio_nav"])

    def test_newer_failed_collection_does_not_reuse_old_fresh_marks(self):
        old = self.snapshot()
        result = risk.assess(self.root, old, self.now)
        self.snapshot(broken="AAA")
        stale_reuse = risk.assess(self.root, old, self.now)
        self.assertNotEqual(stale_reuse["status"], "current")
        self.assertIsNone(stale_reuse["portfolio_nav"])
        self.assertEqual(risk.validate_assessment(self.root, result), result)
        self.assertIsNone(risk.projection(self.root, result, self.now)["portfolio_nav"])

    def test_closed_market_receipt_has_explicit_dependency_and_no_fabricated_return(self):
        closed = datetime.fromisoformat("2026-10-22T16:01:00-04:00")
        snapshot = feed.collect(self.root, self.symbols, account_version=capture_version(self.root),
            claim_id="closed-risk", current=closed)
        result = risk.assess(self.root, snapshot, closed)
        self.assertEqual(result["status"], "unavailable")
        self.assertIsNone(result["portfolio_nav"])
        self.assertIsNone(result["value_change_pct"])
        self.assertTrue(any("intraday_market_closed" in x for x in result["dependencies"]))
        self.assertEqual(risk.validate_assessment(self.root, result), result)

    def test_partial_failed_original_bytes_remain_bound(self):
        snapshot = self.snapshot(broken="AAA")
        result = risk.assess(self.root, snapshot, self.now)
        self.assertTrue(any("intraday_delay_unverified" in x for x in result["dependencies"]))
        source = self.root / snapshot["attempts"][0]["response"]["path"]
        source.write_bytes(b"corrupt partial original")
        with self.assertRaises(ValueError):
            risk.validate_assessment(self.root, result)

    def test_canonical_baseline_or_policy_change_invalidates_assessment(self):
        result = risk.assess(self.root, self.snapshot(), self.now)
        path = self.root / feed.BASELINE
        path.write_text(path.read_text().replace(",100,", ",101,"))
        with self.assertRaises(ValueError):
            risk.validate_assessment(self.root, result)
        self.assertIsNone(risk.projection(self.root, result, self.now)["portfolio_nav"])

    def test_missing_plan_cannot_prove_zero_tactical_risk(self):
        self.write(risk.INPUTS[6], {"schema_version": PLAN_SCHEMA, "records": []})
        result = risk.assess(self.root, self.snapshot(), self.now)
        self.assertIsNone(result["tactical_limits"]["existing_planned_risk_usd"])
        self.assertTrue(any(x["kind"] == "plan_integrity" for x in result["reassessment_triggers"]))


if __name__ == "__main__":
    unittest.main()
