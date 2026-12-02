"""Focused clock, share-unit, funded ledger, and published result checks."""

import sys
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from allocations import equal_risk, optimize
from entry import RULES, fill_clock, slot
from funded import metrics
from inputs import RESULT, STOCKS
from ledger import arrays, simulate
from market import market
from statistics_tools import paired


def synthetic(prices, rates=None, settle=None):
    p = np.asarray(prices, float)
    n, k = p.shape
    return dict(
        dates=pd.bdate_range("2024-01-02", periods=n),
        names=["A", "SH"][:k],
        p=p,
        split=np.ones_like(p),
        div=np.zeros_like(p),
        equiv=np.zeros_like(p),
        rates=np.zeros(n) if rates is None else rates,
        settle=np.arange(n) + 2 if settle is None else settle,
        release=np.arange(n) + 4,
    )


class Clock(unittest.TestCase):
    def test_pullback_stop_next_open_and_incomplete_tranche(self):
        a = np.array([100, 100, 97, 85, 86, 89, 91, 90.0])
        op = np.array([100, 110, 101, 84, 88, 90, 91, 92.0])
        args = (a, op, 0, 7, np.full(8, 100), 0.02, False, np.zeros(8, bool))
        self.assertEqual(fill_clock("pullback", *args)[0], [(3, False, 1.0)])
        self.assertEqual(
            fill_clock("trailing", *args)[1], 2
        )  # 100 close vs 110 entry → fill following 101 open
        self.assertFalse(fill_clock("valuation", *args)[0])
        self.assertEqual(
            fill_clock("staged", a, op, 0, 4, args[4], 0.02, True, args[-1])[0],
            [(1, False, 1 / 3), (3, False, 1 / 3)],
        )
        self.assertEqual(fill_clock("next_close", *args)[0], [(1, True, 1.0)])

    def test_proxy_does_not_inspect_future_before_fill(self):
        n = 15
        close = np.full(n, 100.0)
        op = close.copy()
        thesis = np.zeros(n, bool)
        thesis[5] = True
        args = (close, op, 1, 11, close, 0.02, True, thesis)
        self.assertEqual(fill_clock("thesis_exit", *args)[1], 6)
        self.assertEqual(fill_clock("time_exit", *args)[1], 11)
        immediate = slot(
            ([(2, False, 1.0)], 11, 1), close, op, close, op, np.zeros(n), 1, 11, 0.0005
        )
        self.assertAlmostEqual(immediate["net_return"], (1 - 0.0005) / (1 + 0.0005) - 1)
        self.assertAlmostEqual(immediate["execution_cost"], -immediate["net_return"])

    def test_funding_delay_and_prior_close_size(self):
        a = synthetic(
            [
                [100, 100],
                [110, 100],
                [110, 100],
                [110, 100],
                [110, 100],
                [110, 100],
                [110, 100],
            ]
        )
        t = {0: {"A": 1.0}, 2: {"SH": 1.0}}
        f, tr = simulate(a, t, 1000, 1, 0, True)
        self.assertEqual(tr.quantity.to_list(), [9, -9, 10])
        self.assertEqual(tr.date.to_list(), [a["dates"][i] for i in [1, 3, 5]])
        self.assertAlmostEqual(f.iloc[2].receivables, 990)
        self.assertAlmostEqual(f.iloc[2].settled_cash, 10)
        self.assertTrue(np.allclose(f.nav, 1000))
        self.assertEqual(f.iloc[1].rounded_target_dollars, 0)

    def test_dividend_receivable_split_and_cash_account(self):
        a = synthetic(
            [
                [80, 100],
                [80, 100],
                [40, 100],
                [39, 100],
                [39, 100],
                [39, 100],
                [39, 100],
                [39, 100],
            ]
        )
        a["split"][2, 0] = 2
        a["div"][3, 0] = 1
        f, tr = simulate(a, {0: {"A": 1}}, 800, 1, 0, True)
        self.assertEqual(tr.quantity.to_list(), [10])
        self.assertAlmostEqual(f.iloc[2].receivables, 20)
        self.assertAlmostEqual(f.iloc[2].settled_cash, 0)
        self.assertAlmostEqual(f.iloc[-1].settled_cash, 20)
        self.assertTrue(np.allclose(f.nav, 800))

    def test_fractional_availability_and_minimum(self):
        a = synthetic([[600, 100], [600, 100], [640, 100], [650, 100]])
        whole, tr = simulate(a, {0: {"A": 1}}, 150, 1, 0, True)
        fractional, tf = simulate(a, {0: {"A": 1}}, 150, 0.001, 0, True)
        self.assertTrue(tr.empty)
        self.assertEqual(tf.quantity.to_list(), [0.25])
        self.assertAlmostEqual(fractional.iloc[-1].nav, 162.5)
        small, tr = simulate(a, {0: {"A": 0.05}}, 150, 0.001, 0, True)
        self.assertTrue(tr.empty)
        self.assertTrue((whole.invested == 0).all())

    def test_risk_and_holm(self):
        cov = np.array(
            [[0.04, 0.012, 0.017], [0.012, 0.09, 0.035], [0.017, 0.035, 0.15]]
        )
        w = equal_risk(cov)
        contribution = w * (cov @ w)
        self.assertLess(np.ptp(contribution), 1e-8)
        self.assertTrue(np.allclose(optimize(-np.ones(3), 4 * cov), 0))
        series = np.arange(-5, 5.0)[:, None] * np.ones((1, 3))
        estimates = paired(series, 3)
        self.assertTrue((estimates[-1] >= estimates[-2]).all())


