import json
import sqlite3
import tempfile
import unittest
from copy import deepcopy
from datetime import timedelta
from pathlib import Path

from experiments.phase_vi.shadow.common import ANCHOR, clock, close, stamp
from experiments.phase_vi.shadow.demo import make_packet

from .fixture import make_fixture
from .outputs import aggregate, deliver
from .source import common_opportunity, market_packet, read_prefix
from .study import (
    CAPITAL,
    TARGET,
    analyze,
    arm,
    attribute,
    pair_for,
    signal_date_coverage,
)


class MatchedControls(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.scratch = tempfile.TemporaryDirectory()
        home = Path(cls.scratch.name)
        cls.dates = make_fixture(home, count=11, late_index=8)
        cls.db = home / "ledger.sqlite3"
        cls.asof = clock(cls.dates[-1], 19)
        cls.reg, cls.prefix, cls.days = read_prefix(cls.db, cls.asof)
        cls.report = analyze(cls.db, cls.asof)

    @classmethod
    def tearDownClass(cls):
        cls.scratch.cleanup()

    def first(self):
        d = self.dates[0]
        p = self.days[d]
        _, op = common_opportunity(d, p, self.reg["registered_at"])
        return d, p, op

    def test_causal_eligibility_and_both_assessment_ids(self):
        d, p, op = self.first()
        self.assertEqual(
            common_opportunity(d, p, close(d).isoformat())[0], "outside_registration"
        )
        q = deepcopy(p)
        del q["assessments"]["D", op["version_id"]]
        self.assertEqual(
            common_opportunity(d, q, self.reg["registered_at"])[0],
            "no_common_assessment",
        )
        q = deepcopy(p)
        q["market"]["quotes"]["TQQQ"]["available_at"] = (
            stamp(p["wall"]) + timedelta(seconds=1)
        ).isoformat()
        self.assertEqual(
            common_opportunity(d, q, self.reg["registered_at"])[0],
            "signal_source_unavailable",
        )
        self.assertTrue(
            all(
                r["source_assessments"].keys() == {"C", "D"}
                for r in self.report["pairs"]
            )
        )

    def test_earlier_asof_keeps_immature_dates_and_hides_later_receipts(self):
        opened = analyze(self.db, clock(ANCHOR, 15))
        self.assertEqual(opened["source_prefix"]["rows"], 1)
        self.assertFalse(opened["pairs"])
        two = analyze(self.db, clock(self.dates[1], 19))
        self.assertTrue(two["pairs"])
        self.assertEqual({p["status"] for p in two["pairs"]}, {"pending"})
        self.assertTrue(all("pairs" not in p for p in two["pairs"]))

    def test_source_digest_and_future_price_guards(self):
        raw = make_packet(ANCHOR)
        raw["market"]["TQQQ"]["available_at"] = (
            stamp(raw["wall"]) + timedelta(seconds=1)
        ).isoformat()
        with self.assertRaisesRegex(ValueError, "time|receipt"):
            market_packet(raw, ANCHOR, stamp(raw["wall"]))
        with tempfile.TemporaryDirectory() as temp:
            target = Path(temp) / "copy.sqlite3"
            with (
                sqlite3.connect(self.db.as_uri() + "?mode=ro", uri=True) as source,
                sqlite3.connect(target) as copied,
            ):
                copied.execute("CREATE TABLE ledger(seq,kind,id,sealed,body,prev,hash)")
                copied.executemany(
                    "INSERT INTO ledger VALUES(?,?,?,?,?,?,?)",
                    source.execute(
                        "SELECT seq,kind,id,sealed,body,prev,hash FROM ledger"
                    ),
                )
                copied.execute("UPDATE ledger SET body='{}' WHERE seq=2")
            with self.assertRaisesRegex(ValueError, "chain"):
                read_prefix(target, self.asof)

    def test_signal_budget_and_fill_lineage(self):
        r = next(p for p in self.report["pairs"] if p["status"] == "observed")
        comp = r["pairs"]["fine_units"]
        for symbol in ("ordinary", "geared"):
            item = comp[symbol]
            mark = self.days[self.dates[0]]["market"]["quotes"][item["symbol"]]["mark"]
            multiple = 1 if symbol == "ordinary" else 3
            self.assertGreaterEqual(TARGET, item["signal_delta_usd"])
            self.assertLess(TARGET - item["signal_delta_usd"], 0.001 * mark * multiple)
            for action in ("entry", "exit"):
                request = item[action]
                for f in request["fills"]:
                    self.assertEqual(
                        (f["order_id"], f["decision_id"], f["opportunity_id"]),
                        (
                            request["order_id"],
                            request["decision_id"],
                            r["opportunity_id"],
                        ),
                    )
                    self.assertLess(stamp(request["created_at"]), stamp(f["at"]))
            self.assertEqual(item["residual_units"], 0)
            self.assertGreater(item["cost_usd"]["fees"], 0)
            self.assertAlmostEqual(
                item["net_return"], item["terminal_nav"] / CAPITAL - 1
            )

    def test_zero_fill_is_an_observed_counterfactual_and_gap_is_null(self):
        d, p, op = self.first()
        changed = deepcopy(self.days)
        changed[self.dates[1]]["market"]["quotes"]["TQQQ"]["depth"] = 0.0
        r = pair_for(d, p, changed, op, 1, self.asof)
        self.assertEqual(r["status"], "observed")
        inactive = r["pairs"]["whole_units"]["geared"]
        self.assertEqual(inactive["entry"]["filled_units"], 0.0)
        self.assertEqual(inactive["exit"]["status"], "no_held_units")
        self.assertAlmostEqual(
            inactive["terminal_nav"], CAPITAL + inactive["cost_usd"]["cash_interest"]
        )
        changed[self.dates[1]]["market"] = None
        r = pair_for(d, p, changed, op, 1, self.asof)
        self.assertEqual(r["status"], "coverage_gap")
        self.assertNotIn("pairs", r)

    def test_split_on_exit_preserves_economic_value_and_cash_entitlement(self):
        d, p, op = self.first()
        src = [(day, deepcopy(self.days[day])) for day in self.dates[:3]]
        # QQQ splits 2:1 before a previously sealed whole-share exit.
        before = arm(src, op, "whole_units", "QQQ", 1)
        last = src[-1][1]["market"]
        last["actions"] = [
            dict(
                id="test_split",
                symbol="QQQ",
                effective_date=str(src[-1][0]),
                known_at=close(src[-1][0]).isoformat(),
                kind="split",
                ratio=2.0,
            )
        ]
        for k in ("mark", "bid", "ask", "spot"):
            last["quotes"]["QQQ"][k] /= 2.0
        last["quotes"]["TQQQ"]["spot"] /= 2.0
        last["quotes"]["TQQQ"]["delta"] *= 2.0
        split = arm(src, op, "whole_units", "QQQ", 1)
        self.assertAlmostEqual(split["terminal_nav"], before["terminal_nav"], places=7)
        self.assertEqual(
            split["exit"]["filled_units"], 2 * before["exit"]["filled_units"]
        )
        # A cash distribution paid on the exit day goes only to beginning holders.
        last["actions"].append(
            dict(
                id="test_distribution",
                symbol="QQQ",
                kind="dividend",
                share_basis="post_split",
                effective_date=str(src[-1][0]),
                pay_date=str(src[-1][0]),
                known_at=close(src[-1][0]).isoformat(),
                amount=1.0,
            )
        )
        with_cash = arm(src, op, "whole_units", "QQQ", 1)
        self.assertAlmostEqual(
            with_cash["terminal_nav"] - split["terminal_nav"],
            -split["exit"]["filled_units"],
            places=7,
        )

    def test_funded_difference_is_additive_through_unequal_wealth(self):
        a = attribute(self.days)
        for r in a["daily"]:
            self.assertAlmostEqual(
                sum(r["component_return_differences"].values()),
                r["daily_net_difference"],
            )
        self.assertAlmostEqual(
            sum(sum(x["component_dollar_differences"].values()) for x in a["daily"])
            / CAPITAL,
            a["cumulative"]["net_difference"],
        )
        self.assertGreater(abs(a["cumulative"]["components"]["A"]), 0)
        self.assertEqual(len(a["daily"]), len(self.dates) - 1)

    def test_registered_period_and_missing_parent_risk_do_not_change_horizons(self):
        d, p, op = self.first()
        limit = deepcopy(p)
        limit["valuation"]["session_number"] = 755
        self.assertEqual(
            pair_for(d, limit, self.days, op, 1, self.asof)["status"],
            "outside_parent_window",
        )
        early = pair_for(d, p, self.days, op, 20, self.asof)
        self.assertEqual(
            early["status"], "coverage_gap"
        )  # Day 8 was captured late even before day 20 matures.
        self.assertFalse("pairs" in early)

    def test_unrecorded_due_close_stays_an_explicit_date_gap(self):
        altered = dict(self.days)
        del altered[self.dates[3]]
        coverage = signal_date_coverage(self.asof, altered, self.reg["registered_at"])
        self.assertEqual(coverage["missing_due_source_closes"], [str(self.dates[3])])
        self.assertEqual(coverage["expected_due_source_closes"], len(self.dates))
        self.assertEqual(coverage["status"], "missing_due_source_closes")

    def test_prospective_stdout_and_portable_export_contain_only_approved_fields(self):
        from contextlib import redirect_stdout
        from io import StringIO

        real = {**self.report, "source_mode": "prospective"}
        ready = aggregate(real)
        self.assertGreater(ready["eligible_signals"], 0)
        self.assertEqual(
            set(ready),
            {
                "version",
                "registration_sha256",
                "source_mode",
                "cutoff",
                "source_events",
                "due_closes",
                "missing_due_close_count",
                "assessed_closes",
                "eligible_signals",
                "completed_portfolio_intervals",
                "horizons",
            },
        )
        self.assertTrue(all(set(h) == {"horizon", "counts"} for h in ready["horizons"]))
        with redirect_stdout(StringIO()) as console:
            deliver(real, self.db)
        self.assertEqual(json.loads(console.getvalue()), ready)
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "portable"
            deliver(real, self.db, folder, True)
            self.assertEqual(
                json.loads((folder / "controls-summary.json").read_text()), ready
            )
            self.assertFalse((folder / "controls.json").exists())

    def test_detailed_prospective_private_boundary_and_idempotence(self):
        import os
        from unittest.mock import patch

        real = {**self.report, "source_mode": "prospective"}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            base = root / "owner-only"
            with patch(
                "experiments.phase_vi_hardening.controls.outputs.PRIVATE_ROOT", base
            ):
                with self.assertRaisesRegex(ValueError, "private"):
                    deliver(real, self.db, root / "public" / "out")
                self.assertFalse((root / "public").exists())
                dest = base / "controls-2026"
                deliver(real, self.db, dest)
                p = dest / "controls.json"
                original = p.read_bytes()
                self.assertEqual(json.loads(original), real)
                self.assertEqual(p.stat().st_mode & 0o077, 0)
                deliver(real, self.db, dest)
                with self.assertRaisesRegex(ValueError, "Conflicting"):
                    deliver({**real, "cutoff": "different-cutoff"}, self.db, dest)
                self.assertEqual(p.read_bytes(), original)
                outside = root / "public"
                outside.mkdir()
                bridge = base / "external"
                bridge.symlink_to(outside, target_is_directory=True)
                with self.assertRaisesRegex(ValueError, "private"):
                    deliver(real, self.db, bridge / "out")
                self.assertFalse((outside / "out").exists())
                os.chmod(base, 0o755)
                with self.assertRaisesRegex(ValueError, "owner-only"):
                    deliver(real, self.db, base / "unsafe")

    def test_export_boundaries_and_no_overwrite_apply_to_portable_and_fixture_results(
        self,
    ):
        pair = self.report
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            deliver(pair, self.db, folder)
            self.assertEqual(json.loads((folder / "controls.json").read_bytes()), pair)
            deliver(pair, self.db, folder, True)
            saved = (folder / "controls-summary.json").read_bytes()
            with self.assertRaisesRegex(ValueError, "Conflicting"):
                deliver({**pair, "cutoff": "change"}, self.db, folder, True)
            self.assertEqual((folder / "controls-summary.json").read_bytes(), saved)
            with self.assertRaisesRegex(ValueError, "outside the source"):
                deliver(pair, self.db, self.db.parent / "reports", True)
            linked = folder / "aliased"
            linked.mkdir()
            (linked / "controls.json").symlink_to(folder / "controls.json")
            with self.assertRaisesRegex(ValueError, "Unsafe"):
                deliver(pair, self.db, linked)

    def test_five_books_share_close_clock_and_daily_nav_definition(self):
        with sqlite3.connect(self.db.as_uri() + "?mode=ro", uri=True) as conn:
            positions = [
                json.loads(x[0])
                for x in conn.execute("SELECT body FROM ledger WHERE kind='position'")
            ]
        prev = dict.fromkeys("ABCDE", float(CAPITAL))
        for day in self.dates:
            v = self.days[day]["valuation"]
            present = [x for x in positions if x["session"] == str(day)]
            self.assertEqual({x["book"] for x in present}, set(prev))
            self.assertTrue(all(stamp(x["asof"]) == close(day) for x in present))
            for b in prev:
                nav = v["performance"][b]["nav"]
                self.assertAlmostEqual(v["performance"][b]["daily"], nav / prev[b] - 1)
                if v["anchor"]:
                    self.assertEqual(nav, CAPITAL)
                prev[b] = nav
