"""Policy switch through the same plan writer, household guard and renderer."""
import json
from pathlib import Path
import tempfile
import unittest

from _support import prior_allocation_config
from active_config import load_active_config
from daily_common import sha256_file
from effective_policy import CONFIG, allocation, decision_view, propose, reconcile
from investment_plans import append_plan, validate_ledger, SCHEMA
from test_optional_rotation_email import rotation_plan, decision
from email_brief import render_email
from decision_summary import build_summary


class EffectivePolicyTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        (self.root / CONFIG).parent.mkdir()
        (self.root / "receipt.json").write_text("receipt")
        self.initial = prior_allocation_config()
        self.proposal = propose(self.initial, synthesis=True)

    def configure(self, cfg):
        (self.root / CONFIG).write_text(json.dumps(cfg))
        return load_active_config(self.root / CONFIG)

    def test_matching_current_rotation_and_projection_under_both_versions(self):
        ledger = dict(schema_version=SCHEMA, records=[])
        for cfg, floor in ((self.initial, 30), (self.proposal, 15)):
            active = self.configure(cfg)
            row = rotation_plan()
            row["conditional_rotation_review"]["minimum_combined_core_pct"] = floor
            ledger = append_plan(ledger, row, root=self.root)
            review = ledger["records"][-1]["conditional_rotation_review"]
            self.assertEqual(review["allocation_policy_version"], active["account"]["allocation_policy_version"])
            self.assertEqual(review["minimum_combined_core_pct"], floor)
            d = decision()
            d["plan_continuity"]["plans"][0]["conditional_rotation_review"] = review
            d["allocation_policy"] = allocation(active)
            d["capital_decision"]["source_bindings"][CONFIG] = sha256_file(self.root / CONFIG)
            from daily_common import canonical_sha256
            capital = d["capital_decision"]
            capital.pop("content_sha256")
            capital["content_sha256"] = canonical_sha256(capital)
            d["effective_policy"] = decision_view(self.root, d)
            d["decision_summary"] = build_summary(d)
            for body in render_email(json.loads(json.dumps(d)))[1:]:
                self.assertIn(f"{floor}% minimum", body)
                self.assertIn(f"at least {floor}%", body)
                self.assertIn("QQQM", body)
            d["household_planning"] = {"core_minimum_pct": "42"}
            with self.assertRaisesRegex(ValueError, "household.core_minimum_pct"):
                decision_view(self.root, d)
        validate_ledger(ledger, root=self.root)
        self.assertEqual(ledger["records"][0]["conditional_rotation_review"]["minimum_combined_core_pct"], 30)
        with self.assertRaisesRegex(ValueError, "floor_mismatch:expected=15.0:actual=30"):
            append_plan(ledger, rotation_plan(), root=self.root)

    def test_incomplete_migration_names_the_exact_field(self):
        self.proposal["account"]["research_risk_limits"]["active_stock_hard_cap_pct"] = 70
        with self.assertRaisesRegex(ValueError, "active_stock_hard_cap_pct:expected=85.0:actual=70"):
            self.configure(self.proposal)
        self.initial["account"]["core_minimum_pct"] = 15
        with self.assertRaisesRegex(ValueError, "core_minimum_pct:expected=30.0:actual=15"):
            self.configure(self.initial)

    def test_published_branch_is_never_the_job_receipt(self):
        for published, selected, job, generation, complete in (
                ("next", "old", "old", "a", False), ("next", "next", "old", "a", False),
                ("next", "next", "next", None, False), ("next", "next", "next", "a", False)):
            status = reconcile(published=published, selected=selected, job=job, generation=generation,
                               policy=allocation(self.proposal), issues=[])
            self.assertEqual(status["complete"], complete)
            self.assertEqual(status["actual_job_revision"], job)
        self.assertFalse(reconcile(published="old", selected="old", job="old", generation="a",
                                   policy=allocation(self.initial), issues=[])["complete"])
