import unittest

from datetime import timedelta

from ..journal import stamp
from .cases import resolve
from .issuers import CRM_GAIN_REVIEW, ISSUERS, issuer_case


class IssuerSensitivityTest(unittest.TestCase):
    def test_eaton_horizons_preserve_valuation_anchor(self):
        long_case = issuer_case("ETN", "1–3 years")
        operating_case = issuer_case("ETN", "1–4 quarters")
        for i, label in enumerate(("bear", "base", "bull")):
            long_row = long_case["scenarios"][i]
            short_row = operating_case["scenarios"][i]
            self.assertEqual(label, long_row["label"])
            self.assertEqual(label, short_row["label"])
            self.assertAlmostEqual(
                long_row["price_return_pct"],
                ((1 + long_row["annualized_price_return_pct"] / 100) ** 3 - 1) * 100,
                delta=0.02,
            )
            self.assertNotIn("annualized_price_return_pct", short_row)
        self.assertAlmostEqual(
            operating_case["scenarios"][1]["price_usd"], 4100 / 389.6 * 30, places=2
        )
        self.assertAlmostEqual(
            long_case["scenarios"][1]["price_usd"],
            4100 * 1.10**3 / 389.6 * 30,
            places=2,
        )

    def test_salesforce_short_horizon_uses_post_release_reference(self):
        rows = issuer_case("CRM", "1–20 sessions")["scenarios"]
        self.assertEqual([r["price_usd"] for r in rows], [150.40, 171.27, 192.14])
        self.assertEqual([r["price_return_pct"] for r in rows], [-12.19, 0, 12.19])
        self.assertTrue(all("probability" not in r for r in rows))

    def test_salesforce_gain_bridge_creates_one_dated_evidence_version(self):
        cutoff = stamp(CRM_GAIN_REVIEW)
        original = {
            "symbol": "CRM",
            "case_family": "earnings_event",
            "horizon": "1–20 sessions",
            "status": "deferred",
            "thesis": "Review earnings and cash generation.",
            "source_cutoff": "2026-12-02T22:11:00+00:00",
        }
        research = {"opportunities": [original]}
        old = resolve(research, cutoff - timedelta(seconds=1))[0]
        new = resolve(research, cutoff)[0]
        self.assertNotIn("23.6×", old["valuation"])
        self.assertNotEqual(old["evidence_key"], new["evidence_key"])
        self.assertEqual(new["status"], old["status"])
        self.assertFalse(new["eligible_for_simulated_entry"])
        self.assertIn("$7.27", new["valuation"])
        self.assertAlmostEqual(171.58 / (10.64 - 3653 * 0.765 / 830), 23.6, delta=0.05)
        self.assertEqual(
            [s["price_return_pct"] for s in new["scenarios"]], [-12.34, -0.18, 11.98]
        )
        original["price"] = {"value": 173.0}
        monitored = resolve(research, cutoff + timedelta(minutes=30))[0]
        self.assertEqual(new["evidence_key"], monitored["evidence_key"])
        self.assertEqual(old, resolve(research, cutoff - timedelta(seconds=1))[0])

    def test_source_clocks_and_decision_review_questions_are_explicit(self):
        from datetime import datetime

        for case in ISSUERS.values():
            self.assertGreater(
                datetime.fromisoformat(case["as_of_utc"]),
                datetime.fromisoformat("2026-12-02T23:30:09+00:00"),
            )
            self.assertTrue(
                all(
                    case[key]
                    for key in (
                        "confirmation",
                        "invalidation",
                        "missing",
                        "trigger",
                        "watch",
                    )
                )
            )
            self.assertTrue(
                all(link["url"].startswith("https://") for link in case["sources"])
            )
