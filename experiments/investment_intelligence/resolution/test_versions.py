"""Publication, immutable originals, separate economic identities and review replay."""

from datetime import timedelta
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from experiments.investment_intelligence import journal, publisher
from experiments.investment_intelligence.test_publisher import fixture
from experiments.operational_integration.operations import worker
from . import reviews, versions


class Versions(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.db = worker.open_store(self.home)
        self.addCleanup(self.db.close)
        self.start = journal.stamp("2026-12-03T15:02:03Z")
        self.calls = []
        self.seq = 0

    def reviewer(self, facts):
        self.calls.append(facts)
        return dict.fromkeys(reviews.FIELDS, "Reviewed the supplied public facts."), {
            "input_tokens": 202,
            "output_tokens": 54,
        }

    def publish(
        self,
        *,
        signal="version-a",
        action="defer",
        legacy=False,
        day_session=None,
        leads=(),
        useful=True,
    ):
        at = self.start + timedelta(minutes=30 * self.seq)
        self.seq += 1

        def collect(now, v):
            p = fixture(now, {"status": action})
            case = p["research"]["opportunities"][0]
            case["case_family"] = "earnings"
            if not legacy:
                note = dict(
                    symbol="TEST",
                    case_family="earnings",
                    horizon=case["horizon"],
                    status=action,
                    as_of_utc=now.isoformat(),
                    research_resolution="assessment",
                    summary="Example.",
                    evidence_key=signal,
                    has_new_evidence=useful,
                    trigger="Check the next quarterly filing.",
                    sources=[],
                    public_review_evidence=[
                        "Published sales grew 3%."
                        if signal == "version-a"
                        else "Published revised sales grew 2%."
                    ],
                    private_broker_secret="NEVER_FORWARD",
                )
                p["resolution"] = {
                    "as_of": now.isoformat(),
                    "cases": [note],
                    "discovery": {"leads": list(leads)},
                }
                p["instruments"]["market_hours_validation"] = {
                    "subjects": [
                        dict(symbol="TEST", material_economics_state=day_session)
                    ]
                }
            return p

        result = publisher.scheduled(
            self.db,
            self.home,
            at,
            {},
            collector=collect,
            clock=lambda: at + timedelta(seconds=1),
            reviewer=self.reviewer,
        )
        return json.loads(
            Path(result["private_report"]).with_suffix(".json").read_bytes()
        )

    def test_legacy_and_new_evidence_do_not_manufacture_new_investment_decisions(self):
        old = self.publish(legacy=True)
        first = self.publish()
        same = self.publish()
        changed = self.publish(signal="version-b")
        action = self.publish(signal="version-b", action="reject")
        repeat = self.publish(signal="version-b", action="reject")

        def event(p):
            return p["resolution_registry"]["events"][0]

        self.assertEqual(
            event(first)["decision_id"], old["observations"][0]["decision_id"]
        )
        self.assertEqual(event(same)["version_id"], event(first)["version_id"])
        self.assertNotEqual(event(first)["event_id"], event(same)["event_id"])
        self.assertEqual(
            event(changed)["predecessor_version_id"], event(first)["version_id"]
        )
        self.assertEqual(event(changed)["decision_id"], event(first)["decision_id"])
        self.assertEqual(
            event(action)["previous_decision_id"], event(changed)["decision_id"]
        )
        self.assertEqual(
            event(repeat)["opportunity_id"], event(changed)["opportunity_id"]
        )
        self.assertEqual(len(self.calls), 2)
        self.assertNotIn("NEVER_FORWARD", json.dumps(self.calls))
        self.assertEqual(
            repeat["resolution_registry"]["cumulative"],
            dict(
                raw_events=5,
                unique_opportunities=1,
                distinct_decisions=2,
                thesis_revisions=2,
                unchanged_monitoring=2,
            ),
        )
        publisher.audit(self.db, self.home)
        self.assertGreater(
            (self.home / "research-reviews" / (first["codex_review"] + ".md"))
            .stat()
            .st_size,
            0,
        )

    def test_repeated_public_discovery_and_returning_sector_leadership(self):
        def leads(symbol):
            return [
                {
                    "symbol": symbol,
                    "kind": "sector_comparison",
                    "evidence_key": symbol,
                    "detail": "relative leadership",
                },
                {
                    "symbol": "TEST",
                    "kind": "material_filing",
                    "evidence_key": "filing-once",
                    "detail": "dated 10-Q",
                },
            ]

        a, b, c, d = (
            self.publish(leads=leads(x))["resolution_registry"]
            for x in ("XLI", "XLI", "XLK", "XLI")
        )
        self.assertEqual(
            [r["discovery_events"] for r in (a, b, c, d)],
            [["XLI", "filing-once"], [], ["XLK"], ["XLI"]],
        )
        self.assertNotEqual(
            a["discovery_event_ids"]["XLI"], d["discovery_event_ids"]["XLI"]
        )
        self.assertEqual(len(self.calls), 1)
        publisher.audit(self.db, self.home)

    def test_control_without_new_evidence_crosses_upgrade_as_monitor(self):
        before = self.publish(legacy=True)
        p = self.publish(useful=False)
        self.assertEqual(p["resolution_registry"]["unchanged_monitoring"], 1)
        self.assertEqual(
            p["resolution_registry"]["events"][0]["decision_id"],
            before["observations"][0]["decision_id"],
        )
        self.assertFalse(self.calls)

    def test_missing_quote_does_not_erase_last_comparable_term(self):
        first = self.publish(day_session={"band": "typical"})
        limited = self.publish(day_session=None)
        recovered = self.publish(day_session={"band": "typical"})
        actual = self.publish(day_session={"band": "wide"})
        self.assertEqual(
            [
                r["resolution_registry"]["unchanged_monitoring"]
                for r in [first, limited, recovered, actual]
            ],
            [0, 1, 1, 0],
        )
        self.assertEqual(
            actual["resolution_registry"]["events"][0]["reasons"],
            ["instrument_economics"],
        )

    def test_distinct_event_retry_preserves_an_unverified_call(self):
        self.publish()
        ident = self.db.execute("SELECT id FROM opportunity_reviews").fetchone()[0]
        with self.db:
            self.db.execute(
                "UPDATE opportunity_reviews SET state='running',claimed_at='2026-01-01T00:00:00+00:00' WHERE id=?",
                (ident,),
            )
        reviews.dispatch(
            self.db,
            self.home,
            lambda _: self.fail("repeated an already claimed request"),
        )
        self.assertEqual(reviews.status(self.db, ident)["state"], "interrupted")
        self.assertIn(
            "completion_unverified",
            (self.home / "research-reviews" / (ident + ".md")).read_text(),
        )

    def test_review_correction_preserves_source_and_rejects_absent_excerpt(self):
        packet = self.publish()
        ident = packet["codex_review"]
        old = self.db.execute("SELECT result FROM opportunity_reviews").fetchone()[0]
        reviews.clarify(
            self.db,
            self.home,
            ident,
            "material_change",
            "Reviewed the supplied public facts.",
            "Verified the issuer segment.",
            "https://www.sec.gov/example",
        )
        self.assertEqual(
            old, self.db.execute("SELECT result FROM opportunity_reviews").fetchone()[0]
        )
        self.assertIn(
            "Verified the issuer segment.",
            (self.home / "research-reviews" / (ident + ".md")).read_text(),
        )
        with self.assertRaises(ValueError):
            reviews.clarify(
                self.db,
                self.home,
                ident,
                "material_change",
                "no such excerpt",
                "replacement",
                "https://www.sec.gov/example",
            )
        publisher.audit(self.db, self.home)

    def test_unsupported_numeric_interpretation_keeps_sourced_number(self):
        def modeled(facts):
            return {
                **dict.fromkeys(reviews.FIELDS, "The issuer grew 121%."),
                "_format": "source_linked_interpretation",
            }, {"input_tokens": 100, "output_tokens": 20}

        self.reviewer = modeled
        packet = self.publish()
        text = (
            self.home / "research-reviews" / (packet["codex_review"] + ".md")
        ).read_text()
        self.assertNotIn("121%", text)
        self.assertIn("Published sales grew 3%.", text)

    def test_stale_render_of_completed_review_heals_without_new_call(self):
        packet = self.publish()
        path = self.home / "research-reviews" / (packet["codex_review"] + ".md")
        expected = path.read_bytes()
        path.write_bytes(b"Review status is running.")
        with self.assertRaisesRegex(ValueError, "rendering differs"):
            publisher.audit(self.db, self.home)
        reviews.dispatch(self.db, self.home, lambda _: self.fail("duplicate inference"))
        self.assertEqual(path.read_bytes(), expected)
        self.assertEqual(
            publisher.audit(self.db, self.home)["material_reviews"], {"completed": 1}
        )

    def test_registration_precedes_receipt_and_history_is_immutable(self):
        self.assertFalse(versions.eligible("2026-12-01T15:00:00Z"))
        self.publish()
        import sqlite3

        with self.assertRaisesRegex(sqlite3.IntegrityError, "immutable"):
            self.db.execute("DELETE FROM opportunity_events")
