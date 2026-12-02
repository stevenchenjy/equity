import unittest

import numpy as np
import pandas as pd

from inputs_2026 import ANCHOR, HERE, P2, load
from study import BENCHMARKS,BANKS,CONF
from audit_ledgers import account
from run import known_rates


class ReservedTests(unittest.TestCase):
    def test_complete_annual_filings_and_prefix(self):
        prices,facts,factors,_=load(HERE/"data")
        past=pd.read_csv(HERE.parent/"data/prices.csv.gz",index_col="date",parse_dates=True)[BANKS]
        pd.testing.assert_frame_equal(prices.loc[:ANCHOR],past,check_names=False)
        self.assertEqual(factors.index[-1],pd.Timestamp("2026-09-30"))
        self.assertEqual(prices.index[-1],pd.Timestamp("2026-11-30"))
        new=facts[facts.fiscal_end=="2025-12-31"]
        self.assertEqual(set(new.symbol),set(BANKS))
        self.assertTrue(new.accession.is_unique)
        scores=pd.read_csv(HERE/"results/signal_sources.csv",parse_dates=["decision","filed","usable_on","fiscal_end"])
        new_scores=scores[scores.fiscal_end.dt.year==2025]
        self.assertTrue((new_scores.decision>=new_scores.usable_on).all())
        self.assertEqual(new_scores.decision.min(),pd.Timestamp("2026-03-02"))
        self.assertEqual(set(new_scores.symbol),set(BANKS))

    def test_primary_family_and_extended_prefix(self):
        common=pd.read_csv(HERE/"results/common_factors/returns.csv.gz",index_col="date")
        full=pd.read_csv(HERE/"results/full_market/returns.csv.gz",index_col="date")
        pd.testing.assert_frame_equal(common,full.loc[common.index])
        self.assertEqual(len(common),187)
        self.assertEqual(len(full),229)
        self.assertEqual(set(common.columns),set(CONF["candidates"]) | set(BENCHMARKS))
        u=pd.read_csv(HERE/"results/common_factors/uncertainty.csv")
        self.assertEqual(set(u.strategy),set(CONF["candidates"])-{"banks_equal"})

    def test_persisted_reserved_accounts_reconcile(self):
        prices,_,_,_=load(HERE/"data")
        refs=pd.read_csv(P2/"data/prices.csv.gz",index_col="date",parse_dates=True)
        prices=prices.join(refs[["SPY","QQQ","TQQQ"]])
        rates=pd.read_csv(P2/"data/rates.csv.gz",index_col="date",parse_dates=True).annual_rate
        cash=known_rates(rates,prices.index)
        metrics=pd.read_csv(HERE/"results/metrics.csv")
        settings={**CONF["execution_scenarios"]["base"],"starting_capital":100000}
        for period in ["common_factors","full_market"]:
            folder=HERE/"results"/period
            d=pd.read_csv(folder/"equity_curves.csv.gz",parse_dates=["date"])
            f=pd.read_csv(folder/"trades.csv.gz",parse_dates=["date","signal_date"])
            c=pd.read_csv(folder/"closed_lots.csv.gz",parse_dates=["entry_date","exit_date"])
            m=metrics.query("period==@period and scenario=='base'").set_index("strategy")
            for n,g in d.groupby("strategy"):
                audit=account(n,g.set_index("date"),f[f.strategy==n],c[c.strategy==n],prices,cash,settings,m.loc[n])
                self.assertEqual(audit[0],len(g)-1)


if __name__=="__main__":
    unittest.main()
