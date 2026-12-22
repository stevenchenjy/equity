"""Observable owner-facing decisions. No transport or external stores."""
from copy import deepcopy
import unittest

from _support import visible_html_text
from decision_summary import build_summary, material_changes, render_summary
from delivery_schedule import active_delivery_window, intraday_alert_window_open
from email_brief import render_email
from test_assessment_sender import at, adopted_config
from test_email_brief import decision_fixture


class DecisionSummaryTests(unittest.TestCase):
    def setUp(self):
        self.d = decision_fixture()
        self.d.update(capital_decision={"decisions": []}, allocation_policy={"core_minimum_pct": 15},
                      held_position_risk={"inventory_available": True, "holdings": []})

    def compose(self):
        self.d["decision_summary"] = build_summary(self.d)
        return deepcopy(self.d)

    def test_bad_legacy_prose_keeps_risk_order_identity_and_capital_in_both_alternatives(self):
        states = ["PLAN_EXPIRED", "REVIEW_REQUIRED", "RISK_ALERT", "UNVERIFIED",
                  "REDUCE_REVIEW", "EXIT_REVIEW", "REVIEWED_HOLD"]
        self.d["held_position_risk"]["holdings"] = [dict(ticker="T" + str(i), state=state, recorded_shares=1)
                                                    for i, state in enumerate(states)]
        self.d["tactical_review"] = {"open_orders": {"orders": [
            dict(ticker="T3", side="buy", order_id="ticket01", status="open", remaining_quantity=2,
                 submitted_at=at(9).isoformat(), limit_price=92.5)]}}
        self.d["analyst_priority_review"] = {"status": "current", "entries": [
            dict(ticker="T3", reason="ExistingOctober-quarter research FCF43.777B", next_step="**verify**",
                 order_tasks=[dict(order_id="ticket01", kind="review_cancellation")])]}
        d = self.compose()
        title, plain, document = render_email(d)
        self.assertIn("Cancellation review", title)
        for body in (plain, visible_html_text(document)):
            for i, state in enumerate(states):
                label = {"REVIEW_REQUIRED": "Analyst review", "RISK_ALERT": "REVIEW REQUIRED"}.get(state, state.replace("_", " "))
                self.assertIn(f"T{i} — {label}", body)
            self.assertNotIn("Risk alert", body)
            self.assertIn("New capital opportunities", body)
            self.assertIn("15%", body)
            self.assertIn("ticket01", body)
            self.assertIn("partial fills", body)
            self.assertNotIn("ExistingOctober", body)
            self.assertNotIn("**", body)

    def test_risk_then_partial_then_exact_terminal_evidence(self):
        old = self.compose()
        self.d["held_position_risk"]["holdings"] = [dict(ticker="ABC", state="RISK_ALERT", recorded_shares=3)]
        current = self.compose()
        self.assertIn("ABC holding update", render_summary(current, material_changes(old, current))[0])
        order = dict(order_id="first", ticker="ABC", side="sell", status="open", remaining_quantity=3)
        self.d["tactical_review"] = {"open_orders": {"orders": [order]}}
        pending = self.compose()
        changed = material_changes(current, pending)
        self.assertEqual(changed["changed_task_ids"], ["first"])
        self.assertIn("ABC", render_summary(pending, changed)[0])
        order.update(status="partial_fill", remaining_quantity=1)
        partial = self.compose()
        self.assertEqual(material_changes(pending, partial)["changed_task_ids"], ["first"])
        proof = dict(ticker="ABC", order_id="other", observed_date="2026-09-01")
        self.d["held_research_followthrough"] = {"owner_cancelled_sell_orders": [proof]}
        self.assertEqual(len(self.compose()["decision_summary"]["user_tasks"]), 1)
        proof["order_id"] = "first"
        resolved = self.compose()
        self.assertEqual(resolved["decision_summary"]["user_tasks"], [])
        self.assertFalse(material_changes(partial, resolved)["material"])

    def test_synthesis_does_not_rewrite_prior_dates_or_remove_intraday_checks(self):
        n = adopted_config()["notifications"]
        n.update(regular_synthesis_window="afternoon", regular_synthesis_from="2026-09-02")
        self.assertEqual(active_delivery_window(n, at(9, 45))["id"], "morning")
        morning = at(9, 45).replace(day=2)
        self.assertIsNone(active_delivery_window(n, morning))
        self.assertTrue(intraday_alert_window_open(morning))
        self.assertEqual(active_delivery_window(n, at(14, 45).replace(day=2))["id"], "afternoon")
