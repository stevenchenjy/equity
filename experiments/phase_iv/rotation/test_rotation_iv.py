import unittest
from pathlib import Path

import numpy as np
import pandas as pd

from study import COMPONENTS, HERE, forecast_scores, removed


class RotationTests(unittest.TestCase):
    def setUp(self):
        self.out = HERE / "results"

    def test_prior_nav_dollar_identity_and_selected_path(self):
        frame = pd.read_csv(self.out / "daily_attribution.csv.gz")
        np.testing.assert_allclose(
            frame[COMPONENTS].sum(axis=1), frame.change_in_nav, atol=1e-6
        )
        np.testing.assert_allclose(
            frame.change_in_nav / frame.prior_nav, frame.frozen_return, atol=1e-11
        )
        actual = frame[frame.period == "recent"]
        self.assertEqual(len(actual), 229)
        self.assertAlmostEqual(actual.change_in_nav.sum(), 11457.927381, places=5)
        by_exposure = pd.read_csv(self.out / "exposure_timing.csv")
        np.testing.assert_allclose(
            by_exposure.constant_exposure_market_usd
            + by_exposure.time_varying_market_usd
            + by_exposure.tracking_usd
            + by_exposure.cash_usd
            + by_exposure.fees_usd,
            by_exposure.total_pnl,
            atol=1e-6,
        )

    def test_both_shared_date_bases_and_own_day_choice(self):
        idx = pd.bdate_range("2025-01-01", periods=12)
        frame = pd.DataFrame(
            {
                "frozen": np.linspace(-0.03, 0.03, 12),
                "qqq": np.linspace(0.04, -0.01, 12),
            },
            index=idx,
        )
        results = removed(frame)
        rows = results[results.removed.eq(1)].set_index(["anchor", "portfolio"])
        self.assertEqual(rows.loc[("frozen", "qqq"), "dates"], idx[-1].strftime("%F"))
        self.assertEqual(rows.loc[("qqq", "frozen"), "dates"], idx[0].strftime("%F"))
        self.assertEqual(rows.loc[("own", "qqq"), "dates"], idx[0].strftime("%F"))
        self.assertAlmostEqual(
            rows.loc[("frozen", "qqq"), "remaining_return"],
            (1 + frame.qqq.iloc[:-1]).prod() - 1,
        )

    def test_forecast_clock_forecasts_future_holding_intervals(self):
        frame = pd.read_csv(
            self.out / "weekly_calls.csv",
            parse_dates=["signal_date", "entry_close", "next_entry_close"],
        )
        prices = pd.read_csv(
            HERE.parents[1] / "phase_ii/data/prices.csv.gz",
            index_col="date",
            parse_dates=True,
        ).QQQ
        expected = (
            prices.loc[frame.next_entry_close].to_numpy()
            / prices.loc[frame.entry_close].to_numpy()
            - 1
        )
        np.testing.assert_allclose(frame.forward_qqq, expected, atol=1e-12)
        for _, g in frame.groupby("period"):
            self.assertTrue((g.signal_date < g.entry_close).all())
            self.assertTrue(
                np.array_equal(
                    g.next_entry_close.iloc[:-1].to_numpy(),
                    g.entry_close.iloc[1:].to_numpy(),
                )
            )
        # Balanced accuracy ignores abstentions. The artificial forecast below is perfect.
        self.assertEqual(
            forecast_scores(np.array([1.0, -1.0, 0]), np.array([0.1, -0.02, 0.3]))[0],
            0.5,
        )

    def test_annual_fits_use_finished_year_and_apply_next_close(self):
        fits = pd.read_csv(
            self.out / "annual_fits.csv",
            parse_dates=["training_last", "first_signal", "first_fill"],
        )
        self.assertEqual(fits.application_year.tolist(), list(range(2012, 2027)))
        self.assertTrue((fits.training_last == fits.first_signal).all())
        self.assertTrue((fits.first_fill.dt.year == fits.application_year).all())
        self.assertTrue((fits.first_signal < fits.first_fill).all())
        fresh = pd.read_csv(self.out / "controls.csv")
        weight = fresh.loc[
            (fresh.portfolio == "risk_qqq") & (fresh.period == "recent"),
            "target_weight",
        ].item()
        self.assertAlmostEqual(fits.iloc[-1].risk_qqq, weight)
        short_years = fits.loc[fits.net_qqq < 0]
        self.assertGreater(len(short_years), 0)
        self.assertTrue((short_years.net_qqq_realized_weight < 0).all())
        self.assertTrue((short_years.net_qqq_borrow_usd > 0).all())

    def test_correction_and_volatility_log_identities(self):
        f = pd.read_csv(self.out / "forecast.csv")
        self.assertTrue((f.holm_p >= f.raw_p - 1e-12).all())
        w = pd.read_csv(self.out / "daily_attribution.csv.gz")
        for sym, k in [("SQQQ", -3), ("TQQQ", 3)]:
            ref = np.log1p(k * w.qqq_return) - k * np.log1p(w.qqq_return)
            np.testing.assert_allclose(w[sym + "_daily_reset_log_gap"], ref, atol=1e-11)
