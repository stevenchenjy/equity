"""Isolated accounting and next-close execution regression tests."""
import unittest

import numpy as np
import pandas as pd

from engine import simulate


NO_COST = dict(starting_capital=100.0, commission_bps=0, half_spread_bps=0,
               slippage_bps=0, short_borrow_bps=0, financing_spread_bps=0)


def example(marks, signals, settings=None, rates=None, dates=None):
    index = pd.DatetimeIndex(dates) if dates is not None else pd.bdate_range("2020-01-02", periods=len(marks))
    prices = pd.DataFrame(marks, index=index, columns=["ETF"])
    targets = pd.DataFrame(signals, index=index, columns=["ETF"])
    rates = pd.Series(rates if rates is not None else 0.0, index=index)
    return simulate(prices, targets, rates, {**NO_COST, **(settings or {})})


class EngineTests(unittest.TestCase):
    def test_next_close_marks_before_orders_and_holds_cash_anchor(self):
        daily, fills, trades = example([10, 20, 16, 18], [1, np.nan, 0, np.nan])
        np.testing.assert_allclose(daily.equity, [100, 100, 80, 90])
        self.assertEqual(list(fills.date), [daily.index[1], daily.index[3]])
        self.assertEqual(list(fills.signal_date), [daily.index[0], daily.index[2]])
        self.assertEqual(trades.iloc[0].net_pnl, -10)
        self.assertEqual(trades.iloc[0].holding_days, (daily.index[3] - daily.index[1]).days)

    def test_previous_close_sets_reduction_units_before_price_gap(self):
        daily, fills, _ = example([10, 10, 20, 30], [1, 0.5, np.nan, np.nan])
        self.assertEqual(fills.iloc[1].units, 5)
        self.assertEqual(daily.cash.iloc[2], 100)
        self.assertEqual(daily.equity.iloc[3], 250)

    def test_fixed_dollar_addition_does_not_anticipate_price_jump(self):
        daily, fills, _ = example([10, 20, 40], [0.5, 1, np.nan])
        self.assertEqual(fills.iloc[0].notional, 50)
        self.assertEqual(fills.iloc[1].notional, 50)
        self.assertEqual(daily.equity.iloc[-1], 150)

    def test_fifo_fees_and_losses_reconcile_with_realized_account(self):
        daily, fills, trades = example([10, 10, 12, 8, 9], [0.4, 1, 0.5, 0, np.nan],
                                      {"commission_bps": 20, "half_spread_bps": 50, "slippage_bps": 30})
        self.assertTrue((trades.net_pnl < 0).any())
        self.assertTrue((fills.execution_price[fills.side == 'sell'] < fills.mark[fills.side == 'sell']).all())
        self.assertAlmostEqual(fills.transaction_cost.sum(), trades.transaction_cost.sum())
        self.assertAlmostEqual(100 + trades.net_pnl.sum(), daily.equity.iloc[-1])
        self.assertAlmostEqual(daily.cash.iloc[-1], daily.equity.iloc[-1])
        self.assertTrue((daily.cash >= -1e-11).all())

    def test_act365_interest_and_financing(self):
        dates = ["2020-01-02", "2020-01-03", "2020-01-06"]
        daily, _, _ = example([10]*3, [2, np.nan, np.nan], {"financing_spread_bps": 200},
                              [0, 0, 0.03], dates)
        self.assertAlmostEqual(daily.financing_cost.iloc[-1], 100 * 0.05 * 3 / 365)
        savings, fills, _ = example([10]*3, [np.nan]*3, rates=[0, 0.01, 0.03], dates=dates)
        self.assertEqual(len(fills), 0)
        self.assertAlmostEqual(savings.equity.iloc[-1], 100 * (1 + 0.01/365) * (1 + 0.03*3/365))

    def test_short_proceeds_restricted_and_trade_includes_borrow(self):
        dates = ["2020-01-02", "2020-01-03", "2020-01-06"]
        daily, _, trades = example([10,10,9], [-1,0,np.nan], {"short_borrow_bps": 100, "shortable": ["ETF"]},
                                   [0, 0, 0.03], dates)
        self.assertAlmostEqual(daily.cash_interest.iloc[-1], 100 * 0.03 * 3/365)
        self.assertAlmostEqual(daily.borrow_cost.iloc[-1], 100 * 0.01 * 3/365)
        self.assertEqual(trades.iloc[0].direction, "short")
        self.assertAlmostEqual(trades.borrow_cost.sum(), daily.borrow_cost.sum())
        self.assertAlmostEqual(daily.equity.iloc[-1], 100 + trades.net_pnl.sum() + daily.cash_interest.sum())

    def test_unavailable_short_and_later_recall(self):
        daily, fills, _ = example([10]*4, [-1]*4)
        self.assertTrue(fills.empty)
        self.assertTrue(daily.short_restricted.iloc[-1])
        idx = pd.bdate_range("2020-01-02", periods=4)
        availability = pd.DataFrame({"ETF": [True,True,False,False]}, index=idx)
        daily, fills, trades = example([10]*4, [-1,np.nan,np.nan,np.nan],
                                      {"shortable": ["ETF"], "short_availability": availability})
        self.assertEqual(list(fills.reason), ["rebalance", "borrow_recall"])
        self.assertEqual(fills.iloc[-1].date, idx[3])
        self.assertAlmostEqual(trades.net_pnl.sum(), 0)

    def test_withdrawn_locate_prevents_short_at_fill_even_during_reversal(self):
        idx = pd.bdate_range("2020-01-02", periods=4)
        availability = pd.DataFrame({"ETF": [True,True,False,False]}, index=idx)
        daily, fills, trades = example([10,10,9,9], [1,-1,np.nan,np.nan],
                                      {"shortable": ["ETF"], "short_availability": availability})
        self.assertTrue(daily.short_restricted.iloc[2])
        self.assertAlmostEqual(daily.gross_exposure.iloc[2], 0)
        self.assertEqual(list(trades.direction), ["long"])
        self.assertEqual(list(fills.units), [10,10])

    def test_margin_call_fills_only_the_next_close(self):
        daily, fills, _ = example([10,10,6,5.5,8], [5,np.nan,2,np.nan,np.nan])
        self.assertEqual(daily.gross_exposure.iloc[1], 2)
        self.assertTrue(daily.order_scaled.iloc[1])
        self.assertTrue(daily.margin_breach.iloc[2])
        self.assertFalse(daily.liquidation.iloc[2])
        self.assertTrue(daily.liquidation.iloc[3])
        self.assertEqual(fills.iloc[-1].execution_price, 5.5)
        self.assertEqual(daily.cash.iloc[-1], 10)

    def test_default_preserves_observed_deficit_and_disables_new_risk(self):
        daily, fills, _ = example([10,10,4,3,100], [2,np.nan,2,2,2])
        np.testing.assert_allclose(daily.equity, [100,100,-20,-40,-40])
        self.assertTrue(daily.insolvent.iloc[-1])
        self.assertTrue(np.isnan(daily.daily_return.iloc[3]))
        self.assertEqual(len(fills), 2)

    def test_unborn_security_and_missing_held_or_execution_mark(self):
        with self.assertRaisesRegex(ValueError, "signal mark"):
            example([np.nan,10,10], [1,np.nan,np.nan])
        with self.assertRaisesRegex(ValueError, "execution mark"):
            example([10,np.nan,10], [1,np.nan,np.nan])
        with self.assertRaisesRegex(ValueError, "held mark"):
            example([10,10,np.nan], [1,np.nan,np.nan])
        daily, fills, _ = example([np.nan,10,11], [np.nan,1,np.nan])
        self.assertEqual(len(fills), 1)
        self.assertEqual(daily.equity.iloc[-1], 100)

    def test_unsignaled_turnover_and_sparse_targets(self):
        idx = pd.bdate_range("2020-01-02", periods=3)
        prices = pd.DataFrame({"E": [10,12,9], "B": [4,4,4]}, index=idx)
        targets = pd.DataFrame({"B": [0.25], "E": [0.75]}, index=idx[:1])
        daily, fills, _ = simulate(prices, targets, pd.Series(0.0, index=idx), NO_COST)
        self.assertEqual(len(fills), 2)
        self.assertEqual(daily.turnover.iloc[-1], 0)
        self.assertAlmostEqual(daily.weight_E.iloc[-1], 56.25 / 81.25)
        with self.assertRaisesRegex(ValueError, 'target vector'):
            simulate(prices, targets.assign(B=np.nan), pd.Series(0.0, index=idx), NO_COST)

    def test_reversal_tracks_both_directional_legs(self):
        daily, fills, trades = example([10,10,12,11], [1,-1,0,np.nan], {"shortable": ["ETF"]})
        self.assertEqual(list(trades.direction), ["long", "short"])
        self.assertEqual(len(fills), 3)
        self.assertAlmostEqual(trades.gross_pnl.sum() + 100, daily.cash.iloc[-1])


if __name__ == '__main__':
    unittest.main()
