import unittest

import numpy as np
import pandas as pd

from exposure_check import validation_weights


class ExposureControlTests(unittest.TestCase):
    def test_known_excess_beta_and_clipping_and_fixed_fit_clock(self):
        dates = pd.bdate_range("2016-01-04", periods=8)
        cash = np.linspace(0.0001, 0.0003, len(dates))
        market = np.array([.01,-.01,.002,.005,-.004,.001,-.006,.012])
        data = pd.DataFrame({"spy":cash+market, "cash":cash, "equal_weight":cash+0.4*market,
                             "multi_trend":cash+1.7*market}, index=dates)
        sizes = validation_weights(data, dates)
        self.assertAlmostEqual(sizes["equal_weight"][1], .4)
        self.assertAlmostEqual(sizes["multi_trend"][0], 1.7)
        self.assertEqual(sizes["multi_trend"][1], 1)
        with self.assertRaisesRegex(ValueError, "exactly match"):
            validation_weights(data, dates[:-1])
