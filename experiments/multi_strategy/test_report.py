"""Verify that the full comparison a reader sees agrees with the generated account metrics."""
import unittest

import pandas as pd

from run import HERE


class ReportArtifactTests(unittest.TestCase):
    def test_displayed_holdout_table_matches_persisted_accounts(self):
        report = (HERE / "REPORT.md").read_text()
        section = report.split("## The full holdout comparison", 1)[1].split("\n## ", 1)[0]
        rows = [line.strip("|").split("|") for line in section.splitlines() if line.startswith("| ")][1:]
        metrics = pd.read_csv(HERE / "results/test/metrics.csv",index_col="strategy")
        self.assertEqual(len(rows),len(metrics))
        for row, (key, result) in zip(rows, metrics.iterrows(),strict=True):
            with self.subTest(strategy=key):
                values = [cell.strip().replace("−","-") for cell in row[1:]]
                self.assertEqual(values,[f"{result.cagr:.1%}",f"{result.max_drawdown:.1%}",
                    "—" if pd.isna(result.sharpe) else f"{result.sharpe:.2f}",
                    f"{result.beta_spy:.2f}",f"{result.mean_gross:.2f}×"])
