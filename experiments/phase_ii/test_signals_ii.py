import unittest

import numpy as np
import pandas as pd

from signals_ii import GRID, build_signals, risk_weights, _sleeve_returns
from multi_strategy.strategies import evaluate_signals


class PhaseIISignalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        rng = np.random.default_rng(89631)
        dates = pd.bdate_range('2005-01-03', periods=720)
        symbols = list(dict.fromkeys(s for row in GRID.values() for s in row['symbols']))
        returns = rng.normal(.0002,.011,(len(dates),len(symbols)))
        cls.p = pd.DataFrame(100 * np.exp(np.cumsum(returns,axis=0)), index=dates, columns=symbols)

    def test_all_declared_ids_are_eligible_on_schedule_and_causal(self):
        p = self.p
        for name,spec in GRID.items():
            with self.subTest(name=name):
                full = build_signals(p,spec)
                prev = build_signals(p.iloc[:517],spec)
                pd.testing.assert_frame_equal(full.loc[prev.index],prev)
                self.assertEqual(list(full.columns),spec['symbols'])
                valid = full.dropna()
                self.assertFalse(valid.empty)
                self.assertFalse((full.isna().any(axis=1) != full.isna().all(axis=1)).any())
                if spec['frequency']=='month':
                    new_month = p.index.to_series().dt.to_period('M').ne(p.index.to_series().shift(1).dt.to_period('M'))
                    self.assertTrue(new_month.loc[valid.index].all())
                if spec['frequency']=='week':
                    weeks = p.index.to_series().dt.to_period('W-FRI')
                    self.assertTrue(weeks.ne(weeks.shift(1)).loc[valid.index].all())

    def test_phase_i_equivalence_and_exact_paired_ladder_targets(self):
        p = self.p
        for key,old in [('equal','equal'),('trend','multi_trend')]:
            base = GRID[key+'_1']
            expected = evaluate_signals(p,{**base,'kind':old})
            actual = build_signals(p,base)
            pd.testing.assert_frame_equal(actual,expected)
            for name in ['125','15','2','3']:
                spec = GRID[key+'_'+name]
                pd.testing.assert_frame_equal(build_signals(p,spec), actual*spec['leverage'])

    def test_equal_risk_contributions_include_correlations(self):
        cov = np.array([[.04,.012,.001],[.012,.02,.004],[.001,.004,.03]])
        w = risk_weights(cov,'erc')
        contr = w*(cov@w)
        np.testing.assert_allclose(contr/contr.sum(), [1/3]*3, atol=1e-8)
        self.assertGreater(np.linalg.norm(w-risk_weights(cov,'inverse_vol')),1e-3)

    def test_sleeve_estimation_first_exposure_and_drift(self):
        idx = pd.bdate_range('2017-02-01',periods=5)
        p = pd.DataFrame({'X':[10,15,18,19,19]},index=idx)
        t = pd.DataFrame({'X':[1,np.nan,np.nan,np.nan,np.nan]}, index=idx)
        r = _sleeve_returns(p,t)
        self.assertTrue(r.iloc[:2].isna().all())
        self.assertAlmostEqual(r.iloc[2],18/15-1)
        self.assertAlmostEqual(r.iloc[3],19/18-1)

    def test_fixed_combination_nets_overlapping_positions(self):
        a = build_signals(self.p,GRID['equal_1'])
        b = build_signals(self.p,GRID['trend_1'])
        joined = a.reindex(columns=b.columns,fill_value=0)
        expected = ((joined+b)/2).dropna()
        actual = build_signals(self.p,GRID['combo2_fixed']).dropna()
        pd.testing.assert_frame_equal(actual,expected)

    def test_risk_calibration_excludes_decision_day_jump(self):
        p = self.p.copy()
        s = GRID['equal_vol_63']
        observed = build_signals(p,s)
        d = observed.dropna().index[-3]
        p.loc[d,'SPY'] *= 2
        pd.testing.assert_series_equal(observed.loc[d],build_signals(p,s).loc[d])

    def test_wrappers_never_signaled_before_complete_listing(self):
        p = self.p.copy()
        listing = p.index[514]
        p.loc[p.index < listing,'SQQQ'] = np.nan
        rule = build_signals(p,GRID['nasdaq_200'])
        self.assertTrue(rule.loc[rule.index < listing].isna().all().all())
        self.assertGreater(len(rule.loc[listing:].dropna()),0)
        np.testing.assert_array_less(rule.dropna().sum(axis=1),1.000001)

    def test_nasdaq_decisions_and_defensive_hedge(self):
        dates = pd.bdate_range('2015-01-01',periods=80)
        p = pd.DataFrame({'QQQ':np.linspace(100,130,len(dates)), 'TQQQ':20., 'SQQQ':10.},index=dates)
        spec = {**GRID['nasdaq_200'], 'frequency':'daily', 'lookback':10,'momentum_window':4,'vol_window':3}
        self.assertEqual(build_signals(p,spec).iloc[-1].to_dict(),{'QQQ':0.,'TQQQ':1.,'SQQQ':0.})
        p.iloc[-1,0] = 80
        self.assertAlmostEqual(build_signals(p,spec).iloc[-1]['SQQQ'],1/3)
        m = pd.DataFrame({'SPY':p.QQQ,'IEF':25.,'GLD':20.})
        hedge = build_signals(m,{**GRID['hedged_equal'],'lookback':10,'vol_window':3,'frequency':'daily'})
        self.assertAlmostEqual(hedge.iloc[-1].SPY,1/3-.5)


if __name__ == '__main__':
    unittest.main()
