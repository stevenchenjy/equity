import unittest

import numpy as np
import pandas as pd

from core import CFG, Market, settings
from diagnostics import bands, scenario_values
from study import prior_scale


class DesignTests(unittest.TestCase):
    def test_reserved_scale_never_reads_reserved_outcomes(self):
        dates=pd.bdate_range("2023-01-02","2026-11-30")
        hist=pd.DataFrame({"rule":np.random.default_rng(31).normal(0,.01,len(dates))},index=dates)
        initial=prior_scale(hist,"rule",2026)
        hist.loc["2026":,"rule"]=100
        hist.loc[:"2023-12-31","rule"]=-50
        self.assertEqual(initial,prior_scale(hist,"rule",2026))

    def test_three_times_hypothesis_and_standard_margin_constraint(self):
        s={"symbols":["SPY"],"leverage":3}
        self.assertAlmostEqual(settings(s)["initial_margin"],1/3)
        self.assertEqual(settings(s,scaled=True)["initial_margin"],.5)
        self.assertEqual(settings(s,{"max_gross":2,"initial_margin":.5})["max_gross"],2)
        self.assertEqual(settings({"symbols":["TQQQ"],"leverage":1})["initial_margin"],.5)

    def test_two_day_gap_before_liquidation(self):
        w=pd.DataFrame({"SPY":[1,3.]})
        z=scenario_values(w,pd.Series({"SPY":-.20}),.25,.001)
        self.assertFalse(z.call.iloc[0])
        self.assertTrue(z.call.iloc[1])
        self.assertAlmostEqual(z.return_day1.iloc[1],-.6)
        self.assertAlmostEqual(z.return_after_gap.iloc[1],-.6-2.4*.08-2.4*.92*.001)
        self.assertAlmostEqual(z.return_after_gap.iloc[0],-.2-.8*.08)

    def test_band_boundary_includes_cash_and_exact_limit(self):
        m=pd.DataFrame({"max_drawdown":[0,.10,.51],"cagr":[.02,.11,.19]},index=["cash","a","b"])
        f=bands(m)
        self.assertEqual(f.iloc[0].winner,"a")
        self.assertEqual(f.iloc[-1].winner,"b")
        self.assertEqual(len(f),len(CFG["bands"])+1)

    def test_extra_session_delay_defers_first_fill_and_exposure(self):
        market=Market.__new__(Market)
        ix=pd.bdate_range("2024-01-02",periods=5)
        market.prices=pd.DataFrame({"SPY":[100,120,200,240,240]},index=ix)
        market.rates=pd.Series(0.,index=ix)
        market.specs={"spy":{"kind":"hold","symbols":["SPY"],"leverage":1}}
        market.signals={"spy":pd.DataFrame(1.,index=ix,columns=["SPY"])}
        terms={"commission_bps":0,"half_spread_bps":0,"slippage_bps":0}
        account=market.account("spy",ix,delay=1,fees=terms)
        self.assertEqual(account[1].iloc[0].date,ix[2])
        self.assertAlmostEqual(account[0].equity.iloc[-1],120000)
