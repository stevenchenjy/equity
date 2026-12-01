"""The receiver may recognize fresh evidence; it owns no scheduler or send path."""
import unittest

from _support import SCRIPT_DIR  # noqa: F401
from datetime import datetime


class HeartbeatTests(unittest.TestCase):
    def test_supervised_validation_uses_remaining_budget_and_polls_stay_short(self):
        import json
        from pathlib import Path
        import subprocess
        import tempfile
        from unittest.mock import patch
        import run_runtime_scheduler as supervisor
        import runtime_heartbeat as hb

        invoked = "2026-11-30T21:46:42-05:00"
        # The installed full workflow verifier took about 24 seconds on this host.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            packet = root / hb.HEARTBEAT
            packet.parent.mkdir(parents=True)
            def validate(command, *, timeout, **kwargs):
                if timeout < 24:
                    raise subprocess.TimeoutExpired(command, timeout)
                packet.write_text('{"completed":true}')

            with (patch.object(supervisor, "PRODUCTION_RUNTIME_ROOT", root),
                  patch.object(hb.subprocess, "run", side_effect=validate) as run):
                for remaining, started, code, allowed in (
                    (500, invoked, 0, 60), (30, invoked, 0, 30),
                    (17, invoked, 0, 17), (3, None, None, 3), (500, invoked, 1, 12),
                    (0, invoked, 0, None),
                ):
                    with self.subTest(remaining=remaining, started=started, code=code):
                        packet.write_text('{"stale_success":true}')
                        run.reset_mock()
                        hb.record_bounded(root, timeout=remaining, executing="c"*40,
                                          invoked_at=started, exit_code=code)
                        actual = json.loads(packet.read_bytes())
                        if allowed is None:
                            run.assert_not_called()
                        else:
                            self.assertEqual(run.call_args.kwargs["timeout"], allowed)
                        if allowed is not None and allowed >= 24:
                            self.assertTrue(actual["completed"])
                        else:
                            self.assertEqual(actual["status"], "evidence_unverified")
                            self.assertNotIn("worker", actual)
                            self.assertNotIn("stale_success", actual)

    def test_receiver_rejects_a_missing_heartbeat_after_an_outage(self):
        from runtime_heartbeat import handoff
        now = datetime.fromisoformat("2026-11-30T10:30:00-05:00")
        verdict = handoff({}, current=now, expected_release="c"*40, fallback_since=now,
                          reconciled_generation=None)
        self.assertFalse(verdict["handoff_ready"])

    def test_verified_worker_analyst_and_generation_are_independently_bound(self):
        import json
        from datetime import timedelta
        from unittest.mock import patch
        import runtime_heartbeat as hb
        from account_access import capture_version
        from create_daily_decision_and_brief import publish_decision_artifacts
        from daily_common import atomic_write_json
        from decision_publication import DECISION
        from email_brief import render_email
        from test_short_assessment import ShortAssessmentTests
        from workflow_integrity import apply_workflow_integrity

        name = "test_real_priority_admission_and_typed_publication_complete_without_validation_mocks"
        case = ShortAssessmentTests(name)
        self.addCleanup(case.doCleanups)
        case.setUp()
        getattr(case, name)()
        root = case.root
        current = case.moment("09:35")
        decision = json.loads((root / DECISION).read_bytes())
        decision["account_input_version"] = capture_version(root)
        session = hb.latest_published_market_session(current).isoformat()
        decision["market_gate"]["expected_market_session"] = session
        apply_workflow_integrity(decision, root=root, current=case.moment("09:33"))
        _subject, text, html = render_email(decision)
        generation = publish_decision_artifacts(root, decision, "Representative report", text, html,
                                                {"cycle_date": decision["cycle_date"]})
        atomic_write_json(root / hb.REFRESH, {"outcome": "passed", "decision_created": True,
                          "hard_failures": [], "soft_failures": [], "account_publication_current": True,
                          "email_attempted": False, "started_at": case.moment("09:30").isoformat(),
                          "completed_at": case.moment("09:34").isoformat(), "expected_market_session": session})
        revision, receipt = "d"*40, "e"*64
        with (patch.object(hb, "selected", return_value={"revision": revision, "receipt": receipt}),
              patch.object(hb, "git", return_value=revision.encode())):
            hb.record(root, executing=revision, current=current, invoked_at=case.moment("09:29"), exit_code=0)
            packet = json.loads((root / hb.HEARTBEAT).read_bytes())
            self.assertEqual(packet["revision"], revision, packet)
            self.assertEqual(packet["worker"]["generation"], generation)
            self.assertEqual(packet["worker"]["completed_at"], case.moment("09:34").isoformat())
            self.assertEqual(packet["work"]["latest_verified_short_analyst_at"], current.isoformat())
            self.assertEqual(packet["work"]["short_slots_today"]["09:30"], "completed")
            self.assertEqual(packet["open_incidents"], 0)
            for private in ("cash", "shares", "ticker", "account_input_version", "receipt_path"):
                self.assertNotIn(private, json.dumps(packet))
            def assess(value=packet, now=current, since=case.moment("09:29"), target=revision, reconciled=generation):
                return hb.handoff(value, current=now, expected_release=target, fallback_since=since,
                                  reconciled_generation=reconciled)
            verdict = assess()
            self.assertTrue(verdict["handoff_ready"], verdict)
            self.assertFalse(verdict["notification_authorized"])
            self.assertFalse(verdict["execution_authorized"])
            self.assertFalse(assess(now=current + timedelta(minutes=31))["handoff_ready"])
            self.assertFalse(assess(now=current - timedelta(minutes=1))["handoff_ready"])
            self.assertFalse(assess(target="f"*40)["handoff_ready"])
            self.assertFalse(assess(since=case.moment("09:32"))["handoff_ready"])
            self.assertFalse(assess(reconciled=None)["handoff_ready"])
            self.assertFalse(assess({**packet, "open_incidents": 1})["handoff_ready"])
            self.assertFalse(assess({**packet, "work": {**packet["work"],
                                                       "latest_verified_short_analyst_at": None}})["handoff_ready"])
            self.assertFalse(assess({**packet, "work": {**packet["work"], "short_slots_today": {},
                                                       "latest_verified_short_analyst_at": None}})["handoff_ready"])
            preopen = case.moment("08:50")
            earlier = {**packet, "observed_at": preopen.isoformat(), "work": {
                **packet["work"], "short_slots_today": hb.short_schedule(preopen), "latest_verified_short_analyst_at": None},
                "worker": {**packet["worker"], "started_at": case.moment("08:30").isoformat(),
                           "completed_at": case.moment("08:45").isoformat()}}
            self.assertTrue(assess(earlier, now=preopen, since=case.moment("08:25"))["handoff_ready"])
            # An extra private field in a predecessor cannot be copied into a new public projection.
            packet["worker"]["private_holdings"] = "should-never-leave-the-host"
            atomic_write_json(root / hb.HEARTBEAT, packet)
            hb.record(root, executing=revision, current=current + timedelta(seconds=10))
            later = json.loads((root / hb.HEARTBEAT).read_bytes())
            self.assertNotIn("should-never-leave", json.dumps(later))
            self.assertEqual(later["worker"]["completed_at"], packet["worker"]["completed_at"])
            # A changed record after publication cannot be masked by further successful host polls.
            (root / "05_risk_and_positions/current_account_state.local.json").write_text('{"cash":999}')
            hb.record(root, executing=revision, current=current + timedelta(seconds=20))
            self.assertFalse(assess(json.loads((root / hb.HEARTBEAT).read_bytes()))["handoff_ready"])
            hb.record(root, executing=revision, current=current, invoked_at=case.moment("09:29"), exit_code=124)
            failed = json.loads((root / hb.HEARTBEAT).read_bytes())
            self.assertEqual(failed["worker"]["status"], "failed")
            self.assertFalse(assess(failed)["handoff_ready"])
            hb.record(root, executing="f"*40, current=current)
            self.assertFalse(assess(json.loads((root / hb.HEARTBEAT).read_bytes()))["handoff_ready"])
