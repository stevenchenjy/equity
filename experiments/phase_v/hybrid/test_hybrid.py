"""Cohort, availability, purging, event-time, survival and inference regression checks."""

import unittest
import numpy as np
import pandas as pd
from forecasts import blocks, finite_dot, fit, holm, net_return, partial_one
from inputs import HERE, prior, verify
from panel import HORIZONS, Markets


class HybridTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.m = Markets()
        cls.p = pd.read_csv(
            HERE / "results/decision_panel.csv.gz", parse_dates=["decision"]
        )
        cls.results = HERE / "results"

    def test_finite_native_forecast_contractions(self):
        # This shape reproduces false matmul flags on the native Accelerate build.
        x = (np.arange(300 * 15).reshape(300, 15) % 7) / 7
        with np.errstate(all="raise"):
            values = finite_dot(x, np.ones(15))
            np.testing.assert_allclose(values, x.sum(axis=1), atol=1e-14)
            coef = fit(x, values, np.ones(len(x)))
            self.assertTrue(np.isfinite(finite_dot(x, coef)).all())
        with self.assertRaises(ValueError):
            finite_dot(x, np.repeat(np.nan, 15))
        with self.assertRaises(ValueError):
            fit(x, values, np.zeros(len(x)))
        with self.assertRaises(FloatingPointError):
            finite_dot(np.full((1, 2), np.finfo(float).max), np.ones(2))

    def test_frozen_sources_and_historical_members(self):
        verify()
        self.assertEqual(len(self.p), 1830)
        self.assertEqual(self.p.symbol.nunique(), 34)
        for d, g in self.p.groupby("decision"):
            self.assertEqual(dict(zip(g.symbol, g.sector)), prior.members(d))

    def test_feature_vintage_and_target_time(self):
        for k in ["quarter", "annual"]:
            pre = pd.to_datetime(self.p[k + "_feature_filed"])
            post = pd.to_datetime(self.p[k + "_target_filed"])
            pub = pd.to_datetime(self.p[k + "_public_session"])
            self.assertTrue((pre.dropna() < self.p.loc[pre.notna(), "decision"]).all())
            self.assertTrue(
                (post.dropna() > self.p.loc[post.notna(), "decision"]).all()
            )
            self.assertTrue((pub.dropna() > post[pub.notna()]).all())
        self.assertEqual(
            self.p.groupby(["decision", "sector"]).sector_strength.nunique().max(), 1
        )
        self.assertTrue(
            self.p.loc[self.p.sector == "XLF", "operating_capital_return"].isna().all()
        )
        self.assertTrue(self.p.groupby("symbol").head(12).historic_yield.isna().all())

    def test_no_training_label_overlaps_annual_test(self):
        f = pd.read_csv(
            self.results / "folds.csv",
            parse_dates=["last_training_label", "test_start"],
        )
        self.assertTrue((f.last_training_label < f.test_start).all())
        self.assertFalse(((f.horizon == "252") & (f.fold.eq(2026))).any())

    def test_exits_and_cash_after_wba(self):
        d = pd.Timestamp("2024-02-01")
        ex, r, _ = self.m.outcome(d, "WBA", "126")
        entry = self.m.calendar[self.m.calendar.get_loc(d) + 1]
        stop = pd.Timestamp("2024-02-27")
        expected = (
            self.m.adjusted.loc[stop, "WBA"]
            / self.m.adjusted.loc[entry, "WBA"]
            * self.m.cash.loc[ex]
            / self.m.cash.loc[stop]
            - 1
        )
        self.assertAlmostEqual(r, expected)
        self.assertTrue(
            pd.isna(self.m.outcome(pd.Timestamp("2026-11-02"), "AAPL", "60")[1])
        )

    def test_real_open_to_close_and_costs(self):
        d = pd.Timestamp("2024-01-02")
        ex, r, _ = self.m.outcome(d, "AAPL", "intraday")
        self.assertEqual(ex, pd.Timestamp("2024-01-03"))
        self.assertEqual(r, self.m.session.loc[ex, "AAPL"])
        self.assertLess(net_return(r, 0.002), net_return(r, 0.0005))
        due = self.p[self.p.decision.eq(d)].iloc[0]
        self.assertEqual(due.report_due_1, "2024-01-03")
        self.assertEqual(due.exit_1, "2024-01-04")

    def test_sector_collinear_and_symmetric_inference(self):
        g = self.p[self.p.decision == pd.Timestamp("2024-01-02")]
        self.assertTrue(np.isnan(partial_one(g, "sector_strength", "ret_60")))
        self.assertTrue(np.isnan(blocks([0.1, 0.2], 12)[0]))
        self.assertEqual(blocks(np.repeat(0.1, 32)), blocks(np.repeat(0.1, 32)))
        np.testing.assert_allclose(
            holm(pd.Series([0.02, 0.01, np.nan])).dropna(), [0.02, 0.02]
        )

    def test_company_accessions_and_primary_readback(self):
        q = pd.read_csv(self.results / "company_horizons.csv")
        q = q[
            (q.model == "both")
            & (q.within_sessions == "next")
            & (q.target == "quarter")
        ].iloc[0]
        pred = (
            pd.read_csv(self.results / "forecasts.csv.gz")
            .query('horizon=="quarter"')
            .sort_values("decision")
            .drop_duplicates(["symbol", "accession"])
        )
        self.assertEqual(len(pred), q.unique_accessions)
        self.assertAlmostEqual(((pred.both - pred.actual) ** 2).mean(), q.mse)
        first = pd.read_csv(self.results / "primary.csv").iloc[0]
        sleeves = pd.read_csv(self.results / "ranked_sleeves.csv.gz")
        vals = sleeves.query('model=="both" and horizon=="60"').top6_vs_base
        self.assertEqual(len(vals), first.n)
        self.assertAlmostEqual(vals.mean(), first.estimate)

    def test_acceptance_timestamps_and_early_closes(self):
        from acceptance import close_stamp

        self.assertEqual(
            close_stamp("2024-07-03"), pd.Timestamp("2024-07-03T17:00:00Z")
        )
        self.assertEqual(
            close_stamp("2024-01-02"), pd.Timestamp("2024-01-02T21:00:00Z")
        )
        f = pd.read_csv(self.results / "acceptance_labels.csv.gz")
        known = f[f.accession.notna()]
        for col in ["window_start_utc", "window_end_utc", "accepted_utc"]:
            known = known.assign(**{col: pd.to_datetime(known[col], utc=True)})
        self.assertTrue((known.accepted_utc > known.window_start_utc).all())
        self.assertTrue((known.accepted_utc <= known.window_end_utc).all())
        one = known[known.horizon == 1]
        self.assertEqual(one.accession.nunique(), 20)
        self.assertEqual(one.symbol.nunique(), 9)

    def test_quarterly_earnings_release_context(self):
        ctx = pd.read_csv(
            self.results / "quarter_release_context.csv", dtype={"horizon": str}
        )
        one = ctx[(ctx.horizon == "1") & (ctx.model == "both")]
        self.assertEqual(list(one.context), ["on_or_after_results_8k_event_date"])
        self.assertEqual(int(one.distinct_filings.sum()), 20)
        source = pd.read_csv(HERE / "data/earnings_context.csv.gz")
        established = source.dropna(subset=["event_date"])
        self.assertTrue((established.quarter_end <= established.event_date).all())
        self.assertTrue((established.event_date <= established.filing_date).all())
        self.assertTrue((source.event_date.notna() == source.matching_8ks.eq(1)).all())

    def test_report_missingness_and_event_membership(self):
        prev = pd.read_csv(self.results / "report_arrival.csv")
        self.assertTrue((prev.signed_labels_within <= prev.forms_within).all())
        self.assertTrue((prev.forms_within <= prev.fully_observed_windows).all())
        cols = pd.read_csv(
            self.results / "filing_event_labels.csv.gz",
            parse_dates=["filed", "decision"],
        )
        self.assertTrue((cols.filed < cols.decision).all())
        self.assertFalse(cols.duplicated(["accession", "horizon"]).any())
        self.assertTrue(
            all(s in prior.members(d) for s, d in zip(cols.symbol, cols.decision))
        )


if __name__ == "__main__":
    unittest.main()
