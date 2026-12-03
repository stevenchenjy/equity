from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from experiments.phase_vi.shadow.common import next_session, stamp
from experiments.phase_vi_hardening.reporting import fixtures
from experiments.phase_vi_hardening.reporting.evidence import evidence
from experiments.phase_vi_hardening.reporting.lineage import resolve
from . import readiness as review


class StrategyQualification(unittest.TestCase):
    start = date(2026, 12, 2)
    identity = "vi-B-equity-control-1"

    def path(self):
        day = self.start
        values = []
        for i in range(21):
            values.append(
                dict(
                    day=str(day),
                    nav=100 + i / 5,
                    benchmark_nav=100 + i / 10,
                    timely=True,
                    risk_failure=False,
                )
            )
            day = next_session(day)
        return values

    def check(self, rows, completed=5, sid=None, book="B", controls=None):
        return review.row_result(
            book,
            sid or self.identity,
            rows,
            completed,
            {self.identity: dict.fromkeys(review.EXTERNAL_GATES, True)}
            if controls is None
            else controls,
            True,
            True,
            "matched_B",
            anchor=str(self.start),
        )

    def test_exact_thresholds_and_strategy_specific_attestation(self):
        rows = self.path()
        self.assertTrue(self.check(rows)["eligible"])
        self.assertFalse(self.check(rows, completed=4)["eligible"])
        self.assertFalse(
            self.check(rows, sid="vi-C-multihorizon-cash-1", book="C")["eligible"]
        )
        self.assertFalse(self.check(rows, book="D")["eligible"])
        self.assertFalse(
            self.check(
                rows, controls={self.identity: {"simulation_reconciled": "true"}}
            )["eligible"]
        )
        rows[12]["timely"] = False
        self.assertEqual(self.check(rows)["sessions"], 19)
        self.assertFalse(self.check(rows)["eligible"])

    def test_drawdown_exact_threshold_and_incomplete_paths(self):
        rows = self.path()
        rows[1]["nav"] = 90.0
        r = self.check(rows)
        self.assertEqual(r["max_drawdown"], 0.10)
        self.assertFalse(r["gates"]["drawdown_below_10pct"])
        rows[1]["nav"] = 90.01
        self.assertTrue(self.check(rows)["eligible"])
        rows[2]["benchmark_nav"] = None
        self.assertFalse(self.check(rows)["eligible"])
        rows = self.path()
        rows[-1]["benchmark_nav"] = rows[-1]["nav"]
        self.assertTrue(self.check(rows)["eligible"])
        rows[-1]["benchmark_nav"] += 0.01
        self.assertFalse(self.check(rows)["eligible"])
        self.assertFalse(self.check(rows[1:])["eligible"])
        self.assertFalse(self.check(rows[:4] + rows[5:])["eligible"])
        rows[-1]["nav"] = 100
        self.assertFalse(self.check(rows)["gates"]["positive_after_costs"])

    def test_partial_and_benchmark_fills_do_not_collect_credit(self):
        def fill(order, stat, book="B", **kwargs):
            return (
                dict(
                    order_id=order,
                    book=book,
                    resolved=True,
                    observed_late=False,
                    order_outcomes=[stat],
                )
                | kwargs
            )

        rows = [
            fill("one", "partially_filled"),
            fill("one", "filled"),
            fill("two", "partially_filled"),
            fill("three", "filled", "A"),
            fill("four", "filled", observed_late=True),
            fill("five", "filled", resolved=False),
            fill("@risk/6", "filled"),
        ]
        n, verified, own = review.book_trades("B", rows)
        self.assertEqual(n, 1)
        self.assertEqual(len(own), 6)
        self.assertFalse(verified)

    def test_real_simulator_fixture_has_own_joins_and_cannot_authorize(self):
        with TemporaryDirectory() as tmp:
            home = Path(tmp).resolve() / "fixture"
            fixtures.make(home, "normal", count=21)
            now = stamp("2027-01-15T20:00:00-05:00")
            ev = evidence(home, now, fixture=True)
            all_fills = resolve(ev["trail"], ev["trail"]["fill"])
            self.assertGreater(len(all_fills), 0)
            for b in "ABCDE":
                n, verified, own = review.book_trades(b, all_fills)
                self.assertTrue(verified)
                self.assertLessEqual(n, len(own))
                self.assertTrue(all(x["book"] == b for x in own))
            with self.assertRaisesRegex(ValueError, "prospective evidence"):
                review.evaluate(now, inputs=SimpleNamespace(now=now, shadow=ev))