class Published(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.m = market()

    def test_historical_actions_and_transition(self):
        m = self.m
        ratio = m.unit.NVDA / m.raw.NVDA
        self.assertAlmostEqual(ratio.loc["2024-06-07"], 10.0)
        self.assertAlmostEqual(ratio.loc["2024-06-10"], 1.0)
        self.assertEqual(m.split.at[pd.Timestamp("2024-04-01"), "MMM"], 1)
        self.assertGreater(m.equivalent.at[pd.Timestamp("2024-04-01"), "MMM"], 0)
        for trade, due in [
            ("2024-05-24", "2024-05-29"),
            ("2024-05-28", "2024-05-29"),
            ("2024-10-11", "2024-10-15"),
        ]:
            self.assertEqual(
                m.dates[m.settle[m.dates.get_loc(trade)]], pd.Timestamp(due)
            )

    def test_published_slots_match_archived_cohorts(self):
        x = pd.read_csv(RESULT / "opportunity_slots.csv.gz")
        old = pd.read_csv(STOCKS / "results/targets.csv.gz")
        for name in ["distribution_yield", "residual"]:
            slots = x[(x.cohort == name) & (x.rule == "immediate") & (x.bps == 5)]
            historical = old[
                (old.strategy == "stock_" + name) & (old.decision.isin(slots.decision))
            ]
            self.assertEqual(
                set(zip(slots.decision, slots.symbol)),
                set(zip(historical.decision, historical.symbol)),
            )
            per_rule = x[x.cohort == name].groupby(["rule", "bps"]).size()
            self.assertEqual(len(per_rule), 2 * len(RULES))
            self.assertTrue((per_rule == len(slots)).all())
            self.assertTrue((slots.decision < slots.window_end).all())

    def test_published_funded_records(self):
        meta = pd.read_csv(RESULT / "allocation_summary.csv")
        daily = pd.read_csv(RESULT / "allocation_daily_primary.csv.gz")
        trades = pd.read_csv(RESULT / "allocation_trades_primary.csv.gz")
        self.assertTrue((trades.decision < trades.date).all())
        self.assertTrue(np.allclose(trades.quantity, np.round(trades.quantity)))
        self.assertTrue((daily.settled_cash >= -1e-6).all())
        self.assertTrue(
            np.allclose(
                daily.nav * (1 - daily.invested),
                daily.settled_cash + daily.receivables,
                rtol=1e-8,
                atol=3e-6,
            )
        )
        for method, g in daily.groupby("method"):
            row = meta.query(
                'method==@method and period=="all" and units=="whole" and capital==25000 and bps==5'
            ).iloc[0]
            self.assertAlmostEqual(metrics(g)["cagr"], row.cagr)
            self.assertAlmostEqual(
                g.cost.sum(), trades[trades.method == method].cost.sum(), places=6
            )
        self.assertEqual(len(meta[meta.period == "all"]), 208)
        target = pd.read_csv(RESULT / "allocation_targets.csv.gz")
        self.assertTrue(
            np.allclose(
                target.groupby(["decision", "method"]).weight.sum(), 1.0, atol=1e-8
            )
        )


if __name__ == "__main__":
    unittest.main()
