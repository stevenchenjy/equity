import json
import subprocess
import sys
from collections import defaultdict
from copy import deepcopy
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from experiments.phase_vi.execution.fixtures import D0, D1, D2, D3, tick, order
from experiments.phase_vi.execution.simulator import initial_state, submit
from experiments.phase_vi.shadow.common import ANCHOR, clock, stamp
from . import fixtures
from .evidence import evidence
from .lineage import resolve
from .measures import control, recommendation_events
from .render import aggregate, markdown
from .report import build, serialize


class Reporting(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = TemporaryDirectory()
        cls.root = Path(cls.temp.name)
        cls.home = cls.root / "normal"
        fixtures.make(cls.home, "normal")
        cls.empty = cls.root / "empty"
        fixtures.make(cls.empty, "empty")
        cls.as_of = stamp("2026-12-04T20:00:00-05:00")

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def report(self, kind="weekly", at=None, **kwargs):
        return build(self.home, kind, at or self.as_of, fixture=True, **kwargs)[0]

    def test_replay_files_identically_and_retain_both_sides_of_turnover(self):
        first = self.report("monthly", at=stamp("2026-12-18T20:00:00-05:00"))
        again = self.report("monthly", at=stamp("2026-12-18T20:00:00-05:00"))
        self.assertEqual(serialize(first), serialize(again))
        self.assertEqual(markdown(first), markdown(again))
        self.assertEqual(first["unresolved_fills"], 0)
        sells = 0
        for b, x in first["books"].items():
            fills = [f for f in first["simulated_fills"] if f["book"] == b]
            signed = sum(f["signed_notional"] for f in fills)
            gross = sum(abs(f["signed_notional"]) for f in fills)
            self.assertAlmostEqual(signed, x["turnover"]["signed_net_notional"])
            self.assertAlmostEqual(gross, x["turnover"]["gross_notional"])
            self.assertAlmostEqual(
                sum(f["fee"] + f["spread"] + f["slippage"] for f in fills),
                x["costs_usd"]["execution_total"],
            )
            self.assertAlmostEqual(
                x["ending_nav"] - x["period_open_nav"],
                sum(x["engine_and_cash_pnl_usd"].values()),
            )
            self.assertAlmostEqual(x["pnl_reconciliation_error"], 0)
            sells += x["turnover"]["sell_notional"]
        self.assertGreater(sells, 0)
        self.assertTrue(first["coverage"]["missing_quotes"])
        text = markdown(first)
        for label in (
            "Daily net returns",
            "Financing",
            "Attribution",
            "Coverage",
            "Signed net",
            "Closing units",
            "Engine",
            "Risk",
        ):
            self.assertIn(label.lower(), text.lower())

    def test_pre_inception_empty_and_pending_checkpoint_are_unscored(self):
        r, _ = build(
            self.empty, "weekly", stamp("2026-12-02T15:00:00-05:00"), fixture=True
        )
        for b in r["books"].values():
            self.assertIsNone(b["cumulative_return"])
            self.assertIsNone(b["period_return"])
            self.assertIsNone(b["positions"])
            self.assertIsNone(b["period_max_drawdown"])
        self.assertEqual(r["sample"]["return_intervals"], 0)
        self.assertEqual(r["collector_health"]["status"], "unavailable_as_of")
        before = self.report(at=stamp("2026-12-02T11:00:00-05:00"))
        self.assertIsNone(before["registered_at"])
        self.assertIsNone(before["sealed_prefix"]["head"])
        ck = self.report("checkpoint", session_number=20)
        self.assertEqual(ck["checkpoint_status"], "pending")
        self.assertIsNone(ck["sealed_checkpoint"])

    def test_period_and_seal_cutoffs_exclude_later_observations(self):
        r = self.report(
            "weekly", at=stamp("2027-01-05T20:00:00-05:00"), period="2026-W49"
        )
        direct = self.report("weekly", at=stamp("2026-12-06T23:59:59.999999-05:00"))
        for key in ("sealed_prefix", "books", "collector_health", "simulated_fills"):
            self.assertEqual(r[key], direct[key])
        before = self.report(at=stamp("2026-12-04T18:04:00-05:00"))
        self.assertEqual(before["sample"]["return_intervals"], 1)
        self.assertEqual(before["coverage"]["pending_closes"], ["2026-12-04"])
        after = self.report()
        self.assertEqual(after["sample"]["return_intervals"], 2)
        ck = self.report(
            "checkpoint", at=stamp("2027-01-08T20:00:00-05:00"), session_number=20
        )
        self.assertEqual(ck["checkpoint_status"], "sealed")
        self.assertEqual(ck["effective_cutoff"], ck["sealed_checkpoint"]["sealed_at"])
        self.assertEqual(ck["sample"]["return_intervals"], 20)
        self.assertEqual(ck["sealed_checkpoint"]["payload"]["sessions"], 20)
        self.assertTrue(
            all(
                c["p"] is None
                for c in ck["sealed_checkpoint"]["payload"]["comparisons"]
            )
        )
        month = self.report(
            "monthly", at=stamp("2027-01-08T20:00:00-05:00"), period="2026-12"
        )
        self.assertTrue(
            all(d["day"].startswith("2026-12") for d in month["books"]["A"]["daily"])
        )

    def test_day_limit_rejection_and_source_tamper_have_visible_reasons(self):
        st = tick(initial_state(10000), D0, 100)
        request = order("limit-miss", [("EQ", 8)])
        request["type"] = "limit"
        request["legs"][0]["limit"] = 101
        st = tick(submit(st, request), D1, 105)
        terminal = st["orders"]["limit-miss"]
        self.assertEqual(terminal["status"], "unfilled")
        scope = defaultdict(list)
        scope["order_outcome"] = [dict(day=D1[:10], body=dict(book="B", **terminal))]
        result = recommendation_events(scope, scope)
        self.assertEqual(result["reasons"][0]["status"], "unfilled")
        self.assertEqual(result["reasons"][0]["reason"], terminal["reason"])
        ev = evidence(self.home, self.as_of, fixture=True)
        trail = ev["trail"]
        fill = trail["fill"][0]
        order_record = next(
            r["body"]["request"]
            for r in trail["order"]
            if r["body"]["book"] == fill["body"]["book"]
            and r["body"]["request"]["id"] == fill["body"]["order_id"]
        )
        op = next(
            r["body"]
            for r in trail["opportunity"]
            if r["body"]["version_id"] == order_record["version_id"]
        )
        op["sources"][0]["sha256"] = "0" * 64
        self.assertIn(
            "decision_sources_missing_or_mismatch", resolve(trail, [fill])[0]["issues"]
        )

    def test_same_date_benchmark_coverage_and_missing_link(self):
        vals = [
            {"performance": {"A": {"daily": a}}, "benchmarks": {"S": {"daily": b}}}
            for a, b in [(0.2, 0.1), (0.8, None)]
        ]
        cmp = control(vals, "A", "S")
        self.assertFalse(cmp["complete"])
        self.assertIsNone(cmp["period_control_return"])
        self.assertAlmostEqual(cmp["paired_difference_pp"], 10)
        ev = evidence(self.home, self.as_of, fixture=True)
        trail = deepcopy(ev["trail"])
        f = trail["fill"][0]
        trail["assessment"] = [
            r
            for r in trail["assessment"]
            if r["body"]["decision_id"] != f["body"]["decision_id"]
        ]
        line = resolve(trail, [f])[0]
        self.assertFalse(line["resolved"])
        self.assertIn("assessment_missing_or_mismatch", line["issues"])

    def test_forced_fill_resolves_to_actual_prior_risk_decision_and_own_book(self):
        st = tick(initial_state(25000, margin=True, max_leverage=2), D0, 100)
        st = tick(submit(st, order("lever", [("EQ", 450)])), D1, 100)
        st = tick(
            st,
            D2,
            100,
            actions=[
                dict(
                    id="raised",
                    kind="margin_terms",
                    symbol="EQ",
                    effective_date="2026-12-03",
                    known_at=D1,
                    initial=0.8,
                    maintenance=0.7,
                )
            ],
        )
        risk = next(e for e in st["events"] if e["kind"] == "reduction_due")
        st = tick(st, D3, 20)
        f = next(f for f in st["fills"] if f["order_id"].startswith("@risk/"))
        req = st["orders"][f["order_id"]]["request"]
        trail = defaultdict(list)

        def event(kind, key, at, body):
            row = dict(
                day=at[:10],
                key=key,
                sealed_at=(stamp(at) + timedelta(hours=3)).isoformat(),
                body=dict(book="D", **body),
            )
            trail[kind].append(row)
            return row

        event("risk_decision", "risk-receipt", D2, risk)
        event("order", "order-receipt", D3, dict(request=req))
        fill = event("fill", "fill-receipt", D3, dict(late_source=False, **f))
        event(
            "input",
            "closing-packet",
            D3,
            dict(
                phase="close",
                market={
                    "EQ": dict(
                        sha256=f["source"],
                        mark=f["mark"],
                        mark_asof=f["quote_asof"],
                        available_at=f["quote_asof"],
                    )
                },
            ),
        )
        event(
            "position",
            "position-receipt",
            D3,
            dict(session=D3[:10], simulated_fills=[f["id"]]),
        )
        line = resolve(trail, [fill])[0]
        self.assertTrue(line["resolved"], line["issues"])
        self.assertEqual(line["engine"], "system_risk")
        self.assertEqual(line["decision_event"], "risk-receipt")
        trail["risk_decision"][0]["body"]["book"] = "A"
        self.assertFalse(resolve(trail, [fill])[0]["resolved"])

    def test_health_as_of_and_integrity_witness(self):
        with TemporaryDirectory() as tmp:
            home = Path(tmp)
            fixtures.make(home, "empty")
            report, _ = build(home, "weekly", self.as_of, fixture=True)
            reg = report["registered_at"]
            prefix = report["sealed_prefix"]
            early = dict(
                status="ok",
                registered_at=reg,
                head=prefix["head"],
                verified_events=1,
                checked_at=reg,
                issues=[],
            )
            later = dict(early, checked_at="2026-12-06T22:00:00+00:00")
            (home / "health.log").write_text(json.dumps(early, indent=2) + "\n")
            (home / "health.json").write_text(json.dumps(later))
            checked, _ = build(home, "weekly", self.as_of, fixture=True)
            self.assertEqual(
                stamp(checked["collector_health"]["checked_at"]), stamp(reg)
            )
            self.assertTrue(checked["collector_health"]["stale_as_of"])
            self.assertEqual(checked["sealed_prefix"], prefix)
            archive = home / "diagnostic-archives"
            archive.mkdir()
            (home / "health.log").rename(
                archive / ("health.log.20261202T180000Z." + "a" * 32)
            )
            rerun, _ = build(home, "weekly", self.as_of, fixture=True)
            self.assertEqual(serialize(checked), serialize(rerun))
            (home / "health.json").write_text(
                json.dumps(dict(early, checked_at=self.as_of.isoformat(), head="wrong"))
            )
            with self.assertRaisesRegex(ValueError, "not bound"):
                build(home, "weekly", self.as_of, fixture=True)
            (home / "head.json").write_text("{}")
            with self.assertRaisesRegex(ValueError, "head witness"):
                build(home, "weekly", self.as_of, fixture=True)

    def test_original_24_session_demo_matches_published_head_and_all_fills(self):
        from .verify_demo import verify_demo

        r = verify_demo()
        self.assertEqual(
            (r["full_sessions"], r["fills"], r["fully_resolved"]), (24, 16, 16)
        )
        self.assertEqual(set(r["by_book"]), set("ABCDE"))

    def test_cutoff_stable_after_append_with_open_wal(self):
        from experiments.phase_vi.shadow import demo, journal
        from experiments.phase_vi.shadow.common import next_session

        with TemporaryDirectory() as tmp:
            home = Path(tmp)
            fixtures.make(home, "normal", count=2)
            asof = stamp("2026-12-03T23:00:00-05:00")
            old, _ = build(home, "weekly", asof, fixture=True)
            d = next_session(next_session(ANCHOR))
            db, _ = journal.start(
                home, clock(ANCHOR, 12).isoformat(), "synthetic", "reporting-fixture"
            )
            try:
                journal.take(db, "close/" + str(d), demo.make_packet(d))
                journal.head(db, home)
                self.assertTrue((home / "ledger.sqlite3-wal").is_file())
                new, _ = build(home, "weekly", asof, fixture=True)
                self.assertEqual(serialize(new), serialize(old))
                self.assertEqual(markdown(new), markdown(old))
            finally:
                db.close()

    def test_public_cli_reached_checkpoint_and_past_month(self):
        asof = "2027-01-08T20:00:00-05:00"
        with TemporaryDirectory() as tmp:
            for kind, ext in [
                ("checkpoint", ["--session", "20"]),
                ("monthly", ["--period", "2026-12"]),
            ]:
                out = Path(tmp) / kind
                subprocess.run(
                    [
                        sys.executable,
                        "-m",
                        "experiments.phase_vi_hardening.reporting.report",
                        kind,
                        "--fixture",
                        "original",
                        "--as-of",
                        asof,
                        "--out",
                        str(out),
                        *ext,
                    ],
                    check=True,
                    capture_output=True,
                )
                r = json.loads((out / "report.json").read_bytes())
                self.assertEqual(r["unresolved_fills"], 0)
                self.assertGreaterEqual(r["sample"]["return_intervals"], 20)
                if kind == "checkpoint":
                    self.assertEqual(r["checkpoint_status"], "sealed")
                    self.assertEqual(r["sample"]["return_intervals"], 20)
                    self.assertEqual(
                        r["effective_cutoff"], r["sealed_checkpoint"]["sealed_at"]
                    )
                else:
                    self.assertEqual(r["period_status"], "closed")
                    self.assertEqual(r["end"], "2026-12-31")
                    self.assertTrue(
                        all(v["day"] < "2027" for v in r["books"]["A"]["daily"])
                    )

    def test_aggregate_omits_private_identifiers_and_positions(self):
        r = self.report()
        data = aggregate(r)
        raw = serialize(data).decode()
        self.assertEqual(data["simulated_fills"], len(r["simulated_fills"]))
        for needle in (
            r["simulated_fills"][0]["fill_id"],
            "positions",
            "notional",
            "version_id",
            "head",
            "source_link",
        ):
            self.assertNotIn(needle, raw)


if __name__ == "__main__":
    unittest.main()
