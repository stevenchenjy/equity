import importlib.util
import json
from pathlib import Path
import sys
import unittest

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from records import stamp

spec = importlib.util.spec_from_file_location(
    "phase_v_historical_study", HERE / "study.py"
)
loaded = importlib.util.module_from_spec(spec)
spec.loader.exec_module(loaded)
HORIZONS, case_outcomes, interval, relative_path, scenario = (
    loaded.HORIZONS,
    loaded.case_outcomes,
    loaded.interval,
    loaded.relative_path,
    loaded.scenario,
)
from validation import same_date


class DecisionHistoryTests(unittest.TestCase):
    def test_missing_price_breaks_whole_path(self):
        self.assertIsNone(relative_path(np.array([100, np.nan, 104]), 0, 2))
        self.assertIsNone(relative_path(np.array([100, 104]), 0, 2))

    def test_excursions_include_opening_zero_and_relative_uses_arithmetic_difference(
        self,
    ):
        prices = {
            "A": np.array([100.0, 115.0, 110.0]),
            "SPY": np.array([100.0, 105.0, 104.0]),
            "SECTOR": np.array([120.0, 110.0, 180.0]),
        }
        v = case_outcomes("A", 0, 2, prices, "SECTOR", "SPY")
        self.assertAlmostEqual(v["mae"], 0)
        self.assertAlmostEqual(v["mfe"], 0.15)
        self.assertAlmostEqual(v["active"], 0.06)
        self.assertAlmostEqual(v["sector_active"], -0.40)
        self.assertEqual(case_outcomes("A", 0, 3, prices, "SECTOR", "SPY"), {})

    def test_target_basis_denominator_and_first_touch(self):
        prices = np.array([100.0, 95.0, 88.0, 102.0])
        self.assertEqual(scenario(prices, 0, 1, 2, 50.0, 88.0), {})
        v = scenario(prices, 0, 1, 2, 100.0, 90.0)
        self.assertEqual(v["target_first_close"], 1)
        self.assertAlmostEqual(v["target_abs_pct_error"], abs(90 / 102 - 1))
        self.assertEqual(scenario(prices, 2, 1, 1, 88.0, 90.0), {})

    def test_timezone_and_narrow_samples(self):
        self.assertEqual(
            stamp("2026-11-02T01:00:00+00:00").date().isoformat(), "2026-11-01"
        )
        with self.assertRaises(ValueError):
            stamp("2026-11-01")
        self.assertTrue(
            np.isnan(
                interval(
                    pd.DataFrame({"active": [0.0, 0.10], "origin": ["d1", "d2"]}), 5
                )[0]
            )
        )

    def test_disposition_requires_same_date(self):
        f = pd.DataFrame(
            [
                ["research_assessment", "supported", 5, "a", 0.04],
                ["research_assessment", "rejected", 5, "b", -0.30],
                ["research_assessment", "rejected", 5, "a", 0.02],
            ],
            columns=["source", "action", "horizon", "origin", "active"],
        )
        r = same_date(f)
        v = r[(r.horizon == 5) & (r.comparison == "rejected")].iloc[0]
        self.assertEqual(v.paired_origin_dates, 1)
        self.assertAlmostEqual(v.supported_minus_comparator, 0.02)

    def test_published_results_have_six_complete_denominators_and_no_private_columns(
        self,
    ):
        q = pd.read_csv(HERE / "results/quality.csv")
        for _, g in q.groupby(["source", "action"]):
            self.assertEqual(set(g.horizon), set(HORIZONS))
        self.assertTrue((q.measured <= q.mature_calendar_cases).all())
        self.assertTrue((q.mature_calendar_cases <= q.origin_symbol_cases).all())
        self.assertTrue((q.sector_measured <= q.measured).all())
        self.assertTrue((q[q.horizon == 126].measured == 0).all())
        self.assertFalse(
            set(q)
            & {
                "ticker",
                "symbol",
                "account",
                "shares",
                "cash",
                "price",
                "execution_id",
                "plan_id",
                "reference",
            }
        )
        c = json.loads((HERE / "results/coverage.json").read_text())
        self.assertEqual(c["as_recorded_rows"]["recommendation"], 7310)
        self.assertEqual(
            c["delivery"]["with_archived_decision"]
            + c["delivery"]["missing_archived_decision"],
            c["delivery"]["sent_receipts"],
        )
        self.assertEqual(c["sealed_score_snapshots_with_mature_one_session"], 0)
