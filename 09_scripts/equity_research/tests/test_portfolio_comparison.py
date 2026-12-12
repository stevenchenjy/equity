"""End-to-end comparison checks with synthetic, previously admitted model projections."""
import copy
from datetime import datetime, timedelta
import json
import unittest
from unittest.mock import patch

from _support import SCRIPT_DIR  # noqa: F401
import account_feedback_store as writer
import capital_decision as capital
from account_common import score_from_packet, RESEARCH_WEIGHTS
from daily_common import canonical_sha256, sha256_file
from investment_plans import SCHEMA, append_plan, evaluate_plans
import test_account_feedback_store as feedback_tests
import test_concentrated_allocation as allocation_tests


class ComparisonTests(unittest.TestCase):
    def setUp(self):
        fixture = allocation_tests.ConcentratedAllocationTests()
        fixture.setUp()
        self.d, self.now, self.cfg = fixture.d, fixture.now, fixture.base.config
        self.orders = fixture.base.v["open_orders"]
        self.orders["cash_confirmed"] = False
        self.d["account"].update(account_total_value=1000, cash_available=0, cash_reserved=0)
        self.d["market_gate"]["observed_market_session"] = self.d["market_gate"]["expected_market_session"]
        self.d["eligible_new_position_review_candidates"] = []
        self.d["held_positions"] = [
            dict(ticker="SPY", current_price=100, current_shares=3, asset_role="core_allocation"),
            dict(ticker="ABC", current_price=100, current_shares=7, asset_role="active_stock")]
        self.d["allocation_policy"] = dict(core_tickers=["SPY", "QQQM"], core_minimum_pct=30, stock_maximum_pct=70)
        fixture.plan["record_hash"] = "8"*64
        old = copy.deepcopy(fixture.plan)
        old.update(ticker="ABC", action="hold", record_hash="7"*64, reviewed_allocation=None)
        self.d["plan_continuity"]["plans"].append(old)
        self.plan = fixture.plan
        self.views = self.d["long_horizon_research"]["candidate_views"]
        self.views["ABC"] = copy.deepcopy(self.views["TEST"])
        self.projections = {}
        for ticker, scenarios in (("ABC", (95, 110, 125)), ("TEST", (97, 140, 180))):
            self.views[ticker]["review_record"] = dict(ticker=ticker, review_id="review-"+ticker,
                record_sha256=canonical_sha256(ticker), invalidation_conditions=["Adverse margin evidence"],
                research_method={"loss_analysis": {"shared_exposures": [{"risk_tag": "enterprise_capex"}]}})
            self.projections[ticker] = dict(ticker=ticker, review_id="review-"+ticker,
                model_sha256=canonical_sha256(scenarios), review_status="current",
                reviewed_at=self.plan["recorded_at"], next_review_at=self.plan["valid_until"],
                reference_close="2026-09-22", reference_price=100, minimum_reward_to_risk=1.5, countercase="Margin risk remains.",
                conclusion="Supported case.", method="Conditional terminal cash flows", horizon="FY2028",
                model_admission_status="admitted_current", scenario_prices=dict(zip(("bear", "base", "bull"), scenarios)))
        self.store = feedback_tests.FeedbackTests()
        self.store.setUp()
        self.addCleanup(self.store.doCleanups)
        self.root = self.store.root
        authority = dict(schema_version="equity_account_record_authority_v1", mode="owner_local_ledger",
            approved_at="2026-09-01T12:00:00-04:00", owner_instruction="Test local planning.",
            automatic_execution=False, broker_observation_claimed=False)
        self.store.put(capital.POLICY_REL, dict(authority, content_sha256=canonical_sha256(authority)))
        self.store.put(writer.MARKET, "ticker,last_price,data_quality_label,market_session_date\n"
                       "ABC,100,ok,2026-09-22\nTEST,100,ok,2026-09-22\nSPY,100,ok,2026-09-22\n")
        self.store.put(writer.POSITIONS, "ticker,entry_date,entry_price,position_pct,shares_optional,thesis,horizon_class,planned_review_date,invalidation_rule\n"
                       "ABC,2026-09-01,100,70,7,Test,long_horizon,2026-10-01,Test\n"
                       "SPY,2026-09-01,100,30,3,Core,long_horizon,2026-10-01,Test\n")
        self.store.put(writer.ORDERS, self.orders)
        account = json.loads((self.root/writer.ACCOUNT).read_text())
        self.store.put(writer.ACCOUNT, dict(account, account_total_value=1000, cash_available=0,
                                          last_updated=self.now.isoformat()))
        # Use a real source hash in the temporary checkout for this isolated adapter test.
        self.strategies = dict(strategies=[dict(strategy_id="fixture", version=1, adapter="reviewed_company",
            authority="fixture", state="VERSIONED_PRODUCTION_STRATEGY", origin="existing_approved_policy",
            policy_bindings={writer.MARKET: sha256_file(self.root/writer.MARKET)})])

    def build(self):
        with patch("company_research_presentation.presentation_case",
                   side_effect=lambda view, **kwargs: self.projections[view["review_record"]["ticker"]]):
            self.d["capital_decision"] = capital.build(self.d, root=self.root, current=self.now,
                orders=self.orders, config=self.cfg, strategies=self.strategies)
        return self.d["capital_decision"]["portfolio_comparison"]

    def test_identical_company_score_and_assessment_independent_of_cash_and_ownership(self):
        packet = {field: "7" for field, _ in RESEARCH_WEIGHTS}
        self.assertEqual([score_from_packet(packet, fit) for fit in (8, 7, 1)], [7, 7, 7])
        before = self.build()
        self.d["held_positions"][1]["current_shares"] -= 3
        self.d["held_positions"].append(dict(ticker="TEST", current_shares=1, current_price=100, asset_role="active_stock"))
        self.d["account"]["cash_available"] = 200
        after = self.build()
        self.assertEqual(before["investment_cases"], after["investment_cases"])
        self.assertEqual(after["cash_alternatives"][0]["kind"], "add_holding")
        self.assertEqual(after["cash_alternatives"][0]["review_shares"], 1)
        self.assertEqual(before["cash_alternatives"][0]["review_shares"], 0)

    def test_no_cash_intact_incumbent_conditional_only(self):
        result = self.build()
        self.assertEqual(result["portfolio_preference"], "conditional_replacement")
        proposal, = result["proposals"]
        self.assertEqual((proposal["sale_shares"], proposal["conditional_shares"], proposal["funded_buy_shares"]), (2, 1, 0))
        self.assertEqual(proposal["exposure_review_required"], ["SPY", "enterprise_capex"])
        self.assertEqual(proposal["minimum_advantage_usd"], 5.5)
        self.assertTrue(all(r["shares"] == 0 and not r["order_draft"] for r in self.d["capital_decision"]["decisions"]))
        self.assertIsNone(result["investment_cases"]["TEST"]["probabilities"])
        self.assertEqual(result["investment_cases"]["ABC"]["business_case_status"], "provisionally_supported")
        self.assertEqual(result["investment_cases"]["ABC"]["judgment"], "supported")

    def add_competing_candidate(self):
        self.views["OTHER"] = copy.deepcopy(self.views["TEST"])
        self.views["OTHER"]["review_record"].update(ticker="OTHER", review_id="review-OTHER")
        self.projections["OTHER"] = dict(self.projections["TEST"], ticker="OTHER", review_id="review-OTHER")
        self.d["watch_candidates"].append(dict(self.d["watch_candidates"][0], ticker="OTHER"))
        self.d["plan_continuity"]["plans"].append(copy.deepcopy(dict(self.plan, ticker="OTHER")))

    def test_mutually_exclusive_proposals_and_existing_orders(self):
        self.add_competing_candidate()
        result = self.build()
        self.assertEqual(len(result["proposals"]), 1)
        self.assertEqual(result["completed_comparisons"], 2)
        result["proposals"].append(result["proposals"][0])
        contract = self.d["capital_decision"]
        contract["content_sha256"] = canonical_sha256({k:v for k,v in contract.items() if k!="content_sha256"})
        with self.assertRaisesRegex(ValueError, "replacement_proposal_invalid"):
            capital.validate(contract, current=self.now)
        self.orders["orders"] = [self.sell_order()]
        self.assertEqual(self.build()["proposals"], [])
        self.orders["orders"] = [dict(self.sell_order(), ticker="TEST", side="buy", limit_price=101)]
        self.assertEqual(self.build()["proposals"], [])

    @staticmethod
    def sell_order():
        return dict(ticker="ABC", side="sell", order_id="bound-sale", quantity=2, remaining_quantity=2,
            order_type="LIMIT", limit_price=100, time_in_force="DAY", session_date="2026-09-23", status="open")

    def test_split_sensitivities_remain_visible_without_funding_a_switch(self):
        from _support import visible_html_text
        from decision_summary import build_summary, summary_markdown
        from email_brief import render_email
        self.projections["TEST"]["scenario_prices"] = dict(bear=80, base=145, bull=185)
        c = self.build()
        self.assertEqual(c["portfolio_preference"], "mixed_tradeoff")
        self.assertTrue(all(c["investment_cases"][k]["judgment"] == "supported" for k in ("ABC", "TEST")))
        pair, = c["comparisons"]
        self.assertEqual(pair["status"], "mixed_tradeoff")
        self.assertEqual([pair["outcomes"][k]["difference_usd"] for k in ("bear", "base", "bull")],
                         [-11.5, 23.5, 33.5])
        self.assertEqual((pair["sale_shares"], pair["conditional_shares"], pair["residual_cash_usd"]), (2, 1, 98.5))
        self.assertEqual(c["proposals"], [])
        self.assertTrue(all(not r["order_draft"] and not r["shares"] for r in self.d["capital_decision"]["decisions"]))
        self.d["decision_summary"] = build_summary(self.d, root=self.root)
        subject, plain, html = render_email(self.d)
        self.assertIn("mixed tradeoff", subject.lower())
        for body in (summary_markdown(self.d), plain, visible_html_text(html)):
            self.assertIn("bear -$11.50, base +$23.50, bull +$33.50", body)
            self.assertIn("2 shares of ABC", body)
            self.assertIn("1 share of TEST", body)
            self.assertIn("$98.50 in cash after 0.5% per leg", body)
            self.assertIn("verified settled cash", body)
            self.assertIn(c["scenario_policy"], body)
            self.assertNotIn("Retaining the current exposure is favored", body)

    def test_tie_or_other_eligible_pair_cannot_erase_a_split_comparison(self):
        self.projections["ABC"]["scenario_prices"]["bull"] = 139.25
        c = self.build()
        self.assertEqual(c["portfolio_preference"], "review_required")
        self.assertFalse(c["proposals"])
        self.add_competing_candidate()
        self.projections["ABC"]["scenario_prices"]["bull"] = 180
        self.projections["OTHER"]["scenario_prices"] = dict(bear=97, base=160, bull=300)
        c = self.build()
        self.assertEqual(c["portfolio_preference"], "conditional_replacement")
        self.assertEqual([p["challenger"] for p in c["proposals"]], ["OTHER"])
        self.assertEqual({p["challenger"]:p["status"] for p in c["comparisons"]},
                         {"TEST": "mixed_tradeoff", "OTHER": "selected"})

    def test_economic_failure_incomplete_and_incomparable_horizon(self):
        self.projections["ABC"]["scenario_prices"] = dict(bear=99, base=130, bull=180)
        self.assertEqual(self.build()["portfolio_preference"], "retain")
        self.projections["TEST"]["horizon"] = "FY2030"
        self.assertIn("ABC/TEST:different_horizons", self.build()["blockers"])
        self.projections["TEST"]["model_admission_status"] = "research_only_pending_admission"
        self.assertEqual(self.build()["investment_cases"]["TEST"]["judgment"], "incomplete")
        self.assertEqual(self.build()["proposals"], [])

    def submit(self, payload):
        self.now += timedelta(minutes=2)
        clock = self.now
        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return clock.astimezone(tz)
        with patch.object(writer, "datetime", Clock):
            result = self.store.submit(payload)
        self.assertEqual(result["stage"], "applied")
        self.d["account"].update(json.loads((self.root/writer.ACCOUNT).read_text()))
        self.orders = json.loads((self.root/writer.ORDERS).read_text())
        for row in writer.rows((self.root/writer.POSITIONS).read_bytes()):
            next(h for h in self.d["held_positions"] if h["ticker"] == row["ticker"])["current_shares"] = int(row["shares_optional"])

    def record_sale(self, partial=False):
        self.proposal, = self.build()["proposals"]
        published = "04_research/company_research/daily_decision.json"
        self.store.put(published, self.d)
        self.orders["orders"] = [self.sell_order()]
        self.store.put(writer.ORDERS, self.orders)
        payload = self.store.payload(date="2026-09-23", time="", side="sell", status="partial" if partial else "filled",
            shares="1" if partial else "2", linked_order="bound-sale", remaining="1" if partial else "")
        payload.update(snapshot_id=sha256_file(self.root/published), replacement_proposal_id=self.proposal["proposal_id"])
        self.submit(payload)
        self.d["eligible_new_position_review_candidates"] = ["TEST"]

    def test_partial_fill_and_expiry_leave_actual_exposure(self):
        self.record_sale(partial=True)
        follow = self.build()["follow_up"]
        self.assertEqual((follow["sale_status"], follow["remaining_incumbent_shares"], follow["funded_draft_shares"]), ("partial", 6, 0))
        self.assertIn("existing_order_remainder_requires_verification", follow["blockers"])
        self.now += timedelta(hours=6)
        self.assertIn("replacement_expired_or_late_fill", self.build()["follow_up"]["blockers"])

    def confirm_cash(self, settled, *, cash=200):
        self.submit(self.store.payload(status="account", date="2026-09-23", time="", account_observed=True,
            holdings=[dict(ticker="ABC", shares="5"), dict(ticker="SPY", shares="3")],
            inventory_complete=True, no_open_orders=True, cash=str(cash), available_settled_cash=str(settled)))

    def reassess(self, *, costs=4, assessed=None):
        # The validated investment-plan writer owns the new review identity.
        source = "reviewed-switch.json"
        self.store.put(source, dict(proposal_id=self.proposal["proposal_id"], costs=costs))
        references = [dict(path=source, sha256=sha256_file(self.root/source))]
        record = dict(ticker="TEST", plan_id="TEST-growth", role="long_term_growth",
            strategy_horizon="long_term_growth", action="watch", proposed_change_shares=0, expected_shares=0,
            automatic_action_allowed=False, recorded_at=self.now.isoformat(), effective_at=self.now.isoformat(),
            account_observed_at=self.now.isoformat(), valid_until=self.plan["valid_until"], review_at=self.plan["review_at"],
            state="maintained", reason="The post-sale case remains supported.", counterargument="Margins may fall.",
            change_reason="Rechecked proceeds and exposures.", instruction="Reassess the dated evidence.", reviewer="fixture",
            sources=references, purpose=dict(self.plan["purpose"], strategy="Growth",
                holding_period_justification="Company cash flows through FY2028.", sources=references),
            setup_status="active", setup_status_reason="Current synthetic review.",
            reviewed_allocation=dict(self.plan["reviewed_allocation"], sources=references,
                reviewed_at=self.now.isoformat(), replacement_review=dict(
                    proposal_id=self.proposal["proposal_id"],
                    assessed_exposures=["SPY", "enterprise_capex"] if assessed is None else assessed,
                    tax_and_overlap_rationale="Rechecked shared customer risk, tax costs and unknown fund overlap.",
                    additional_costs_and_tax_usd=costs)))
        ledger = append_plan({"schema_version": SCHEMA, "records": []}, record, root=self.root)
        self.store.put("05_risk_and_positions/investment_plans.local.json", ledger)
        published = evaluate_plans(ledger, [], current=self.now, open_orders=self.orders, root=self.root)
        self.plan.update(published["plans"][0])

    def test_failed_or_funded_pair_never_releases_proceeds_to_a_deferred_challenger(self):
        self.add_competing_candidate()
        self.projections["OTHER"]["scenario_prices"] = dict(bear=96, base=140, bull=180)
        self.assertEqual({p["challenger"]: p["status"] for p in self.build()["comparisons"]},
                         {"TEST": "selected", "OTHER": "mutually_exclusive"})
        self.record_sale()
        self.confirm_cash(200)
        self.d["eligible_new_position_review_candidates"].append("OTHER")
        for costs, quantity, remainder in [(6.5, 0, 200), (4, 1, 95.5)]:
            self.reassess(costs=costs)
            for first in ("TEST", "OTHER"):
                with self.subTest(costs=costs, first=first):
                    self.d["watch_candidates"].sort(key=lambda r: r["ticker"] != first)
                    c = self.build()
                    rows = {r["ticker"]: r for r in self.d["capital_decision"]["decisions"]}
                    self.assertEqual(rows["OTHER"]["shares"], 0)
                    self.assertIn("linked_sale_proceeds_held_for_review", rows["OTHER"]["blockers"])
                    self.assertEqual(rows["TEST"]["shares"], quantity)
                    self.assertEqual(c["follow_up"]["reserved_proceeds_after_costs_usd"], remainder)
                    self.assertEqual(c["uncommitted_cash_usd"], 0)
                    self.assertEqual(c["proposals"], [])

    def test_all_in_cash_threshold_counts_entry_stress_and_reviewed_extra_costs(self):
        self.record_sale()
        for settled, expected in ((104.49, 0), (104.50, 1)):
            with self.subTest(settled=settled):
                self.confirm_cash(settled)
                self.reassess(costs=4)
                f = self.build()["follow_up"]
                self.assertEqual(f["funded_draft_shares"], expected)
                if expected:
                    self.assertEqual(f["reserved_proceeds_after_costs_usd"], 0)
                    self.assertEqual(f["entry_cost_stress_usd"], 0.5)
                else:
                    self.assertIn("linked_proceeds_below_all_in_entry", f["blockers"])

    def test_unrelated_verified_cash_survives_failed_pair(self):
        from effective_policy import propose
        self.cfg = propose(self.cfg)
        self.d["allocation_policy"].update(core_minimum_pct=15, stock_maximum_pct=85)
        self.add_competing_candidate()
        self.projections["OTHER"]["scenario_prices"] = dict(bear=96, base=140, bull=180)
        self.record_sale()
        self.confirm_cash(301, cash=301)
        self.reassess(costs=9)
        self.d["eligible_new_position_review_candidates"].append("OTHER")
        c = self.build()
        rows = {r["ticker"]: r for r in self.d["capital_decision"]["decisions"]}
        self.assertEqual(rows["OTHER"]["shares"], 1)
        self.assertEqual(rows["OTHER"]["order_draft"]["cash_before"], 101)
        self.assertEqual(rows["TEST"]["shares"], 0)
        self.assertEqual(c["follow_up"]["reserved_proceeds_after_costs_usd"], 200)
        self.assertEqual(c["uncommitted_cash_usd"], 1)

    def test_lower_affordable_quantity_must_still_outperform_retaining_in_all_cases(self):
        self.projections["TEST"].update(reference_price=40, scenario_prices=dict(bear=39, base=54, bull=56))
        self.plan["reviewed_allocation"].update(maximum_entry_price=40, invalidation_price=36, reassessment_price=56)
        self.proposal, = self.build()["proposals"]
        self.assertEqual(self.proposal["conditional_shares"], 2)
        path = "04_research/company_research/daily_decision.json"
        self.store.put(path, self.d)
        payload = self.store.payload(side="sell", shares="1", date="2026-09-23", time="")
        payload.update(snapshot_id=sha256_file(self.root/path), replacement_proposal_id=self.proposal["proposal_id"])
        self.submit(payload)
        self.submit(self.store.payload(status="account", date="2026-09-23", time="", account_observed=True,
            holdings=[dict(ticker="ABC", shares="6"), dict(ticker="SPY", shares="3")],
            inventory_complete=True, no_open_orders=True, cash="100", available_settled_cash="100"))
        self.d["eligible_new_position_review_candidates"] = ["TEST"]
        self.d["watch_candidates"][0].update(suggested_whole_shares=1)
        self.reassess(costs=0)
        follow = self.build()["follow_up"]
        self.assertEqual(follow["funded_draft_shares"], 0)
        self.assertIn("advantage_lost_at_final_quantity", follow["blockers"])
        self.d["watch_candidates"][0].update(suggested_whole_shares=2)
        self.assertEqual(self.build()["follow_up"]["funded_draft_shares"], 2)

    def test_independent_plan_after_expiry_cannot_release_unsettled_cash(self):
        self.record_sale()
        self.confirm_cash(0)
        self.now = self.now.replace(hour=15, minute=10)
        self.plan.update(recorded_at=self.now.isoformat(), review_at=self.now.replace(minute=50).isoformat())
        result = self.build()
        self.assertIn("no_verified_settled_execution_funds", result["follow_up"]["blockers"])
        self.assertEqual(result["follow_up"]["funded_draft_shares"], 0)
        self.confirm_cash(200)
        self.assertIsNone(self.build()["follow_up"])

    def test_linked_sale_needs_settlement_new_review_and_current_price(self):
        self.record_sale()
        self.assertEqual(self.build()["follow_up"]["funded_draft_shares"], 0)
        self.confirm_cash(0)
        self.assertIn("no_verified_settled_execution_funds", self.build()["follow_up"]["blockers"])
        self.confirm_cash(200)
        self.assertIn("post_sale_overlap_and_tax_review_required", self.build()["follow_up"]["blockers"])
        self.reassess(assessed=["SPY"])
        self.assertIn("post_sale_overlap_and_tax_review_required", self.build()["follow_up"]["blockers"])
        self.reassess()
        self.projections["TEST"]["reference_price"] = 110
        self.assertIn("challenger_price_or_limit_above_review", self.build()["follow_up"]["blockers"])
        self.projections["TEST"]["reference_price"] = 100
        self.assertEqual(self.build()["follow_up"]["funded_draft_shares"], 1)
        self.reassess(costs=40)
        self.assertIn("advantage_lost_after_fill_or_repricing", self.build()["follow_up"]["blockers"])
        self.reassess()
        self.d["evidence_gate"]["passed"] = False
        self.assertEqual(self.build()["follow_up"]["funded_draft_shares"], 0)
        self.d["evidence_gate"]["passed"] = True
        source = self.orders["current_inventory_observation"]["source"]
        (self.root/source["path"]).write_text("{}")
        self.assertIn("post_sale_settled_execution_funds_and_inventory_required", self.build()["follow_up"]["blockers"])


if __name__ == "__main__":
    unittest.main()
