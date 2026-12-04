from datetime import datetime
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from experiments.earnings_alpha import forward
from experiments.phase_vi.execution.calendar_clock import NY


def at(d, t):
    return datetime.fromisoformat(d + "T" + t).replace(tzinfo=NY)


class ForwardTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.event = {
            "slot": "2026-12-03/close",
            "broad_slot": "2026-12-03/close",
            "events": {
                "X": {
                    "category": "guidance_revision",
                    "confirmed": [
                        {
                            "kind": "earnings_release",
                            "source": "https://issuer.example/1",
                            "accepted": "2026-12-02T21:01:00Z",
                        }
                    ],
                }
            },
        }
        self.broad = {
            "slot": self.event["slot"],
            "shortlist": [dict(symbol="X", move=0.05, rvol=3)],
        }

    def seal(self):
        return forward.observe(
            self.home, lambda: at("2026-12-03", "19:00"), self.event, self.broad
        )

    def tick(self, d, t, ask, stale=False, fail=False):
        now = at(d, t)

        def quotes(names, c, b):
            if fail:
                raise ConnectionError()
            received = now.isoformat()
            asof = at(d, "09:00").isoformat() if stale else received
            return (
                {
                    s: dict(
                        symbol=s,
                        asof=asof,
                        received_at=received,
                        venue="US",
                        bid=(ask if s == "X" else 600) - 0.01,
                        ask=ask if s == "X" else 600,
                        bid_size=30,
                        ask_size=30,
                        capacity=20,
                        tradable=True,
                        gap=0.03,
                        data_date=d,
                        open=ask,
                    )
                    for s in names
                },
                {},
                {},
            )

        return forward.observe(self.home, lambda: now, {}, fetch=quotes)

    def test_retry_trace_and_exit(self):
        first = self.seal()
        self.assertEqual(self.seal()["pending"], first["pending"])
        self.assertEqual(first["regular_sessions"], 0)
        self.assertIsNone(self.tick("2026-12-04", "09:30", 100, fail=True)["position"])
        self.assertIsNone(self.tick("2026-12-04", "09:40", 100, stale=True)["position"])
        f = self.tick("2026-12-04", "09:50", 100)
        self.assertEqual(f["position"]["qty"], 2)
        self.assertTrue(f["reconciled"])
        self.assertEqual(self.tick("2026-12-04", "09:51", 130), f)
        exit = self.tick("2026-12-10", "15:50", 110)
        self.assertEqual(exit["exits"], 1)
        self.assertTrue(exit["reconciled"])
        self.assertEqual(exit["average_hold"], 5)
        self.assertEqual(exit["benchmark_gaps"], 0)
        self.assertGreater(exit["pnl"], 19)
        self.assertFalse(exit["review_eligible"])
        with sqlite3.connect(self.home / "earnings-alpha/research.sqlite3") as db:
            log = [
                (k, json.loads(v))
                for k, v in db.execute("select event,body from ledger order by id")
            ]
        self.assertEqual(
            [k for k, v in log],
            ["decision", "observation_gap", "observation_gap", "entry", "exit"],
        )
        self.assertEqual(
            log[-1][1]["position"]["decision"]["signal_id"],
            log[0][1]["decision"]["signal_id"],
        )

    def test_old_release_and_unclosed_day(self):
        self.event["events"]["X"]["confirmed"][0]["accepted"] = "2026-12-02T14:00:00Z"
        self.assertIsNone(self.seal()["pending"])
        self.assertEqual(
            forward.observe(
                self.home, lambda: at("2026-12-04", "08:30"), self.event, self.broad
            )["status"],
            "awaiting_current_close",
        )

    def test_gap_does_not_create_fills(self):
        self.seal()
        self.tick("2026-12-04", "12:10", 100, fail=True)
        v = self.tick("2026-12-07", "09:40", 100)
        self.assertIsNone(v["position"])
        self.assertIsNone(v["pending"])
        self.assertEqual(v["nav"], 290)

    def test_block_bound_needs_history(self):
        self.assertIsNone(forward.bound([1] * 19, True))
        self.assertEqual(forward.bound([2] * 25, False), 2)
