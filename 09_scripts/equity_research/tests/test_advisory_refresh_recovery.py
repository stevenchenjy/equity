"""Advisory failures must remain visible without starving required publication."""
from __future__ import annotations

import copy
from datetime import datetime, timedelta
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zoneinfo import ZoneInfo

from _support import SCRIPT_DIR  # noqa: F401
from daily_common import atomic_write_json, read_json
import run_daily_refresh as refresh
import test_coordinated_attention_view as coordinated_fixtures

NOW = datetime(2026, 11, 27, 22, 47, 45, tzinfo=ZoneInfo("America/New_York"))
OBJECTIVE_MARKER = "04_research/company_research/opportunities.local/last_objective_run.json"


class AdvisoryObjectiveRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def failed_progress(self, exit_code=124):
        return {"started_at": NOW.isoformat(), "steps": [{
            "name": "research_opportunity_objective", "exit_code": exit_code,
            "allowed_to_fail": True, "outcome": "timed_out" if exit_code == 124 else "failed",
            "attention_view_deferral_requested": True,
            "started_at": (NOW + timedelta(seconds=1)).isoformat(),
            "completed_at": (NOW + timedelta(seconds=242)).isoformat(),
        }]}

    def test_failed_requested_deferral_does_not_even_read_a_partial_or_old_marker(self):
        for code in (1, 3, 124, 137):
            with self.subTest(exit_code=code), patch.object(refresh, "ROOT", self.root), \
                    patch.object(refresh, "read_json", side_effect=AssertionError("failed child marker was read")):
                self.assertIsNone(refresh._attention_deferral(self.failed_progress(code)))

    def test_timeout_is_preserved_while_current_backlog_and_decision_children_run(self):
        progress = {"started_at": NOW.isoformat(), "steps": []}
        objective_spec = next(s for s in refresh.STEP_SPECS if s[0] == "research_opportunity_objective")
        final_spec = next(s for s in refresh.STEP_SPECS if s[0] == "research_backlog_view")
        decision_spec = next(s for s in refresh.STEP_SPECS if s[0] == "daily_decision")
        clock = NOW + timedelta(seconds=250)

        def child(name, script, allowed, **kwargs):
            if name == "research_opportunity_objective":
                result = copy.deepcopy(self.failed_progress()["steps"][0])
                result.update(script=script, duration_seconds=241.258,
                              result_code="child_timeout_240_seconds")
                return refresh._record_work_step(result)
            return {"name": name, "script": script, "allowed_to_fail": allowed,
                    "started_at": clock.isoformat(), "completed_at": clock.isoformat(),
                    "duration_seconds": 0, "exit_code": 0, "outcome": "passed",
                    "result_code": "child_completed"}

        with patch.object(refresh, "ROOT", self.root), patch.object(refresh, "now_et", return_value=clock), \
                patch.object(refresh, "run_step", side_effect=child) as spawned:
            failed = refresh._progress_step(progress, objective_spec, refresh.MARKET_SNAPSHOT_REUSE,
                                            defer_attention_view=True)
            self.assertEqual(failed["exit_code"], 124)
            self.assertEqual(read_json(self.root / OBJECTIVE_MARKER)["exit_code"], 124)
            # An interrupted child may leave an old success or partial marker.
            # It cannot provide a current deferral, and must not be borrowed.
            atomic_write_json(self.root / OBJECTIVE_MARKER, {
                "stage": "objective", "exit_code": 0, "attention_view_deferred": True,
                "attention_report_hash": "a" * 64,
                "started_at": (NOW - timedelta(days=1)).isoformat(),
                "completed_at": (NOW - timedelta(days=1)).isoformat()})
            final = refresh._progress_step(progress, final_spec, refresh.MARKET_SNAPSHOT_REUSE)
            decision = refresh._progress_step(progress, decision_spec, refresh.MARKET_SNAPSHOT_REUSE)

        self.assertEqual([c.args[0] for c in spawned.call_args_list],
                         ["research_opportunity_objective", "research_backlog_view", "daily_decision"])
        for call in spawned.call_args_list[1:]:
            self.assertIsNone(call.kwargs.get("attention_report_hash"))
            self.assertFalse(call.kwargs.get("defer_attention_view", False))
        self.assertEqual(final["exit_code"], 0)
        self.assertEqual(decision["exit_code"], 0)
        saved = read_json(self.root / refresh.PROGRESS_REL)
        self.assertEqual([s["exit_code"] for s in saved["steps"]], [124, 0, 0])
        self.assertIsNone(saved["running_stage"])
        self.assertEqual(saved["steps"][0]["result_code"], "child_timeout_240_seconds")

    def valid_fixture(self):
        fixture = coordinated_fixtures.CoordinatedAttentionParentTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        return fixture

    def test_successful_deferral_still_rejects_missing_old_or_tampered_proof(self):
        fixture = self.valid_fixture()
        for fault in ("missing", "old", "tampered"):
            with self.subTest(fault=fault):
                progress = fixture.restore()
                if fault == "missing":
                    fixture.objective_marker_path.unlink()
                else:
                    marker = copy.deepcopy(fixture.objective_marker)
                    if fault == "old":
                        marker["started_at"] = (datetime.fromisoformat(fixture.objective["started_at"])
                                                - timedelta(days=1)).isoformat()
                    else:
                        marker["attention_report_hash"] = "b" * 64
                    atomic_write_json(fixture.objective_marker_path, marker)
                with patch.object(refresh, "ROOT", fixture.root):
                    with self.assertRaisesRegex(ValueError, "deferral_unverified"):
                        refresh._attention_deferral(progress)

    def test_failed_final_view_after_successful_deferral_still_prevents_decision(self):
        fixture = self.valid_fixture()
        progress = copy.deepcopy(fixture.progress)
        progress["steps"][-1]["exit_code"] = 124
        with patch.object(refresh, "ROOT", fixture.root), \
                patch.object(refresh, "now_et", return_value=fixture.current), \
                patch.object(refresh, "run_step") as spawned:
            result = refresh._progress_step(progress,
                ("daily_decision", "create_daily_decision_and_brief.py", False),
                refresh.MARKET_SNAPSHOT_REUSE)
        spawned.assert_not_called()
        self.assertEqual(result["exit_code"], 1)
        self.assertEqual(result["result_code"], "coordinated_attention_view_unfulfilled")


class AdvisoryPublicationBudgetTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def passed(self, spec):
        return {"name": spec[0], "script": spec[1], "allowed_to_fail": spec[2],
                "started_at": NOW.isoformat(), "completed_at": NOW.isoformat(),
                "exit_code": 0, "outcome": "passed", "duration_seconds": 0,
                "result_code": "child_completed"}

    def run_one(self, spec, remaining, *, specs=None):
        progress = {"started_at": NOW.isoformat(), "steps": []}
        with patch.object(refresh, "ROOT", self.root), \
                patch.object(refresh, "STEP_SPECS", refresh.STEP_SPECS if specs is None else specs), \
                patch.object(refresh, "iso_now", return_value=NOW.isoformat()), \
                patch.object(refresh.time, "monotonic", return_value=100.0), \
                patch.object(refresh, "run_step", return_value=self.passed(spec)) as spawned:
            result = refresh._progress_step(progress, spec, refresh.MARKET_SNAPSHOT_REUSE,
                deadline=None if remaining is None else 100.0 + remaining)
        return result, spawned, read_json(self.root / refresh.PROGRESS_REL)

    def test_each_predecision_advisory_needs_full_child_plus_publication_and_tail(self):
        before = refresh.STEP_SPECS[:next(i for i, s in enumerate(refresh.STEP_SPECS)
                                        if s[0] == "daily_decision")]
        candidates = [s for s in before if s[0] in refresh.ADVISORY_STEPS and s[2]]
        self.assertTrue(candidates)
        for spec in candidates:
            allowance = (refresh.MARKET_DISCOVERY_TIMEOUT_SECONDS if spec[0] == "market_discovery"
                else refresh.SWING_CANDIDATE_HISTORY_TIMEOUT_SECONDS if spec[0] == "swing_candidate_history"
                else refresh.DEFAULT_CHILD_TIMEOUT_SECONDS)
            total = allowance + refresh.DAILY_DECISION_TIMEOUT_SECONDS + refresh.CAPITAL_REQUIRED_TAIL_RESERVE_SECONDS
            with self.subTest(stage=spec[0]):
                result, child, saved = self.run_one(spec, total - .001)
                child.assert_not_called()
                self.assertEqual(result["exit_code"], 124)
                self.assertEqual(result["outcome"], "not_run_insufficient_complete_stage_budget")
                self.assertEqual(result["result_code"], "advisory_complete_stage_budget_unavailable")
                self.assertEqual(saved["steps"][-1]["exit_code"], 124)
                self.assertIsNone(saved["running_stage"])

    def test_exact_budget_boundary_admits_full_child(self):
        spec = next(s for s in refresh.STEP_SPECS if s[0] == "market_discovery")
        total = (refresh.MARKET_DISCOVERY_TIMEOUT_SECONDS + refresh.DAILY_DECISION_TIMEOUT_SECONDS
                 + refresh.CAPITAL_REQUIRED_TAIL_RESERVE_SECONDS)
        result, child, _ = self.run_one(spec, total)
        child.assert_called_once()
        self.assertGreaterEqual(child.call_args.kwargs["maximum_child_seconds"],
                                refresh.MARKET_DISCOVERY_TIMEOUT_SECONDS)
        self.assertEqual(result["exit_code"], 0)

    def test_required_and_nonadvisory_soft_stages_are_not_quietly_skipped(self):
        for name in ("market_scoring", "official_evidence", "research_backlog"):
            spec = next(s for s in refresh.STEP_SPECS if s[0] == name)
            self.assertNotIn(name, refresh.ADVISORY_STEPS)
            with self.subTest(stage=name):
                result, child, _ = self.run_one(spec, 100)
                child.assert_called_once()
                self.assertEqual(child.call_args.kwargs["maximum_child_seconds"], 100)
                self.assertEqual(result["exit_code"], 0)

    def test_offline_without_deadline_keeps_existing_behavior(self):
        spec = next(s for s in refresh.STEP_SPECS if s[0] == "research_opportunity_objective")
        result, child, _ = self.run_one(spec, None)
        child.assert_called_once()
        self.assertIsNone(child.call_args.kwargs["maximum_child_seconds"])
        self.assertIsNone(child.call_args.kwargs["refresh_public"])
        self.assertEqual(child.call_args.kwargs["market_snapshot_mode"], refresh.MARKET_SNAPSHOT_REUSE)
        self.assertEqual(result["exit_code"], 0)

    def test_a_stage_marked_required_is_not_skipped_merely_for_its_advisory_name(self):
        original = next(s for s in refresh.STEP_SPECS if s[0] == "market_discovery")
        required = (original[0], original[1], False)
        specs = [required if s[0] == required[0] else s for s in refresh.STEP_SPECS]
        result, child, _ = self.run_one(required, 100, specs=specs)
        child.assert_called_once()
        self.assertEqual(result["exit_code"], 0)

    def test_advisory_after_decision_does_not_acquire_a_predecision_reserve(self):
        spec = next(s for s in refresh.STEP_SPECS if s[0] == "market_discovery")
        reordered = [("daily_decision", "decision.py", False), spec]
        result, child, _ = self.run_one(spec, 1, specs=reordered)
        child.assert_called_once()
        self.assertEqual(child.call_args.kwargs["maximum_child_seconds"], 1)
        self.assertEqual(result["exit_code"], 0)

    def test_existing_capital_escalation_tail_reserve_is_unchanged(self):
        spec = next(s for s in refresh.STEP_SPECS if s[0] == "capital_deployment_escalation")
        total = refresh.CAPITAL_ESCALATION_TIMEOUT_SECONDS + refresh.CAPITAL_REQUIRED_TAIL_RESERVE_SECONDS
        result, child, _ = self.run_one(spec, total - .001)
        child.assert_not_called()
        self.assertEqual(result["exit_code"], 124)
        self.assertEqual(result["result_code"], "advisory_complete_stage_budget_unavailable")
        result, child, _ = self.run_one(spec, total)
        child.assert_called_once()
        self.assertEqual(result["exit_code"], 0)


if __name__ == "__main__":
    unittest.main()
