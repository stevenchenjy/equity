import json
import unittest

import numpy as np
import pandas as pd

from attribution import DESIGN, HERE, digest, mean_weights, static_targets


class StaticTimingControlsTests(unittest.TestCase):
    def test_fit_excludes_anchor_and_retains_short_funded_cash(self):
        marks = pd.DataFrame({'weight_X':[0.,1.1,1.3],'weight_Y':[0.,-0.1,-0.05],
                              'equity':[100.,100.,90.]})
        w = mean_weights(marks)
        self.assertAlmostEqual(w['X'],1.2)
        self.assertAlmostEqual(w['Y'],-0.075)
        self.assertAlmostEqual(1-sum(w.values()),-0.125)

    def test_static_positions_only_request_first_monthly_session_and_anchor(self):
        dates = pd.to_datetime(['2020-04-30','2020-05-01','2020-05-04','2020-06-01','2020-06-02'])
        weights = {'B':.2,'A':.4}
        t = static_targets(dates,weights)
        self.assertEqual(list(t.dropna().index),list(dates[[0,1,3]]))
        np.testing.assert_allclose(t.dropna().to_numpy(),np.tile([.2,.4], (3,1)))

    def test_included_weight_lock_has_disjoint_clocks(self):
        saved = json.loads((HERE/'weights.json').read_text())
        self.assertEqual(digest(HERE/'weights.json'),(HERE/'weights.sha256').read_text().split()[0])
        expected = {w['id']:w for w in DESIGN['comparisons']}
        self.assertEqual(len(saved['controls']),len(expected)*len(DESIGN['candidates']))
        for row in saved['controls']:
            self.assertLess(row['fit_last'],expected[row['period']]['evaluation_start'])
            self.assertAlmostEqual(sum(row['weights'].values())+row['residual_cash'],1)
