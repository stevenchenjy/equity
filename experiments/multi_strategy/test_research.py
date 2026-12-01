import json
import unittest

import numpy as np
import pandas as pd

from analytics import drawdown_stats, frontier, uncertainty
from run import CONFIG, account, inputs, known_rates, setup, dates_for
from strategies import evaluate_signals, targets_for_period


class ResearchTests(unittest.TestCase):
    def test_every_signal_is_unchanged_by_future_prices_and_end_of_sample(self):
        # A cut on a middle-of-month day also detects accidental future-rebalance selection.
        prices, _ = inputs("2013-12-31")
        head = prices.loc[:"2012-05-16"]
        changed = prices.copy()
        changed.loc[changed.index > head.index[-1]] *= 0.4
        for name,spec in CONFIG["candidates"].items():
            with self.subTest(name=name):
                observed = evaluate_signals(head,spec)
                pd.testing.assert_frame_equal(observed,evaluate_signals(changed,spec).loc[head.index])

    def test_rate_publication_lag_and_stale_refusal(self):
        obs = pd.Series([0.01,0.13],index=pd.to_datetime(["2020-01-01","2020-01-08"]))
        dates = pd.to_datetime(["2020-01-03","2020-01-14","2020-01-15","2020-02-01"])
        np.testing.assert_allclose(known_rates(obs,dates),[np.nan,.01,.13,np.nan],equal_nan=True)

    def test_censored_drawdown_and_recovery_from_inception(self):
        dates = pd.date_range("2019-01-01",periods=4)
        result = drawdown_stats(pd.Series([1,.6,.8,1],index=dates))
        self.assertAlmostEqual(result["max_drawdown"],.4)
        self.assertEqual(result["dd_trough_to_recovery_days"],2)
        result = drawdown_stats(pd.Series([1,.6,.8,.85],index=dates))
        self.assertTrue(result["dd_censored"])
        self.assertIsNone(result["dd_recovery"])

    def test_return_drawdown_frontier(self):
        m = pd.DataFrame({"cagr":[.10,.05,.20],"max_drawdown":[.10,.15,.30],
                          "volatility":[.13,.15,.25]},index=list("abc"))
        f = frontier(m).query("risk == 'max_drawdown'").set_index("strategy")
        self.assertEqual(f.on_frontier.to_dict(),{"a":True,"b":False,"c":True})

    def test_real_buy_hold_matches_adjusted_benchmark_after_entry(self):
        prices,rates = inputs("2013-12-31")
        signals,_ = setup(prices)
        index = dates_for(prices,"2012-01-01","2012-12-31")
        zero = {k:0.0 for k in ["commission_bps","slippage_bps","half_spread_bps"]}
        nav,fills,_ = account(prices,rates*0,signals,"spy",index,zero)
        self.assertEqual(len(fills),1)
        self.assertEqual(fills.iloc[0].date,index[1])
        self.assertEqual(nav.equity.iloc[1],100000)
        self.assertAlmostEqual(nav.equity.iloc[-1]/100000,
                               prices.SPY[index[-1]]/prices.SPY[index[1]],places=12)

    def test_fixed_seed_bootstrap_and_benchmark_pairing(self):
        rng = np.random.default_rng(11)
        market = rng.standard_normal(95)*.01
        active = rng.standard_normal(95)*.002
        panel = pd.DataFrame({"spy":market,"a":market+active,"b":market+2*active})
        config = {"seed":44,"block_sessions":7,"draws":200}
        frame = uncertainty(panel,["a","b"],config)
        self.assertAlmostEqual(frame.loc[0,"ann_arithmetic_excess_spy"],252*active.mean())
        self.assertAlmostEqual(frame.loc[1,"ci_high"],2*frame.loc[0,"ci_high"])
        self.assertGreaterEqual(frame.max_t_one_sided_adjusted_p.min(),1/201)
        pd.testing.assert_frame_equal(frame,uncertainty(panel,["a","b"],config))


if __name__ == "__main__":
    unittest.main()
