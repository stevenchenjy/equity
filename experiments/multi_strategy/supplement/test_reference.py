import unittest

import numpy as np
import pandas as pd

from analyze import FACTORS, factor_attribution, load_reference, matched_levels


class ReferenceTests(unittest.TestCase):
    def test_factor_decomposition(self):
        rng = np.random.default_rng(11)
        dates = pd.bdate_range("2020-01-01", periods=200)
        f = pd.DataFrame(rng.normal(0, 0.01, (200, len(FACTORS))), index=dates, columns=FACTORS)
        f["RF"] = 0.0001
        r = pd.DataFrame({"trial": f["RF"] + 0.0002 + 1.2 * f["Mkt-RF"] - 0.2 * f["HML"]}, index=dates)
        result = factor_attribution(r, f).iloc[0]
        self.assertAlmostEqual(result["beta_Mkt-RF"], 1.2)
        self.assertAlmostEqual(result["beta_HML"], -0.2)
        self.assertAlmostEqual(result["alpha_arithmetic_ann"], 252 * 0.0002)
        self.assertAlmostEqual(result["annual_mean_excess"], result["alpha_arithmetic_ann"] +
                               sum(result[f"mean_contribution_ann_{key}"] for key in FACTORS))
        with self.assertRaisesRegex(ValueError, "missing"):
            factor_attribution(r, f.drop(f.index[4]))

    def test_hac_standard_error_against_full_covariance(self):
        rng = np.random.default_rng(31)
        dates = pd.bdate_range("2020-01-01", periods=180)
        x = rng.normal(0, 0.01, (len(dates), len(FACTORS)))
        f = pd.DataFrame(x, index=dates, columns=FACTORS)
        f["RF"] = 0
        shocks = rng.normal(0, 0.001, len(dates) + 1)
        y = 0.4 * x[:, 0] + shocks[:-1] + shocks[1:]
        actual = factor_attribution(pd.DataFrame({"trial": y}, index=dates), f).iloc[0]
        design = np.column_stack([np.ones(len(x)), x])
        # Build the complete Bartlett-weighted covariance as an independent check.
        projector = np.linalg.lstsq(design, np.eye(len(design)), rcond=None)[0]
        resid = y - np.dot(design, np.dot(projector, y))
        distance = np.abs(np.arange(len(x))[:, None] - np.arange(len(x)))
        covariance = np.maximum(0, 1 - distance / 6) * np.outer(resid, resid)
        full = np.linalg.multi_dot([projector, covariance, projector.T])
        se = np.sqrt(full[0, 0] * len(x) / (len(x) - design.shape[1])) * 252
        self.assertAlmostEqual(actual["alpha_hac_se_ann"], se)

    def test_missing_index_day_retains_market_gain(self):
        dates = pd.bdate_range("2020-01-06", periods=3)
        fund = pd.DataFrame({"fund": [100, 120, 121]}, index=dates)
        index = pd.DataFrame({"option": [110, 121]}, index=dates[[0, 2]])
        rows = matched_levels(fund, index, dates[0], dates[2], "test")
        self.assertEqual(rows[0]["omitted_index_dates"], "2020-01-07")
        self.assertAlmostEqual(rows[0]["total_return"], 0.21)
        self.assertAlmostEqual(rows[1]["total_return"], 0.10)
        with self.assertRaisesRegex(ValueError, "start/end"):
            matched_levels(fund, index.iloc[1:], dates[0], dates[2], "test")

    def test_frozen_inputs_and_recorded_gaps(self):
        factors, prices = load_reference()
        self.assertEqual(set(factors.index.difference(prices.index).strftime("%Y-%m-%d")),
                         {"2018-12-03", "2019-07-05", "2020-10-16"})
        self.assertTrue(prices.index.difference(factors.index).empty)
        self.assertTrue((prices > 0).all().all())


if __name__ == "__main__":
    unittest.main()
