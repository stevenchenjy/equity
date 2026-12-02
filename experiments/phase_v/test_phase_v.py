"""Cross-study checks for quoted results and user-visible deliverables."""

import csv
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from urllib.parse import unquote

HERE = Path(__file__).resolve().parent


def rows(relative):
    with (HERE / relative).open() as f:
        return list(csv.DictReader(f))


class FinalResearchTest(unittest.TestCase):
    def test_required_evidence_files_and_links(self):
        names = (
            "REPORT.md",
            "METHODOLOGY.md",
            "ARCHITECTURES.md",
            "READINESS.md",
            "OWNER_DECISIONS.md",
            "history/README.md",
            "hybrid/README.md",
            "construction/README.md",
            "instruments/README.md",
            "registry/README.md",
            "account/README.md",
            "README.md",
        )
        for name in names:
            doc = HERE / name
            self.assertTrue(doc.is_file(), name)
            for href in re.findall(r"\]\(([^)\s]+)\)", doc.read_text()):
                href = unquote(href.split("#")[0])
                if href and "://" not in href and not href.startswith("mailto:"):
                    self.assertTrue((doc.parent / href).exists(), (name, href))
        for r in rows("evidence/phase_v_registry.csv"):
            for k in ("protocol", "results"):
                self.assertTrue((HERE / r[k]).is_file(), (r["id"], k))
        self.assertGreaterEqual(len(rows("evidence/readiness.csv")), 12)

    def test_instrument_cash_and_conditional_expectation(self):
        data = rows("instruments/results/path_comparisons.csv")
        cash = rows("instruments/results/cash_hurdles.csv")
        self.assertEqual(len(data), 628)
        self.assertEqual(len(cash), 92)
        for r in data:
            self.assertAlmostEqual(
                float(r["terminal_return"]) - float(r["cash_return"]),
                float(r["excess_over_cash"]),
            )
            if r["method"] == "cash":
                self.assertEqual(float(r["excess_over_cash"]), 0)
        r = next(
            r
            for r in cash
            if (r["method"], r["basis"], r["capital"])
            == ("long_call", "delta", "25000")
        )
        self.assertAlmostEqual(float(r["expected_excess_p_up_50"]), 0.0829, places=4)
        u, d, p = map(float, (r["up_excess"], r["down_excess"], r["breakeven_p_up"]))
        self.assertAlmostEqual(u * p + d * (1 - p), 0)
        self.assertTrue(
            all(
                not r["expected_excess_p_up_50"]
                for r in cash
                if r["slope"] == "unpaired"
            )
        )
        with tempfile.TemporaryDirectory() as temp:
            subprocess.run(
                [sys.executable, str(HERE / "instruments/compare.py"), "--out", temp],
                check=True,
            )
            for f in (HERE / "instruments/results").glob("*.csv"):
                self.assertEqual(f.read_bytes(), (Path(temp) / f.name).read_bytes())

    def test_values_support_consolidated_findings(self):
        primary = rows("hybrid/results/primary.csv")
        self.assertEqual([int(r["n"]) for r in primary], [33, 263])
        self.assertEqual([float(r["holm_p"]) for r in primary], [1.0, 1.0])
        self.assertAlmostEqual(float(primary[0]["estimate"]), -0.0041684531)
        for fname in ("allocation_inference", "entry_inference"):
            tests = rows("construction/results/" + fname + ".csv")
            self.assertTrue(
                all(
                    float(r["holm_p"]) > 0.05
                    for r in tests
                    if r["period"] == "2024plus"
                )
            )
        hist = json.loads((HERE / "history/results/coverage.json").read_bytes())
        self.assertEqual(sum(hist["as_recorded_rows"].values()), hist["all_rows"])
        actual = json.loads((HERE / "account/coverage.json").read_bytes())
        self.assertEqual(actual["historical_confirmed_fills"], 43)
        self.assertEqual(actual["coverage"]["exact_twr_intervals"], 7)
        self.assertEqual(actual["coverage"]["combined_synchronized_valuations"], 0)

    def test_preserved_history_and_separate_prospective_receipts(self):
        expected = json.loads((HERE / "evidence/baseline.json").read_bytes())
        actual = json.loads(
            subprocess.check_output(
                [sys.executable, str(HERE / "evidence/baseline.py")]
            )
        )
        self.assertEqual(actual, expected)
        self.assertEqual(actual["total_files"], 672)
        nasdaq = json.loads((HERE / "evidence/nasdaq_status.json").read_bytes())
        self.assertTrue(
            nasdaq["mirror_identical"] and nasdaq["one_witness_entry_for_this_release"]
        )
        self.assertEqual(nasdaq["calendar"]["126"], "2027-06-03")
        reg = json.loads((HERE / "evidence/registry_status.json").read_bytes())
        self.assertEqual(reg["source_and_price_errors"], 0)
        self.assertEqual(reg["last_exit_code"], 0)
        self.assertTrue(reg["release_verified"] and reg["chain_verified"])
