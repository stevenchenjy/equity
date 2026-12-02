import csv
from datetime import datetime, timedelta
import json
from pathlib import Path
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import patch
from capture import collect, history_events, read_source
from engine import (
    HORIZONS,
    NY,
    UTC,
    append,
    canonical,
    extracted,
    open_db,
    seal,
    sha,
    verify,
)
from evaluate import evaluate, markout, sessions
from run import cycle


class DecisionRegistryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.db = open_db(self.root)
        self.addCleanup(self.db.close)
        self.t = "2026-12-02T10:00:00+00:00"
        self.inception = "2026-12-02T06:00:00+00:00"
        self.data = dict(
            holding_period="20 sessions",
            negative_evidence="sourced margin decline",
            forecast={
                "sessions": 5,
                "target_price": 107,
                "price_basis": "as_sealed_nominal_usd",
                "probability_positive": 0.6,
            },
            sector_etf="XLK",
        )

    def add(self, action="deferred", stamp=None):
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            return seal(
                self.db,
                "fixture",
                "opportunity-a",
                stamp or self.t,
                self.data,
                "AAPL",
                action,
                self.inception,
                self.t,
            )

    def test_immutability_missing_distinct_from_negative_and_clock(self):
        self.assertTrue(self.add())
        self.assertFalse(self.add())
        self.assertFalse(self.add(stamp="2026-11-30T17:00:00Z"))
        with self.assertRaises(ValueError):
            self.add(stamp="2026-12-02T12:00:00Z")
        with self.assertRaises(ValueError):
            self.add(stamp="2026-12-02T05:00:00")
        r = self.db.execute("SELECT * FROM ledger").fetchone()
        body = json.loads(r["body"])
        self.assertEqual(body["action"], "deferred")
        self.assertIsNone(body["fields"]["estimated_execution_cost"])
        self.assertEqual(
            body["fields"]["negative_evidence"], self.data["negative_evidence"]
        )
        self.assertEqual(verify(self.db), (1, r["hash"]))
        for stmt in ("UPDATE ledger SET sealed='x'", "DELETE FROM ledger"):
            with self.assertRaises(sqlite3.IntegrityError):
                self.db.execute(stmt)

    def test_shifted_clock_and_full_path(self):
        self.add("rejected")
        days = sessions(
            datetime.fromisoformat(self.t).date(), datetime(2027, 7, 1).date()
        )
        self.assertEqual(days[:3], ["2026-12-03", "2026-12-04", "2026-12-07"])

        def get(sym):
            prices = {
                d: (100 + i, 100 + i) if sym == "AAPL" else (100, 100)
                for i, d in enumerate(days)
            }
            return prices, [], "fixture-" + sym

        # First close plus one session, with the conservative 18:00 local gate.
        evaluate(self.db, datetime(2026, 12, 4, 17, 59, tzinfo=NY), get)
        self.assertEqual(
            self.db.execute(
                "SELECT count(*) FROM ledger WHERE kind='outcome'"
            ).fetchone()[0],
            0,
        )
        for _ in range(2):
            self.assertEqual(
                evaluate(self.db, datetime(2027, 7, 1, 20, tzinfo=NY), get), []
            )
        rows = [
            json.loads(r[0])
            for r in self.db.execute(
                "SELECT body FROM ledger WHERE kind='outcome' ORDER BY seq"
            )
        ]
        self.assertEqual([r["sessions"] for r in rows], list(HORIZONS))
        self.assertAlmostEqual(rows[1]["excess_sector"], 0.05)
        self.assertAlmostEqual(rows[1]["brier_positive"], 0.16)
        self.assertEqual(rows[1]["target_error_usd"], -2)
        self.assertAlmostEqual(rows[-1]["mfe_close"], 1.26)
        self.assertEqual(rows[-1]["mae_close"], 0)
        self.assertEqual(verify(self.db)[0], 7 + 3 * (max(HORIZONS) + 1))
        rec = dict(fields=extracted(self.data), ticker="AAPL")

        def gap(sym):
            data, s, h = get(sym)
            if sym == "XLK":
                del data[days[1]]
            return data, s, h

        with self.assertRaisesRegex(ValueError, "fixed path"):
            markout(rec, days[:3], gap, self.t[:10])
        rec["fields"]["sector_etf"] = None
        self.assertIsNone(markout(rec, days[:3], get, self.t[:10])["excess_sector"])

        def split(sym):
            d, _, h = get(sym)
            return d, [days[1]], h

        self.assertIsNone(
            markout(rec, days[:6], split, self.t[:10])["target_error_usd"]
        )

    def test_changed_files_all_dispositions_real_entrypoint_and_follow_up(self):
        home = self.root / "private"
        runtime = self.root / "runtime"
        research = runtime / "04_research/company_research"
        (research / "opportunities.local/assessments").mkdir(parents=True)
        (research / "opportunities.local/history").mkdir()
        (runtime / "08_reviews/decision_publications.local/generations").mkdir(
            parents=True
        )
        snap = research / "recommendation_snapshots.local.jsonl"
        snap.write_text("")
        delivery = runtime / "07_automation/email_delivery/daily_delivery_ledger.csv"
        delivery.parent.mkdir(parents=True)
        delivery.write_text("timestamp,email_sent,decision_sha256\n")
        cycle(home, runtime)
        stamp = datetime.now(UTC).isoformat()
        for action in (
            "accepted",
            "rejected",
            "no_action",
            "deferred",
            "never_executed",
        ):
            r = dict(
                decision_id=action, source_time=stamp, disposition=action, ticker="SPY"
            )
            (home / "inbox" / (action + ".json")).write_text(json.dumps(r))

        def snapshot(i):
            return dict(
                snapshot_id=str(i), created_at=stamp, ticker="SPY", action_label="hold"
            )

        snap.write_text(json.dumps(snapshot(1)) + "\n")
        out = cycle(home, runtime)
        self.assertEqual(out["input_and_price_errors"], 0)
        self.assertEqual(out["decisions"], 6)
        self.assertEqual(cycle(home, runtime)["decisions"], 6)
        db = open_db(home)
        self.addCleanup(db.close)
        key = db.execute(
            "SELECT id FROM ledger WHERE kind='decision' LIMIT 1"
        ).fetchone()[0]
        r = dict(
            kind="follow_up",
            decision_id=key,
            observed_at=datetime.now(UTC).isoformat(),
            outcome="missed",
            source_reference="archived issuer release",
        )
        (home / "inbox/follow.json").write_text(json.dumps(r))
        self.assertEqual(cycle(home, runtime)["input_and_price_errors"], 0)
        self.assertEqual(verify(db)[0], 8)
        snap.write_text(snap.read_text() + json.dumps(snapshot(2)) + "\n{")
        self.assertEqual(cycle(home, runtime)["input_and_price_errors"], 1)
        self.assertEqual(
            db.execute("SELECT count(*) FROM ledger WHERE kind='decision'").fetchone()[
                0
            ],
            7,
        )
        snap.write_text("\n".join(json.dumps(snapshot(i)) for i in (1, 2)) + "\n")
        self.assertEqual(cycle(home, runtime)["decisions"], 7)

    def test_native_generation_delivery_and_journal_roles(self):
        path = self.root / "history.json"
        ev = dict(
            kind="detected",
            observation={"ticker": "QQQ"},
            opportunity_id="q",
            record_hash="1",
            recorded_at=self.t,
            to_state="seen",
        )
        tr = dict(
            kind="transition",
            opportunity_id="q",
            record_hash="2",
            recorded_at=self.t,
            from_state="seen",
            to_state="rejected",
        )
        change = {**ev, "kind": "observed", "record_hash": "3"}
        prior = ""
        for event in [ev, change, tr]:
            event["previous_hash"] = prior
            event["record_hash"] = sha(
                canonical(
                    {k: v for k, v in event.items() if k != "record_hash"}
                ).encode()
            )
            prior = event["record_hash"]
        path.write_text(json.dumps({"events": [ev, change, tr]}, indent=2))
        a = list(read_source("journal", path, self.inception))
        self.assertEqual(
            [(r[4], r[5]) for r in a], [("QQQ", "seen"), ("QQQ", "rejected")]
        )
        pub = json.dumps(
            {
                "decision_code": "hold",
                "held_positions": [{"ticker": "QQQ", "action": "hold"}],
            }
        ).encode()
        d = sha(pub)
        (self.root / "sent_decisions.local").mkdir()
        blob = self.root / "sent_decisions.local" / (d + ".json")
        blob.write_bytes(pub)
        f = self.root / "delivery.csv"
        f.write_text(
            "timestamp,email_sent,decision_sha256\n" + self.t + ",yes," + d + "\n"
        )
        self.assertEqual(len(list(read_source("deliveries", f, self.inception))), 2)
        blob.write_bytes(pub + b" ")
        with self.assertRaises(ValueError):
            list(read_source("deliveries", f, self.inception))
        cap = json.dumps(
            {
                "decisions": [{"ticker": "QQQ", "decision": "NO_ACTION"}],
                "action": "hold",
            }
        ).encode()
        (self.root / "capital_decision.local.json").write_bytes(cap)
        manifest = dict(
            provenance={"generated_at": self.t},
            members={"08_reviews/current/capital_decision.local.json": sha(cap)},
        )
        f = self.root / "manifest.json"
        f.write_text(json.dumps(manifest))
        self.assertEqual(
            list(read_source("capital_generation", f, self.inception))[1][-1],
            "NO_ACTION",
        )
