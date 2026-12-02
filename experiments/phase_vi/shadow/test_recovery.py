"""Research ledger recovery, causal connectivity and market-source boundary tests."""

import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest

from . import journal
from .attribution import checkpoint
from .collector import run, source
from .common import (
    ANCHOR,
    BOOKS,
    ROOT,
    clock,
    next_session,
    previous_session,
    close,
    encode,
)
from .demo import history, make_packet, native
from .market import facts, quote_map


class JournalOperations(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        self.anchor = clock(ANCHOR, 12).isoformat()

    def test_process_death_rolls_back_entire_packet_then_recovers_once(self):
        code = """from experiments.phase_vi.shadow import journal,demo
from experiments.phase_vi.shadow.common import ANCHOR,clock
from pathlib import Path
import sys,os
db,_=journal.start(Path(sys.argv[1]),clock(ANCHOR,12).isoformat(),"synthetic","fixture")
journal.take(db,"anchor",demo.make_packet(ANCHOR),crash=lambda:os._exit(73))"""
        cp = subprocess.run(
            [sys.executable, "-c", code, str(self.home)], cwd=ROOT.parents[1]
        )
        self.assertEqual(cp.returncode, 73)
        db, _ = journal.start(self.home, self.anchor, "synthetic", "fixture")
        self.addCleanup(db.close)
        self.assertEqual(journal.status(db)["counts"], {"registration": 1})
        self.assertEqual(db.execute("select count(*) from marks").fetchone()[0], 0)
        packet = make_packet(ANCHOR)
        self.assertTrue(journal.take(db, "anchor", packet))
        self.assertFalse(journal.take(db, "anchor", packet))
        self.assertEqual(journal.audit_replay(db)["replayed_packets"], 1)

    def test_missing_marks_retry_and_late_capture_are_visible(self):
        missing_source = self.home / "absent"

        def feed(_home, syms, day):
            return {k: v for k, v in history(day).items() if k in syms}, {}

        times = [clock(ANCHOR, 12)]

        def cycle(fetch):
            return run(self.home, missing_source, fetch=fetch, wall_fn=lambda: times[0])

        self.assertEqual(cycle(feed)["sessions"], 0)
        times[0] = clock(ANCHOR, 18, 10)

        def fail(*args):
            bars, _ = feed(*args)
            del bars["SPY"]
            return bars, {"SPY": "injected"}

        with self.assertRaisesRegex(ValueError, "SPY"):
            cycle(fail)
        self.assertEqual(
            json.loads((self.home / "last_attempt.json").read_text())["status"],
            "failed",
        )
        regular = next_session(ANCHOR)
        times[0] = clock(regular, 10)
        self.assertEqual(cycle(feed)["completed_this_run"], 1)
        self.assertEqual(cycle(feed)["completed_this_run"], 0)
        times[0] = clock(regular, 18, 10)
        done = cycle(feed)
        self.assertEqual(done["sessions"], 1)
        self.assertEqual(done["simulated_fills"], 0)
        db = sqlite3.connect(self.home / "ledger.sqlite3")
        self.addCleanup(db.close)
        self.assertFalse(journal.row(db, "input", "close/" + str(ANCHOR))["timely"])
        self.assertEqual(
            journal.latest(db, "input")["registry"]["status"], "unavailable"
        )
        self.assertTrue((self.home / "head.json").exists())

    def test_registration_and_exchange_time_boundaries(self):
        with self.assertRaisesRegex(ValueError, "registration window"):
            journal.start(
                self.home, close(ANCHOR).isoformat(), "prospective", "fixture"
            )
        db, _ = journal.start(self.home, self.anchor, "synthetic", "fixture")
        self.addCleanup(db.close)
        for change in [
            dict(phase="intraday"),
            dict(wall=clock(ANCHOR, 15).isoformat()),
            dict(day=str(next_session(ANCHOR))),
            dict(timely=False),
            dict(mode="prospective"),
        ]:
            with self.assertRaises(ValueError):
                journal.take(db, "bad", {**make_packet(ANCHOR), **change})
        self.assertEqual(journal.status(db)["counts"], {"registration": 1})

    def test_fill_orders_position_and_contribution_reconcile(self):
        db, _ = journal.start(self.home, self.anchor, "synthetic", "fixture")
        self.addCleanup(db.close)
        day = next_session(ANCHOR)
        for key, packet in [
            ("a", make_packet(ANCHOR)),
            ("b", make_packet(day, native(day), "intraday")),
            ("c", make_packet(day, native(day))),
        ]:
            journal.take(db, key, packet)
        rows = lambda kind: [
            json.loads(x[0])
            for x in db.execute("select body from ledger where kind=?", (kind,))
        ]
        decisions = {r["decision_id"] for r in rows("assessment")}
        orders = {(r["book"], r["request"]["id"]): r["request"] for r in rows("order")}
        units = {(r["book"], f) for r in rows("position") for f in r["simulated_fills"]}
        self.assertGreaterEqual(len(rows("fill")), 3)
        for f in rows("fill"):
            self.assertIn(f["decision_id"], decisions)
            self.assertEqual(
                orders[f["book"], f["order_id"]]["decision_id"], f["decision_id"]
            )
            self.assertIn((f["book"], f["id"]), units)
        for v in rows("valuation"):
            for b in BOOKS:
                self.assertAlmostEqual(
                    v["attribution"][b]["identity_error"], 0, places=8
                )
                self.assertAlmostEqual(
                    sum(v["sleeve_dollars"][b].values()),
                    v["attribution"][b]["net_change"],
                    places=8,
                )
        self.assertEqual(journal.audit_replay(db)["replayed_packets"], 3)

    def test_verified_source_cursor_survives_failure(self):
        fn = self.home / "broken"
        fn.write_bytes(b"not sqlite")
        x = source(fn, self.anchor, self.anchor, "2026-12-01T20:00:00Z")
        self.assertEqual(x["status"], "unavailable")
        self.assertEqual(x["verified_through"], "2026-12-01T20:00:00Z")

    def test_complete_primary_and_late_guard(self):
        rows = [
            dict(
                timely=True,
                performance={
                    b: dict(daily=0.0001 * (ord(b) - 65) + 0.002 * ((i % 7) - 3))
                    for b in BOOKS
                },
                benchmarks={"QQQ": {"daily": 0.001}},
            )
            for i in range(756)
        ]
        res = checkpoint(rows)["comparisons"]
        self.assertTrue(
            all(0 < r["p"] <= r["holm_p"] <= 1 and len(r["interval"]) == 2 for r in res)
        )
        rows[-1]["timely"] = False
        self.assertTrue(
            all(r["holm_p"] is None for r in checkpoint(rows)["comparisons"])
        )

    def test_split_reconstruction_and_dual_receipt_clock(self):
        future = next_session(ANCHOR)
        ds = [previous_session(ANCHOR), ANCHOR, future]
        raw = {
            "meta": {
                "symbol": "SPY",
                "currency": "USD",
                "instrumentType": "ETF",
                "exchangeTimezoneName": "America/New_York",
                "dataGranularity": "1d",
            },
            "timestamp": [int(close(d).timestamp()) for d in ds],
            "indicators": {
                "adjclose": [{"adjclose": [49, 50, 51]}],
                "quote": [{"close": [49, 50, 51], "volume": [2000000] * 3}],
            },
            "events": {
                "splits": {
                    "1": {
                        "date": int(close(future).timestamp()),
                        "numerator": 2,
                        "denominator": 1,
                    }
                }
            },
        }
        r = facts(
            encode({"chart": {"result": [raw]}}), "SPY", ANCHOR, clock(future, 18)
        )
        self.assertEqual(r["mark"], 100)
        self.assertEqual(r["volume"], 1000000)
        self.assertEqual(quote_map({"SPY": r})["SPY"]["depth"], 0)
        m = history(ANCHOR)
        m["QQQ"]["available_at"] = clock(ANCHOR, 18, 12).isoformat()
        q = quote_map(m)["TQQQ"]
        self.assertEqual(q["available_at"], m["QQQ"]["available_at"])
        self.assertEqual(
            q["source_receipts"], {k: m[k]["sha256"] for k in ("TQQQ", "QQQ")}
        )
