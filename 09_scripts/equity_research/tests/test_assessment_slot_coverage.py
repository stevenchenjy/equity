"""Per-window receipt, historical cutoff and recovery semantics."""

from datetime import date, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from assessment_slot_coverage import (
    _brief_result,
    _short_result,
    next_window,
    slot_coverage,
)
from daily_common import ET, atomic_write_json, canonical_sha256
from short_assessment import RECEIPTS_REL


class ScheduledSlotCoverageTests(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.moment = datetime(2026, 12, 8, 9, 30, tzinfo=ET)
        self.close = self.moment.replace(hour=16, minute=0)
        self.window = {
            "id": "morning",
            "start": "09:30",
            "end": "10:30",
            "refresh_not_before": "08:00",
        }
        self.config = {
            "mandatory_daily_briefs": True,
            "delivery_assessment_effective_from": "2026-11-26",
            "short_assessment_slots_et": ["09:30", "14:00"],
            "delivery_windows_et": [self.window],
            "eod_publication_retry_slots_et": ["08:00"],
            "afternoon_refresh_slots_et": ["13:30"],
        }
        atomic_write_json(
            self.root / "00_project_control/active_production_config.json",
            {"notifications": self.config},
        )

    def receipt(self, status, minute, token, **extra):
        stamp = self.moment + timedelta(minutes=minute)
        row = {
            "slot_id": "2026-12-08/09:30",
            "claim_id": "a" * 32,
            "transition_id": token * 32,
            "status": status,
            "recorded_at": stamp.isoformat(),
            "started_at": self.moment.isoformat(),
            "expires_at": (self.moment + timedelta(minutes=10)).isoformat(),
            **extra,
        }
        rel = RECEIPTS_REL / row["claim_id"] / (row["transition_id"] + ".json")
        atomic_write_json(self.root / rel, row)
        return {**row, "receipt_path": str(rel)}

    def test_history_preserves_original_claim_and_checks_terminal_receipt(self):
        self.receipt("claimed", 1, "b")
        complete = self.receipt(
            "completed",
            7,
            "c",
            ended_at=(self.moment + timedelta(minutes=7)).isoformat(),
            result={"claim_id": "a" * 32},
        )

        def observed(at):
            return _short_result(
                self.root,
                self.moment,
                self.close,
                complete,
                self.moment + timedelta(minutes=at),
            )

        self.assertEqual(observed(0)["disposition"], "awaiting_review")
        self.assertEqual(observed(3)["disposition"], "in_progress")
        self.assertEqual(observed(20)["disposition"], "completed_review")
        atomic_write_json(self.root / complete["receipt_path"], {"status": "completed"})
        self.assertEqual(observed(20)["disposition"], "unverified_review")

    def test_processed_items_use_claim_inventory_and_do_not_imply_new_analysis(self):
        from daily_common import sha256_file
        positions = "05_risk_and_positions/current_positions.local.csv"
        path = self.root / positions
        path.parent.mkdir()
        path.write_text("ticker\nSYN\n")
        complete = self.receipt("completed", 7, "d",
            ended_at=(self.moment + timedelta(minutes=7)).isoformat(),
            context={"input_bindings": {"account_market": {positions: sha256_file(path)}}},
            result={"claim_id": "a" * 32, "items": [{"ticker": "SYN"}, {"ticker": "OTHER"}],
                    "outcome": "unresolved", "accepted_amendments": []})
        def work():
            return _short_result(self.root, self.moment, self.close, complete, self.close)["analyst_work"]
        self.assertEqual(work()["processed_items"], {"held": 1, "outsider": 1})
        self.assertIsNone(work()["changed_judgments"])
        self.assertEqual(work()["accepted_amendments"], 0)
        path.write_text("ticker\nOTHER\n")
        self.assertEqual(work()["processed_items"], {"unknown": 2})

    def test_late_unsupported_completion_and_expired_claim(self):
        row = self.receipt(
            "completed",
            11,
            "b",
            ended_at=(self.moment + timedelta(minutes=11)).isoformat(),
            result={"claim_id": "a" * 32},
        )
        self.assertEqual(
            _short_result(self.root, self.moment, self.close, row, self.close)[
                "disposition"
            ],
            "unverified_review",
        )
        claimed = self.receipt(
            "claimed", 2, "c", publication_validation_error="changed_inputs"
        )
        result = _short_result(self.root, self.moment, self.close, claimed, self.close)
        self.assertEqual(
            (result["disposition"], result["failed_dependency"]),
            ("expired_awaiting_terminal_receipt", "changed_inputs"),
        )

    def test_publication_stage_is_bound_to_claim_and_cutoff(self):
        from short_publication import SCHEMA

        claimed = self.receipt(
            "claimed", 1, "b", publication_validation_error="changed_inputs"
        )
        ended = self.moment + timedelta(minutes=4)
        publication = {
            "schema_version": SCHEMA,
            "claim_id": claimed["claim_id"],
            "completed_at": ended.isoformat(),
            "outcome": "failed",
            "reason": "short_publication_stage_failed:market_refresh",
            "email_sent": False,
            "trade_placed": False,
        }
        digest = canonical_sha256(publication)
        publication["receipt_sha256"] = digest
        path = (self.root / claimed["receipt_path"]).parent / (
            "publication-" + digest + ".json"
        )
        atomic_write_json(path, publication)

        def at(stamp):
            return _short_result(self.root, self.moment, self.close, claimed, stamp)

        self.assertEqual(
            at(ended - timedelta(seconds=1))["failed_dependency"], "changed_inputs"
        )
        after = at(ended + timedelta(seconds=1))
        self.assertEqual(after["failed_dependency"], publication["reason"])
        self.assertEqual(after["initial_publication_error"], "changed_inputs")
        publication["reason"] = "invented"
        atomic_write_json(path, publication)
        self.assertEqual(at(ended)["disposition"], "unverified_review")

    def test_trading_sessions_and_as_of_recovery(self):
        cutoff = datetime(2026, 11, 30, 9, 40, tzinfo=ET)
        report = slot_coverage(self.root, cutoff, start=date(2026, 11, 26))
        ids = {r["slot_id"] for r in report["slots"]}
        self.assertEqual(
            ids,
            {
                "2026-11-27/morning",
                "2026-11-27/09:30",
                "2026-11-30/morning",
                "2026-11-30/09:30",
            },
        )
        self.assertEqual(
            next_window(
                self.config, datetime(2026, 11, 27, 9, 40, tzinfo=ET), "short_review"
            ),
            "2026-11-30T09:30:00-05:00",
        )
        state = {
            "delivery_windows": {
                "morning": {
                    "decision_terminal_reason": "recorded_after_cutoff",
                    "decision_window_closed_at": "2026-12-08T17:30:00-05:00",
                }
            }
        }
        self.assertEqual(
            _brief_result(
                self.root, self.moment.date(), self.window, [], state, self.close
            )["failed_dependency"],
            "no_confirmed_delivery_in_scheduled_window",
        )
        claim = {
            "status": "send_claimed",
            "email_sent": "no",
            "reason": "delivery_mode=scheduled_brief;scheduled_slot=morning;delivery_purpose_v1=brief:2026-12-08:morning",
            "timestamp": self.moment.isoformat(),
        }
        self.assertEqual(
            _brief_result(
                self.root, self.moment.date(), self.window, [claim], {}, self.close
            )["disposition"],
            "delivery_unknown",
        )
