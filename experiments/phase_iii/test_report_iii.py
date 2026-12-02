"""Check numeric claims in the rendered Phase III report against published ledgers."""
from pathlib import Path
import unittest

import numpy as np
import pandas as pd


ROOT = Path(__file__).resolve().parent


def read(relative, **kwargs):
    return pd.read_csv(ROOT / relative, **kwargs)


def prose_percent(value):
    return f"{value:.2%}".replace("-", "−")


class ReportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = (ROOT / "REPORT.md").read_text()

    def test_scaled_lookback_table(self):
        accounts = read("rotation/results/accounts.csv")
        best = read("rotation/results/best_days.csv")
        for window in (126, 200, 252):
            strategy = f"n{window}_scaled"
            base = accounts[(accounts.strategy == strategy) & (accounts.case == "base")].set_index("period")
            removed = best[(best.strategy == strategy) & (best.period == "recent")].set_index("removed")
            values = [
                base.at["history", "cagr"],
                base.at["recent", "total_return"],
                base.at["recent", "max_drawdown"],
                *removed.loc[[1, 3, 5, 10], "remaining_total"],
            ]
            row = " | ".join([f"{window} sessions", *map(prose_percent, values)])
            self.assertIn(f"| {row} |", self.report)

    def test_four_completed_session_returns(self):
        daily = read("results/observed_2026/daily_returns.csv.gz", index_col="date")
        window = daily.loc["2026-11-18":"2026-11-23"]
        self.assertEqual(list(window.index), ["2026-11-18", "2026-11-19", "2026-11-20", "2026-11-23"])
        totals = np.expm1(np.log1p(window).sum())
        for label, key in [
            ("SPY returned", "spy"),
            ("the scaled Nasdaq rule", "n126_scaled"),
            ("the equal-dollar defensive portfolio", "equal_weight"),
            ("the distribution-yield portfolio", "stock_distribution_yield"),
        ]:
            self.assertIn(f"{label} {prose_percent(totals[key])}", self.report)

    def test_attribution_and_financing_rounding(self):
        influence = read("../phase_ii/drivers/nasdaq_concentration.csv").set_index("top_abs_days")
        self.assertIn(f"{prose_percent(influence.at[1, 'share_of_full_net_log_gap'])} of the full-size", self.report)
        positions = read("stocks/results/income_contributions.csv")
        daily = read("stocks/results/daily.csv.gz", usecols=["date", "strategy", "nav"])
        opening = daily[(daily.date == "2025-12-31") & (daily.strategy == "stock_distribution_yield")].nav.item()
        price = positions.price_pnl.sum() / opening
        self.assertIn(f"Price changes contributed {100 * price:.2f} percentage points", self.report)
        comparison = read("implementation/results/comparison.csv").set_index("strategy")
        ordinary = prose_percent(comparison.at["ordinary_1x", "cagr"])
        financed = prose_percent(comparison.at["margin_1.25x", "cagr"])
        self.assertIn(f"raised full-period CAGR from {ordinary} to {financed}", self.report)


if __name__ == "__main__":
    unittest.main()
