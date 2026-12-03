"""A rejected model request must neither consume a fresh turn nor authorize a purchase."""

from datetime import UTC, datetime, timedelta
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from . import allowance, reviews


class ResearchAvailability(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.home = Path(scratch.name).resolve()
        self.path = self.home / "test.sqlite"
        self.db = sqlite3.connect(self.path)
        self.addCleanup(self.db.close)
        reviews.initialize(self.db)
        self.now = datetime.now(UTC)
        self.reset = self.now + timedelta(hours=4)

    def packet(
        self,
        slot="one",
        symbol="TEST",
        evidence="Issuer reported a revised cash flow forecast.",
    ):
        case = dict(
            symbol=symbol,
            case_family="issuer",
            horizon="one quarter",
            eligible_for_simulated_entry=True,
            native_terms=dict(instruction_id=symbol + "-instruction", side="buy"),
        )
        note = dict(
            symbol=symbol,
            case_family="issuer",
            horizon="one quarter",
            public_review_evidence=[evidence],
        )
        return dict(
            slot=slot,
            research=dict(opportunities=[case]),
            resolution=dict(cases=[note], discovery=dict(leads=[])),
            resolution_registry=dict(
                events=[
                    dict(
                        opportunity_id=symbol,
                        event_id=slot,
                        reasons=["thesis_evidence"],
                    )
                ],
                discovery_events=[],
                discovery_event_ids={},
            ),
        )

    def test_provider_reset_and_missing_meter(self):
        window = lambda used, at: dict(usedPercent=used, resetsAt=int(at.timestamp()))
        full = dict(
            rateLimits=dict(
                primary=window(100, self.now + timedelta(hours=1)),
                secondary=window(100, self.reset),
            )
        )
        with self.assertRaises(allowance.Deferred) as hit:
            allowance.require_available(full, self.now)
        self.assertEqual(hit.exception.failure_code, "provider_rate_limit")
        self.assertEqual(
            int(hit.exception.retry_at.timestamp()), int(self.reset.timestamp())
        )
        with self.assertRaisesRegex(allowance.Deferred, "allowance_unverified"):
            allowance.require_available({"rateLimits": {"primary": None}}, self.now)
        allowance.require_available(
            {"rateLimits": {"primary": window(50, self.reset)}}, self.now
        )

    def test_new_issuer_catalyst_requires_review_even_without_a_case_event(self):
        first = self.packet("first")
        second = self.packet("second")
        second["resolution_registry"]["events"][0]["reasons"] = []
        second["resolution"]["discovery"]["leads"].append(
            dict(
                kind="issuer_catalyst",
                symbol="TEST",
                evidence_key="new-catalyst",
                public_review_evidence="The company withdrew annual guidance.",
            )
        )
        with self.db:
            prior = reviews.enqueue(self.db, first)
            current = reviews.enqueue(self.db, second)
        self.assertIsNotNone(current)
        self.assertNotEqual(current, prior)
        self.assertEqual(second["entry_research"][0]["request"], current)
        self.assertNotEqual(
            second["entry_research"][0]["evidence"],
            first["entry_research"][0]["evidence"],
        )

    def test_quota_restart_independent_subjects_and_current_receipts(self):
        first = self.packet()
        second = self.packet("two", "NEXT")
        with self.db:
            ident = reviews.enqueue(self.db, first)
        attempts = []

        def unavailable(facts):
            attempts.append(facts)
            raise allowance.Deferred("provider_rate_limit", self.reset)

        def success(facts):
            attempts.append(facts)
            return dict.fromkeys(reviews.FIELDS, "Reviewed the issuer evidence."), dict(
                input_tokens=101, output_tokens=23
            )

        reviews.dispatch(self.db, self.home, unavailable, clock=lambda: self.now)
        self.assertEqual(
            reviews.entry_states(self.db, first, self.now),
            {"TEST-instruction": "waiting_for_allowance"},
        )
        self.assertIn(
            self.reset.isoformat(),
            (self.home / "research-reviews" / (ident + ".md")).read_text(),
        )
        with sqlite3.connect(self.path) as reopened:
            self.addCleanup(reopened.close)
            with reopened:
                reviews.enqueue(reopened, second)
            reviews.dispatch(
                reopened,
                self.home,
                success,
                clock=lambda: self.reset - timedelta(seconds=1),
            )
            self.assertEqual(len(attempts), 1)
            reviews.dispatch(reopened, self.home, success, clock=lambda: self.reset)
            self.assertEqual(len(attempts), 2)
            self.assertEqual(
                reviews.entry_states(reopened, first, self.reset),
                {"TEST-instruction": "completed"},
            )
            self.assertEqual(
                reviews.entry_states(reopened, second, self.reset),
                {"NEXT-instruction": "queued"},
            )
            self.assertNotEqual(
                reviews.entry_states(reopened, first, self.now - timedelta(days=1))[
                    "TEST-instruction"
                ],
                "completed",
            )
            second["entry_research"] = first["entry_research"]
            self.assertEqual(
                reviews.entry_states(reopened, second, self.reset)["NEXT-instruction"],
                "missing_review",
            )
            same = self.packet("three")
            same["resolution_registry"]["events"][0]["reasons"] = [
                "instrument_economics"
            ]
            with reopened:
                self.assertIsNone(reviews.enqueue(reopened, same))
            self.assertEqual(
                reviews.entry_states(reopened, same, self.reset),
                {"TEST-instruction": "completed"},
            )
            revised = self.packet("four", evidence="Issuer withdrew the forecast.")
            with reopened:
                self.assertIsNotNone(reviews.enqueue(reopened, revised))
            self.assertEqual(
                reviews.entry_states(reopened, revised, self.reset),
                {"TEST-instruction": "queued"},
            )
            self.assertEqual(reviews.usage_summary(reopened)["input_tokens"], 101)
            self.assertNotIn("NEXT-instruction", json.dumps(attempts))
