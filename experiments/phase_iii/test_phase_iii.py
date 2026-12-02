"""Independent contract and published-output checks for the comparative studies."""

from itertools import combinations
import unittest

import numpy as np
import pandas as pd

from shared import HERE, PHASE2, SCALE, read_dates, selection_risk
from rotation.study import influence, market_counterfactual
from pairs.study import bank_prices, select_pairs
from leaderboard import frontier


class StatisticalTests(unittest.TestCase):
    def test_removal_reprices_only_the_same_session_in_both_paths(self):
        dates = pd.date_range("2020-01-01", periods=12)
        r = pd.Series(np.linspace(-0.1, 0.12, 12), index=dates)
        c = pd.Series(0.01, index=dates)
        loo, best = influence(r, c)
        for date in dates:
            self.assertAlmostEqual(
                loo.at[date, "remove_day_total"], (1 + r.drop(date)).prod() - 1
            )
        self.assertAlmostEqual(
            best.iloc[2].remaining_total, (1 + r.sort_values().iloc[:-5]).prod() - 1
        )
        self.assertAlmostEqual(best.iloc[2].paired_control_total, 1.01**7 - 1)

    def test_removing_a_market_move_preserves_later_returns(self):
        dates = pd.date_range("2020-01-01", periods=6)
        raw = pd.DataFrame(
            {
                s: [100.0, 101.0, 80.0, 70.0, 90.0, 110.0]
                for s in ("QQQ", "TQQQ", "SQQQ", "SPY")
            },
            index=dates,
        )
        modified = market_counterfactual(raw, dates[2])
        self.assertEqual(modified.QQQ.iloc[2], modified.QQQ.iloc[1])
        np.testing.assert_allclose(
            modified.QQQ.pct_change().iloc[3:], raw.QQQ.pct_change().iloc[3:]
        )
        pd.testing.assert_series_equal(raw.SPY, modified.SPY)

    def test_coherent_rank_reduces_selection_penalty_with_one_fewer_trial(self):
        rng = np.random.default_rng(77)
        r = pd.DataFrame(rng.normal(0, 0.01, size=(160, 3)), columns=list("abc"))
        r.a += 0.002
        dsr, splits = selection_risk(r, additional_counts=(52,))
        self.assertEqual(len(splits), 70)
        self.assertTrue(
            (
                dsr.query("assumed_trials==3").dsr.values
                >= dsr.query("assumed_trials==52").dsr.values
            ).all()
        )
        self.assertTrue(splits.failure_fraction.between(0, 1).all())

    def test_weak_dominance_keeps_tied_points(self):
        x = pd.DataFrame(
            {
                "cagr": [0.1, 0.1, 0.09],
                "max_drawdown": [0.2, 0.2, 0.2],
                "volatility": [0.11, 0.11, 0.11],
                "avg_lookthrough_gross": [1, 1, 1],
            },
            index=["a", "b", "c"],
        )
        f = frontier(x)
        self.assertEqual(set(f.loc[f.on_frontier, "strategy"]), {"a", "b"})


class ArtifactTests(unittest.TestCase):
    def test_frozen_account_and_all_lots_reconcile(self):
        new = read_dates(HERE / "rotation/results/recent_returns.csv.gz")
        prior = read_dates(PHASE2 / "results/nested/2026/returns.csv.gz")
        np.testing.assert_allclose(new.n126_scaled, prior.nasdaq_window, atol=1e-11)
        self.assertEqual(SCALE, 0.25963168314082946)
        x = pd.read_csv(HERE / "rotation/results/pnl_reconciliation.csv")
        self.assertEqual(len(x), 12)
        np.testing.assert_allclose(
            x.terminal - x.initial,
            x.market_pnl - x.trading_costs + x.cash_interest - x.financing,
            atol=1e-5,
        )
        np.testing.assert_allclose(
            x.terminal - x.initial,
            x.closed_pnl + x.open_pnl + x.cash_interest - x.financing,
            atol=1e-5,
        )
        fills = pd.read_csv(HERE / "rotation/results/executions.csv.gz")
        self.assertTrue((fills.signal_date < fills.date).all())

    def test_pair_selection_complete_and_time_ordered(self):
        prices = bank_prices()
        form = pd.read_csv(HERE / "pairs/results/formation.csv")
        study = form.query("year==2019")
        self.assertEqual(len(study), len(list(combinations(prices, 2))))
        before = prices.loc[prices.index < pd.Timestamp("2019-01-01")].tail(252)
        chosen, _ = select_pairs(before)
        self.assertEqual(
            {(r["a"], r["b"]) for r in chosen},
            set(zip(study[study.selected].a, study[study.selected].b)),
        )
        self.assertEqual(len({v for p in chosen for v in (p["a"], p["b"])}), 4)
        self.assertTrue((pd.to_datetime(form.formation_last).dt.year < form.year).all())
        annual = pd.read_csv(HERE / "pairs/results/walk_forward.csv")
        self.assertTrue((annual.last_inner < annual.outer_year).all())

    def test_event_dates_and_bounded_options(self):
        events = pd.read_csv(HERE / "events/results/scored_events.csv")
        self.assertEqual(events.accession.nunique(), len(events))
        self.assertTrue((events.public_day < events.decision_close).all())
        self.assertTrue((events.pre_filing_close < events.public_day).all())
        self.assertTrue((events.decision_close < events.earliest_fill).all())
        opt = pd.read_csv(HERE / "derivatives/results/theoretical_spreads.csv")
        self.assertTrue((opt.pnl >= -opt.entry_debit - 1e-8).all())
        self.assertTrue((opt.terminal_payout <= opt.contracts * 100 * 10 + 1e-8).all())
        self.assertTrue(
            (
                opt.entered_delta_exposure.abs()
                <= opt.initial_target_delta_exposure.abs()
            ).all()
        )

    def test_cross_study_tables_from_daily_paths(self):
        for name in ("observed_2022_25", "observed_2026"):
            folder = HERE / "results" / name
            r = read_dates(folder / "daily_returns.csv.gz")
            table = pd.read_csv(folder / "leaderboard.csv", index_col="strategy")
            self.assertFalse(r.isna().any().any())
            self.assertEqual(set(r), set(table.index))
            np.testing.assert_allclose(
                (1 + r[table.index]).prod() - 1, table.net_total, atol=2e-10
            )
            dd = 1 - (1 + r).cumprod() / (1 + r).cumprod().cummax().clip(lower=1)
            np.testing.assert_allclose(
                dd[table.index].max(), table.max_drawdown, atol=2e-10
            )
            self.assertTrue(
                (pd.to_datetime(table.factor_coverage_last) <= r.index[-1]).all()
            )
        risk = pd.read_csv(HERE / "results/2026_prefit_controls.csv")
        self.assertTrue((risk.fit_last < "2026-01-01").all())
        self.assertEqual(set(risk.dimension), {"beta", "volatility"})


if __name__ == "__main__":
    unittest.main()
