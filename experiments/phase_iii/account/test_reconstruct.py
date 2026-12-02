import sys
import tempfile
import unittest
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from compare_portfolios import funded_path
from reconstruct import activity, private_output, reconstruct, snapshot, xirr


class AccountTests(unittest.TestCase):
    def test_sweep_and_external_flow(self):
        for kind in ("DBS", "WDL", "REINVEST"):
            a = activity("2020-01-03", kind, "QACDS", "1", "-5")
            self.assertEqual((a["external"], a["units"], a["cash"]), (0, 0, 0))
        self.assertEqual(activity("2020-01-03", "BNK", "ACH", "", "5")["external"], 5)
        with self.assertRaises(ValueError):
            activity("2020-01-03", "DBS", "UNKNOWN", "", "5")

    def test_dated_money_return(self):
        self.assertAlmostEqual(xirr([("2018-01-01", -100), ("2019-01-01", 110)]), 0.10)
        self.assertAlmostEqual(
            xirr([("2018-01-01", -100), ("2018-02-05", -40), ("2019-01-01", 140)]), 0
        )
        self.assertTrue(
            pd.isna(xirr([("2018-01-01", -2), ("2018-02-01", 4), ("2018-03-01", -2)]))
        )

    def test_reconstructed_cash_positions_and_missing_close(self):
        ix = pd.Index(["2018-01-02", "2018-01-03", "2018-01-04"])
        px = pd.DataFrame({"A": [10, 11, 12]}, index=ix)
        obs = snapshot(
            "2018-01-04T19:30-05:00",
            124,
            100,
            [{"s": "A", "q": 2, "m": 24, "b": 20}],
            ("s", "q", "m", "b"),
        )
        ev = [
            activity(ix[0], "BUY", "A", "2", "-20"),
            activity(ix[1], "BNK", "ACH", "", "20"),
        ]
        d, o, _h, trips, holdings = reconstruct("case", [obs], ev, ix, px)
        self.assertEqual(list(d.marked_nav), [100, 122, 124])
        self.assertTrue(pd.isna(d.flow_free_return.iloc[1]))
        self.assertEqual(o[0]["unrealized_pnl"], 4)
        self.assertEqual(len(holdings), 3)
        self.assertEqual(trips, [])
        px.iloc[1] = float("nan")
        d, *_ = reconstruct("case", [obs], ev, ix, px)
        self.assertTrue(pd.isna(d.marked_nav.iloc[1]))

    def test_flow_timing_uses_prior_or_same_close(self):
        dates = pd.Index(["2026-11-05", "2026-11-06"])
        r = pd.Series([0.1, -0.05], index=dates)
        f = pd.Series([50.0, 0.0], index=dates)
        self.assertAlmostEqual(funded_path(r, f, 100, "prior_close")[-1], 156.75)
        self.assertAlmostEqual(funded_path(r, f, 100, "same_close")[-1], 152.0)
        with self.assertRaises(ValueError):
            funded_path(r, f.iloc[1:], 100, "prior_close")

    def test_private_output_and_nav_disagreement(self):
        with self.assertRaises(ValueError):
            private_output(Path(__file__).parent)
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(private_output(Path(tmp)), Path(tmp).resolve())
        with self.assertRaises(ValueError):
            snapshot("2018-01-04", 104, 100, [], ("s", "q", "m", "b"))


if __name__ == "__main__":
    unittest.main()
