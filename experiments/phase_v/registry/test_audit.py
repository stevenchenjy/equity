"""Native-layout, revision, clock and recovery regressions for the private registry."""

from datetime import datetime
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from capture import publication, read_source
from engine import NY, canonical, inspect_db, open_db, seal, sha, verify
from evaluate import evaluate, parse, sessions
from run import cycle


class Audit(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.t = "2026-12-02T10:00:00+00:00"
        self.start = "2026-12-02T06:00:00+00:00"

    def fixture(self):
        home = self.root / "local"
        runtime = self.root / "runtime"
        research = runtime / "04_research/company_research"
        (research / "opportunities.local/assessments").mkdir(parents=True)
        (research / "opportunities.local/history").mkdir()
        (runtime / "08_reviews/decision_publications.local/generations").mkdir(
            parents=True
        )
        (research / "recommendation_snapshots.local.jsonl").write_text("")
        delivery = runtime / "07_automation/email_delivery/daily_delivery_ledger.csv"
        delivery.parent.mkdir(parents=True)
        delivery.write_text("timestamp,email_sent,decision_sha256\n")
        return home, runtime, research

    def test_publication_clock_native_roles_and_receipt_only(self):
        sent = self.root / "sent_decisions.local"
        sent.mkdir()
        path = self.root / "ledger.csv"
        clock = "2026-12-02T08:00:00+00:00"
        obj = dict(
            decision_code="HOLD",
            generated_at=clock,
            held_positions=[dict(ticker="AAPL", action="HOLD")],
            watch_candidates=[dict(ticker="ZZZZ", reason="watch")],
            eligible_new_position_review_candidates=["ZZZZ"],
            pending_stability_candidates=["YYYY"],
        )

        def receipts(data):
            raw = canonical(data).encode()
            digest = sha(raw)
            (sent / (digest + ".json")).write_bytes(raw)
            row = dict(timestamp=self.t, email_sent="yes", decision_sha256=digest)
            return list(publication(row, path, self.start))

        rows = receipts(obj)
        self.assertEqual(len(rows), 4)
        z = next(r for r in rows if r[4] == "ZZZZ")
        self.assertEqual(
            set(z[3]["published_roles"]),
            {"watch_candidates", "eligible_new_position_review_candidates"},
        )
        self.assertEqual(z[2], clock)
        self.assertEqual(
            len(receipts({**obj, "generated_at": "2026-12-01T05:00:00Z"})), 1
        )
        db = open_db(self.root)
        self.addCleanup(db.close)
        for args in receipts({**obj, "generated_at": None}):
            seal(db, *args, self.start, self.t)
        cohorts = [
            json.loads(r[0])["capture_cohort"]
            for r in db.execute("SELECT body FROM ledger")
        ]
        self.assertEqual(cohorts.count("publication_time_only"), 3)

    def test_capital_member_clock_and_republication_identity(self):
        member = dict(
            generated_at=self.t,
            action="wait",
            decisions=[dict(ticker="QQQ", decision="wait")],
        )
        raw = canonical(member).encode()
        digest = sha(raw)
        db = open_db(self.root)
        self.addCleanup(db.close)
        for generation in ["first", "repeat"]:
            folder = self.root / generation
            folder.mkdir()
            (folder / "capital_decision.local.json").write_bytes(raw)
            manifest = folder / "manifest.json"
            manifest.write_text(
                canonical(
                    dict(
                        provenance={"generated_at": "2026-12-01T23:00:00Z"},
                        members={
                            "08_reviews/current/capital_decision.local.json": digest
                        },
                    )
                )
            )
            rows = list(read_source("capital_generation", manifest, self.start))
            self.assertEqual(rows[1][2], self.t)
            for args in rows:
                seal(db, *args, self.start, self.t)
        records = [json.loads(r[0]) for r in db.execute("SELECT body FROM ledger")]
        self.assertEqual(sum(r["origin"] == "capital_opportunity" for r in records), 1)
        self.assertEqual(sum(r["origin"] == "capital_generation" for r in records), 2)

    def test_frozen_origin_and_daily_links_survive_vendor_revisions(self):
        db = open_db(self.root)
        self.addCleanup(db.close)
        seal(
            db,
            "source",
            "id",
            self.t,
            {
                "forecast": {
                    "sessions": 5,
                    "target_price": 103,
                    "price_basis": "as_sealed_nominal_usd",
                }
            },
            "QQQ",
            "HOLD",
            self.start,
            self.t,
        )
        db.commit()
        days = sessions(datetime(2026, 12, 2).date(), datetime(2026, 12, 10).date())

        def quotes(vintage):
            p = {
                "initial": [100, 102, 102, 102, 102, 102],
                "revised": [50, 100, 100, 100, 100, 100],
            }[vintage]
            return lambda s: (
                {ds: (x, x) for ds, x in zip(days, p)},
                [],
                vintage + "-" + s,
            )

        self.assertEqual(
            evaluate(db, datetime(2026, 12, 4, 18, tzinfo=NY), quotes("initial")), []
        )
        self.assertEqual(
            evaluate(db, datetime(2026, 12, 10, 18, tzinfo=NY), quotes("revised")), []
        )
        rows = {
            r["sessions"]: r
            for r in (
                json.loads(t[0])
                for t in db.execute("SELECT body FROM ledger WHERE kind='outcome'")
            )
        }
        self.assertAlmostEqual(rows[1]["security_return"], 0.02)
        self.assertAlmostEqual(rows[5]["security_return"], 0.02)
        self.assertIsNone(rows[5]["excess_sector"])
        self.assertEqual(rows[5]["target_error_usd"], -3)
        self.assertEqual(rows[5]["source_sha256"]["QQQ"], "revised-QQQ")
        head = verify(db)
        self.assertEqual(
            evaluate(
                db,
                datetime(2026, 12, 10, 18, tzinfo=NY),
                lambda _: self.fail("already frozen input requested"),
            ),
            [],
        )
        self.assertEqual(head, verify(db))

    def test_sources_immutable_and_dates_grouped_by_new_york_origin(self):
        db = open_db(self.root)
        self.addCleanup(db.close)
        for k, stamp in enumerate(
            [
                "2026-12-02T05:30:00Z",
                "2026-12-02T02:00:00-05:00",
                "2026-12-03T06:00:00Z",
            ]
        ):
            seal(
                db,
                "assessment",
                str(k),
                stamp,
                {"opportunity_id": "same", "score": k, "sector_etf": {"invalid": True}},
                "aapl",
                "deferred",
                "2026-12-01T00:00:00Z",
                "2026-12-03T12:00:00Z",
                {"AAPL": "XLK"},
            )
        obs = [
            json.loads(v[0]) for v in db.execute("SELECT body FROM ledger ORDER BY seq")
        ]
        self.assertEqual(obs[0]["decision_group"], obs[1]["decision_group"])
        self.assertNotEqual(obs[0]["decision_group"], obs[2]["decision_group"])
        self.assertEqual(obs[0]["fields"]["sector_etf"], "XLK")
        self.assertEqual(obs[0]["capture_cohort"], "late")
        with self.assertRaises(ValueError):
            seal(
                db,
                "submission",
                "no",
                self.t,
                {"forecast": {"sessions": True}},
                "QQQ",
                "accept",
                self.start,
                self.t,
            )

    def test_missing_database_and_broken_chain_fail_before_new_inception(self):
        home, runtime, research = self.fixture()
        initial = cycle(home, runtime)
        d = open_db(home)
        d.execute("DROP TRIGGER stop_edit")
        d.execute("UPDATE ledger SET body='{}'")
        d.commit()
        d.close()
        with self.assertRaisesRegex(ValueError, "broken evidence chain"):
            cycle(home, runtime)
        (home / "ledger.sqlite3").unlink()
        with self.assertRaisesRegex(ValueError, "restore the original"):
            cycle(home, runtime)
        with self.assertRaises(sqlite3.OperationalError):
            inspect_db(home)
        self.assertFalse((home / "ledger.sqlite3").exists())
        self.assertEqual(
            json.loads((home / "last_run.json").read_bytes())["chain_head"],
            initial["chain_head"],
        )

    def test_partial_snapshot_recovers_valid_later_line_and_native_journal_hash(self):
        home, runtime, research = self.fixture()
        out = cycle(home, runtime)
        stamp = datetime.now(NY).isoformat()
        r = dict(
            snapshot_id="good", created_at=stamp, ticker="SPY", action_label="HOLD"
        )
        snap = research / "recommendation_snapshots.local.jsonl"
        snap.write_text("{malformed\n" + json.dumps(r) + "\n")
        result = cycle(home, runtime)
        self.assertEqual(
            (result["input_and_price_errors"], result["decisions"]), (1, 1)
        )
        snap.write_text(json.dumps(r) + "\n")
        self.assertEqual(cycle(home, runtime)["input_and_price_errors"], 0)
        p = research / "opportunities.local/store.json"
        event = dict(
            kind="transition",
            opportunity_id="x",
            recorded_at=stamp,
            ticker="SPY",
            to_state="declined",
            previous_hash="",
        )
        event["record_hash"] = sha(canonical(event).encode())
        p.write_text(json.dumps({"events": [event]}, indent=2))
        self.assertEqual(cycle(home, runtime)["decisions"], 2)
        event["to_state"] = "accepted"
        p.write_text(json.dumps({"events": [event]}, indent=2))
        self.assertEqual(cycle(home, runtime)["input_and_price_errors"], 1)
        self.assertEqual(out["inception_utc"], cycle(home, runtime)["inception_utc"])

    def test_quote_clock_identity_and_calendar(self):
        data = {
            "meta": {
                "symbol": "SPY",
                "instrumentType": "ETF",
                "currency": "USD",
                "dataGranularity": "1d",
                "exchangeTimezoneName": "America/New_York",
            },
            "timestamp": [1796135400],
            "indicators": {
                "adjclose": [{"adjclose": [100]}],
                "quote": [{"close": [100]}],
            },
        }

        def raw():
            return json.dumps({"chart": {"result": [data]}}).encode()

        self.assertEqual(len(parse(raw(), "SPY")[0]), 1)
        data["meta"]["exchangeTimezoneName"] = "Asia/Tokyo"
        with self.assertRaisesRegex(ValueError, "listing clock"):
            parse(raw(), "SPY")
        self.assertEqual(
            sessions(datetime(2027, 12, 30).date(), datetime(2028, 1, 4).date()),
            ["2027-12-31", "2028-01-03", "2028-01-04"],
        )


if __name__ == "__main__":
    unittest.main()
