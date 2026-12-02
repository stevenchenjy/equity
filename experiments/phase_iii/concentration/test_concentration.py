import json
import sys
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from alternatives import ASSETS, CAP, OUT, P2, min_variance, shares, signals, weights
from event_audit import LOCAL_BOOK, sponsor_check


class ConcentrationTests(unittest.TestCase):
    def test_risk_cap_and_min_variance(self):
        cov = np.diag([0.01, 0.02, 0.04])
        w = weights(cov)
        self.assertTrue(
            all(np.isclose(v.sum(), 1) and np.all(v >= 0) for v in w.values())
        )
        np.testing.assert_allclose(shares(w["erc"], cov), np.ones(3) / 3, atol=1e-8)
        self.assertLessEqual(max(shares(w["risk_cap"], cov)), CAP + 1e-10)
        expected = 1 / np.diag(cov)
        expected /= expected.sum()
        np.testing.assert_allclose(min_variance(cov), expected)
        a = min_variance(np.diag([0.001, 0.2, 1.0]))
        np.testing.assert_allclose(a, [0.6, 0.3, 0.1], atol=1e-12)

    def test_signals_exclude_decision_close(self):
        prices = (
            pd.read_csv(P2 / "data/prices.csv.gz", parse_dates=True, index_col="date")[
                ASSETS
            ]
            .iloc[:170]
            .copy()
        )
        baseline = signals(prices)
        d = baseline.date.max()
        prices.loc[d:, "GLD"] *= 40
        alt = signals(prices)
        pd.testing.assert_frame_equal(alt[alt.date == d], baseline[baseline.date == d])

    @unittest.skipUnless(
        LOCAL_BOOK.is_file(),
        "issuer prohibits redistributing local workbook; supply it for the integration check",
    )
    def test_pinned_sponsor_archive(self):
        p = pd.read_csv(P2 / "data/prices.csv.gz", parse_dates=True, index_col="date")
        found = sponsor_check(LOCAL_BOOK, p)
        expected = json.loads((OUT / "sponsor_check.json").read_text())
        for key in [
            "source_workbook_sha256",
            "interval_date_close_nav_sha256",
            "matched_sessions",
        ]:
            self.assertEqual(found[key], expected[key])
        self.assertAlmostEqual(
            found["sponsor_nav_endpoint_return"],
            expected["sponsor_nav_endpoint_return"],
            places=12,
        )

    def test_frozen_event_and_leaderboard_ledger(self):
        x = json.loads((OUT / "event.json").read_text())
        self.assertEqual(x["daily_intervals"], 205)
        self.assertLess(x["max_daily_reconciliation_error_usd"], 1e-6)
        self.assertAlmostEqual(x["pnl"]["GLD"], -14435.62958, places=3)
        self.assertEqual(
            json.loads((OUT / "sponsor_check.json").read_text())["matched_sessions"],
            206,
        )
        a = pd.read_csv(OUT / "daily.csv.gz")
        self.assertEqual(a.duplicated(["strategy", "date"]).sum(), 0)
        self.assertEqual(a.net_return.count(), 26200)
        for _, g in a.groupby("strategy"):
            np.testing.assert_allclose(
                g.net_return.iloc[1:], g.nav.pct_change().iloc[1:], atol=2e-11
            )


if __name__ == "__main__":
    unittest.main()
