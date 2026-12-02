import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import numpy as np
import pandas as pd
from common import CACHE, DATA, RESULTS, read_manifest, restore_or_verify, trial
from japan import cohort
from published import holm, quality


class YieldReplication(unittest.TestCase):
    def test_exact_vintages_and_holm(self):
        for m in DATA.glob("*manifest.json"):
            read_manifest(m.name)
        table = pd.read_csv(RESULTS / "primary_tests.csv")
        wide = pd.read_csv(
            RESULTS / "paired_monthly.csv.gz", index_col=0, parse_dates=True
        )
        for row in table.itertuples():
            expected = trial(wide[row.hypothesis])
            self.assertAlmostEqual(expected["annual_mean"], row.annual_mean, places=10)
            self.assertEqual(
                row.upper_tail_exceedances, expected["upper_tail_exceedances"]
            )
            self.assertAlmostEqual(
                (1 + row.upper_tail_exceedances) / (1 + row.draws), row.p
            )
        np.testing.assert_allclose(holm(table.p), table.holm_three)
        np.testing.assert_allclose(holm([0.04, 0.001, 0.02]), [0.04, 0.003, 0.04])

    def test_roster_execution_and_signal(self):
        original = cohort((CACHE / "ewj_20201231.csv").read_bytes()).head(30)
        sig = pd.read_csv(RESULTS / "japan_decisions.csv.gz", dtype={"symbol": str})
        for _, rows in sig.groupby("decision"):
            self.assertEqual(set(rows.symbol), set(original.symbol))
            self.assertEqual(
                set(rows[rows.selected].symbol), set(rows.nlargest(6, "yield").symbol)
            )
        fills = pd.read_csv(
            RESULTS / "japan_fills.csv.gz", parse_dates=["signal_date", "date"]
        )
        self.assertTrue((fills.signal_date < fills.date).all())
        np.testing.assert_allclose(
            fills.notional * 0.0005, fills.transaction_cost, rtol=1e-9
        )
        books = pd.read_csv(RESULTS / "japan_daily.csv.gz")
        for n, g in books.groupby("strategy"):
            np.testing.assert_allclose(
                g.equity.pct_change().iloc[1:], g.daily_return.iloc[1:], atol=1e-10
            )
            self.assertAlmostEqual(
                fills[fills.strategy == n].transaction_cost.sum(),
                g.transaction_cost.sum(),
                places=5,
            )
        j = pd.read_csv(RESULTS / "japan_cash_audit.csv")
        self.assertTrue((j.selected_overlap_6 == 6).all())
        self.assertLess(j.max_selected_gap_bps.max(), 0.03)

    def test_regression_attribution_and_units(self):
        f = pd.read_csv(RESULTS / "factor_attribution.csv")
        self.assertTrue(f.alpha.notna().all() and f.r2.between(0, 1).all())
        fitted = f.alpha + f.filter(like="contribution_").sum(axis=1)
        np.testing.assert_allclose(fitted, f.annual_mean, rtol=1e-8)
        q = quality()
        self.assertTrue(q.index.is_unique)
        self.assertLess(q.USA.dropna().abs().max(), 1)
        self.assertGreater(q.USA.std(), 0.01)

    def test_dow_attribution_and_construction(self):
        checks = pd.read_csv(RESULTS / "dow_cash_reconstruction.csv")
        self.assertEqual(len(checks) * 6, checks.selected_overlap_6.sum())
        bridge = pd.read_csv(RESULTS / "dow_active_nav_bridge.csv.gz")
        np.testing.assert_allclose(
            bridge.capital + bridge.distribution + bridge.carry + bridge.fees,
            bridge.delta_nav,
            atol=3e-5,
        )
        f = pd.read_csv(RESULTS / "dow_construction.csv").set_index("strategy")
        self.assertAlmostEqual(
            f.at["dow_regular_proxy", "cagr"], f.at["original", "cagr"], places=9
        )

    def test_changed_vendor_vintage_does_not_overwrite(self):
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            cache = folder / "cache"
            cache.mkdir()
            data = folder / "receipts"
            data.mkdir()
            b = b"correct"
            h = hashlib.sha256(b).hexdigest()
            manifest = data / "m.json"
            manifest.write_text(json.dumps({"files": {"a.csv": h}}))
            original = manifest.read_bytes()
            space = {"CACHE": cache, "DATA": data}

            def changed():
                (space["CACHE"] / "a.csv").write_bytes(b"revision")
                (space["DATA"] / "m.json").write_text(
                    json.dumps({"files": {"a.csv": "other"}})
                )

            with patch("common.CACHE", cache), patch("common.DATA", data):
                with self.assertRaisesRegex(ValueError, "vintage changed"):
                    restore_or_verify("m.json", changed, space)
            self.assertEqual(manifest.read_bytes(), original)
            self.assertFalse((cache / "a.csv").exists())


if __name__ == "__main__":
    unittest.main()
