"""Regression checks against two isolated copies of the funded runtime."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from . import settlement_review as review


class SettlementReview(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = review.audit()

    def test_frozen_span_and_two_explicit_out_of_range_results(self):
        r = self.result
        self.assertEqual(r["distinct_trading_dates"], 1255)
        self.assertEqual(r["product_trade_dates_checked"], 2510)
        dates = {"baseline": "2028-11-13", "candidate": "2028-11-10"}
        self.assertEqual(
            r["changed_product_trade_dates"],
            {f"2028-11-09/{k}": dates for k in ["option", "stock"]},
        )
        self.assertEqual(
            r["unresolved_outside_frozen_horizon"],
            ["2028-12-29/option", "2028-12-29/stock"],
        )
        self.assertEqual(r["option_premium_fill_due"], dates)

    def test_funded_sale_and_redeployment(self):
        b, c = (
            self.result[k + "_scratch_cash_account"] for k in ("baseline", "candidate")
        )
        self.assertEqual(b["sale_receivable"], c["sale_receivable"])
        self.assertAlmostEqual(
            c["friday_spendable_without_purchase"]
            - b["friday_spendable_without_purchase"],
            c["sale_receivable"],
        )
        self.assertEqual(
            (b["friday_order_status"], b["friday_order_reason"], b["friday_positions"]),
            ("rejected", "insufficient settled cash", {}),
        )
        self.assertEqual(c["friday_order_status"], "filled")
        self.assertEqual(
            c["friday_fills"],
            [
                {
                    "order_id": "reinvest",
                    "quantity": 9,
                    "filled_at_utc": "2028-11-10T21:00:00+00:00",
                    "settlement_date": "2028-11-13",
                }
            ],
        )
        self.assertEqual(c["friday_positions"], {"ALT": 9})
        self.assertEqual(c["monday_unsettled_count"], b["monday_unsettled_count"])
        self.assertEqual(c["monday_unsettled_count"], 0)
        self.assertAlmostEqual(c["friday_equity"], c["monday_settled_cash"] + 900)
        self.assertAlmostEqual(b["friday_equity"], b["monday_settled_cash"])

    def test_candidate_matches_reviewed_base_only_and_is_non_overwriting(self):
        source = (review.REPO / review.CLOCK).read_bytes()
        with self.assertRaisesRegex(ValueError, "differs"):
            review.corrected_source(source.decode() + "\n")
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "candidate.patch"
            command = [
                sys.executable,
                "-I",
                review.__file__,
                "prepare",
                "--out",
                str(target),
            ]
            receipt = json.loads(subprocess.check_output(command, text=True))
            self.assertEqual(receipt["gate"], review.GATE)
            self.assertEqual(
                review.digest(target.read_bytes()),
                self.result["candidate_patch_sha256"],
            )
            subprocess.run(
                ["git", "apply", "--check", str(target)], cwd=review.REPO, check=True
            )
            failure = subprocess.run(command, capture_output=True, check=False)
            self.assertNotEqual(failure.returncode, 0)
            self.assertEqual(receipt["sha256"], review.digest(target.read_bytes()))
        self.assertEqual(source, (review.REPO / review.CLOCK).read_bytes())

    def test_persisted_receipt_is_reproducible_and_dated(self):
        evidence = json.loads(
            (
                Path(__file__).resolve().parents[1] / "evidence/settlement.json"
            ).read_text()
        )
        self.assertEqual(evidence["offline_reproduction"], self.result)
        self.assertFalse(evidence["final_2028_dtc_instructions_verified"])
        self.assertEqual(
            evidence["sources"]["dtc_2023_precedent"]["notice_id"], "19155-23"
        )


if __name__ == "__main__":
    unittest.main()
