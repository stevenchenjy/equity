"""Checks across the delivered report, previous evidence, research ledgers and registries."""

import hashlib
import json
from pathlib import Path
import re
import unittest
from urllib.parse import unquote, urlsplit

import pandas as pd

HERE = Path(__file__).resolve().parent


class PhaseIVTests(unittest.TestCase):
    def test_decisions_and_effect_sizes_match_tabulated_results(self):
        report = (HERE / "REPORT.md").read_text()
        test = pd.read_csv(HERE / "yield_study/results/primary_tests.csv").set_index(
            "hypothesis"
        )
        for row in test.itertuples():
            self.assertIn(f"{row.annual_mean*100:+.2f} points", report)
            self.assertIn(f"{row.holm_three:.4f}", report)
        table = (
            pd.read_csv(HERE / "rotation/results/controls.csv")
            .query("period=='recent'")
            .set_index("portfolio")
        )
        for name in ["risk_qqq", "frozen"]:
            self.assertIn(f'{table.loc[name,"total_return"]:.2%}', report)
        self.assertTrue(
            (pd.read_csv(HERE / "rotation/results/forecast.csv").holm_p > 0.05).all()
        )
        events = json.loads(
            (HERE / "yield_study/results/dow_declarations.json").read_text()
        )
        self.assertIn(
            f"{events['matched_declaration_dates']} of {events['unique_selected_cash_events']}",
            report,
        )
        traits = pd.read_csv(
            HERE / "yield_study/results/dow_mean_characteristics.csv"
        ).set_index("characteristic")
        decline = traits.loc["price_declined"]
        self.assertIn(f"{decline.selected:.2%} versus {decline.universe:.2%}", report)

    def test_candidate_registry_and_lineage(self):
        historical = pd.read_csv(HERE / "evidence/historical_registry.csv")
        inventory = pd.read_csv(HERE / "evidence/previous_evidence.csv")
        self.assertEqual(
            historical.groupby("origin").size().sort_values().tolist(), [27, 40, 41, 43]
        )
        self.assertFalse(historical.duplicated(["origin", "identifier"]).any())
        self.assertEqual(len(inventory), 568)
        for p in set(historical.source_path):
            self.assertTrue((HERE.parent / p).is_file(), p)
        for row in inventory.itertuples():
            self.assertEqual(
                hashlib.sha256(
                    (HERE.parents[1] / row.parent_path).read_bytes()
                ).hexdigest(),
                row.sha256,
                row.parent_path,
            )

    def test_local_reader_links_exist(self):
        for doc in HERE.rglob("*.md"):
            for url in re.findall(r"\]\(([^)]+)\)", doc.read_text()):
                link = urlsplit(url.strip("<>"))
                if (
                    not link.scheme
                    and link.path
                    and not link.path.startswith(("~", "/"))
                ):
                    self.assertTrue(
                        (doc.parent / unquote(link.path)).exists(),
                        f"{doc.name} -> {link.path}",
                    )

    def test_execution_family_and_private_coverage(self):
        ex = HERE / "execution"
        self.assertEqual(len(pd.read_csv(ex / "results/scenarios.csv")), 468)
        self.assertEqual(len(pd.read_csv(ex / "results/loss_matched.csv")), 160)
        self.assertEqual(len(pd.read_csv(ex / "moomoo_matrix.csv")), 17)
        c = json.loads((HERE / "account/coverage.json").read_text())
        self.assertEqual(
            c["unique_broker_observations"],
            c["phase_iii_broker_observations_preserved"]
            + c["additional_broker_observations"],
        )
        self.assertEqual(c["combined_account_measured_intervals"], 0)
        self.assertEqual(c["phase_iii_daily_marks_preserved"], 42)
        for p in (HERE / "account").rglob("*"):
            self.assertFalse(
                p.suffix in {".sqlite", ".sqlite3", ".xlsx", ".pdf", ".jsonl"}, p.name
            )

    def test_prospective_receipt_has_no_manufactured_market_history(self):
        ref = json.loads((HERE / "forward/operational_receipt.json").read_text())
        inception = json.loads(
            (
                HERE.parent
                / "phase_iii/forward/receipts/initial/ledger/2026-12-01.json"
            ).read_text()
        )
        self.assertEqual(ref["anchor_envelope_sha256"], inception["sha256"])
        self.assertEqual(ref["primary_ledger"]["sessions_after_anchor"], 0)
        self.assertEqual(ref["primary_ledger"]["fills"]["nasdaq_126"], 0)
        self.assertEqual(ref["calendar"]["126"], "2027-06-03")
        self.assertEqual(ref["cron_domain"], "system")
        self.assertTrue(ref["mirror_identical"])
        self.assertTrue(ref["current_witness_version_seen_in_scheduled_run"])
