import hashlib
import json
import unittest

import numpy as np
import pandas as pd

from sources import DATA,EVENTS,HERE,INITIAL,members
from selection import START,decisions,inputs
from filing_events import events

OUT=HERE/"results"


class StockCoverage(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.a,cls.c,cls.f,cls.r=inputs()
        cls.signals=pd.read_csv(OUT/"signals.csv.gz",parse_dates=["filed","decision"])
        cls.weights=pd.read_csv(OUT/"targets.csv.gz",parse_dates=["decision"])
        cls.daily=pd.read_csv(OUT/"daily.csv.gz",parse_dates=["date"])
        cls.rtn=pd.read_csv(OUT/"returns.csv.gz",index_col="date",parse_dates=True)

    def test_members_and_exits(self):
        self.assertEqual(sum(len(x.split()) for x in INITIAL.values()),30)
        for day,old,new,_,_ in EVENTS:
            self.assertIn(old,members(pd.Timestamp(day)-pd.Timedelta(days=1)))
            self.assertNotIn(old,members(day))
            self.assertIn(new,members(day))
        for day,df in self.signals.groupby("decision"):
            self.assertEqual(set(df.symbol),set(members(day)))
        positions=pd.read_csv(OUT/"positions.csv.gz",parse_dates=["date"])
        wba=positions[positions.strategy=="stock_equal"].set_index("date").weight_WBA
        self.assertGreater(wba.loc["2024-02-26"],0)
        self.assertLess(wba.loc["2024-02-27":].abs().max(),1e-9)
        self.assertEqual(self.signals.symbol.nunique(),34)
        self.assertEqual(len(self.signals),30*self.signals.decision.nunique())

    def test_neutrality_and_disclosure(self):
        self.assertTrue((self.signals.filed.dropna()<self.signals.loc[self.signals.filed.notna(),"decision"]).all())
        for name in ["stock_neutral","stock_sector_spread","stock_deterioration_spread"]:
            z=self.weights[self.weights.strategy==name].merge(self.signals,on=["decision","symbol"],validate="many_to_one")
            self.assertLess(z.groupby(["decision","sector"]).weight.sum().abs().max(),1e-9)
            np.testing.assert_allclose(z.groupby("decision").weight.apply(lambda x:x.abs().sum()),1,atol=1e-9)
            if name=="stock_neutral":
                self.assertLess((z.weight*z.market_beta).groupby(z.decision).sum().abs().max(),1e-9)

    def test_future_observations_cannot_change_formation(self):
        day=pd.Timestamp("2022-03-01")
        w,_=decisions(self.a.loc[:day],self.c.loc[:day],self.f[self.f.filed<day])
        expected=self.weights[self.weights.decision<=day].reset_index(drop=True)
        pd.testing.assert_frame_equal(w,expected,check_exact=False,rtol=1e-9,atol=1e-10)

    def test_reconcile_all_accounts_and_fees(self):
        trades=pd.read_csv(OUT/"trades.csv.gz",parse_dates=["date","signal_date"])
        self.assertTrue((trades.date>trades.signal_date).all())
        self.assertTrue((trades.transaction_cost-trades.notional*.0005).abs().max()<1e-6)
        fees=trades.groupby(["strategy","date"]).transaction_cost.sum()
        for key,g in self.daily.groupby("strategy"):
            g=g.set_index("date")
            np.testing.assert_allclose(g.nav.pct_change().iloc[1:],g.net_return.iloc[1:],atol=1e-10)
            self.assertAlmostEqual(g.transaction_cost.sum(),fees.get(key,pd.Series(dtype=float)).sum(),places=5)
            if key!="stock_nested":np.testing.assert_allclose(self.rtn[key],g.net_return.iloc[1:],atol=1e-11)

    def test_filing_event_intervals(self):
        q=pd.read_csv(DATA/"quarterly.csv.gz",parse_dates=["end","filed"])
        e=events(q,self.a.index)
        self.assertTrue((e.first_signal>e.filed).all())
        intervals=self.a.index.get_indexer(e.last_signal)-self.a.index.get_indexer(e.first_signal)+1
        self.assertTrue(((intervals<=20)&(intervals>0)).all())
        t=pd.read_csv(OUT/"filing_trades.csv.gz",parse_dates=["date","signal_date"])
        self.assertTrue((t.date>t.signal_date).all())
        for n,items in t.groupby("strategy"):
            self.assertAlmostEqual(items.transaction_cost.sum(),pd.read_csv(OUT/"filing_metrics.csv").set_index("strategy").at[n,"transaction_cost"],places=5)

    def test_original_eps_and_split_units(self):
        s=pd.read_csv(OUT/"valuation_signals.csv.gz",parse_dates=["filed","decision"])
        good=s[s.eligibility=="eligible"]
        self.assertEqual(len(good),1810)
        self.assertTrue((good.filed<good.decision).all())
        np.testing.assert_allclose(good.reported_annual_diluted_eps/good.post_filing_vendor_share_factor/good.vendor_close,good.earnings_yield,rtol=1e-9,atol=1e-10)
        wmt=s[(s.symbol=="WMT")&(s.decision=="2024-02-01")].iloc[0]
        self.assertEqual(wmt.post_filing_vendor_share_factor,3.)
        self.assertAlmostEqual(wmt.reported_annual_diluted_eps/(wmt.vendor_close*3),wmt.earnings_yield)
        self.assertEqual(len(pd.read_csv(OUT/"all_16_uncertainty.csv")),16)
        self.assertTrue((s[s["rank"]<=6].groupby("decision").size()==6).all())

    def test_income_mark_and_raw_event_reconciliation(self):
        bridge=pd.read_csv(OUT/"income_nav_bridge.csv")
        np.testing.assert_allclose(bridge.securities+bridge.cash_carry+bridge.execution_fee,bridge.change_nav,atol=1e-5)
        checks=pd.read_csv(OUT/"income_distribution_check.csv.gz")
        self.assertEqual(checks.selected.sum(),72)
        self.assertTrue((checks.selected==checks.reconstructed_top_six).all())
        self.assertLess(checks[checks.selected].difference_bps.abs().max(),.01)
        detail=pd.read_csv(OUT/"income_daily_positions.csv.gz")
        np.testing.assert_allclose(detail.total_pnl,detail.price_pnl+detail.distribution_adjustment_pnl,atol=1e-7)

    def test_data_and_paired_inference(self):
        for name,digest in json.loads((DATA/"manifest.json").read_text())["files"].items():
            self.assertEqual(hashlib.sha256((DATA/name).read_bytes()).hexdigest(),digest)
        u=pd.read_csv(OUT/"uncertainty.csv");self.assertEqual(len(u),13)
        for row in u.itertuples():
            self.assertAlmostEqual(row.annual_mean_difference,252*(self.rtn[row.strategy]-self.rtn[row.comparator]).mean(),places=9)
        checks=pd.read_csv(OUT/"quote_checks.csv");self.assertEqual(len(checks),33);self.assertLess(checks.max_abs_bps.max(),5)
        f=pd.read_csv(OUT/"factor_attribution.csv")
        self.assertFalse(f.annual_alpha.isna().any())
        contributions=f[[x for x in f if x.startswith("contribution_")]].sum(axis=1)
        np.testing.assert_allclose(f.annual_alpha+contributions,f.annual_mean_excess,atol=1e-9)

if __name__=="__main__": unittest.main()
