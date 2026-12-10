"""Real scheduler state transitions with child/network calls isolated."""
import copy
import io
import plistlib
import tempfile
import unittest
from contextlib import ExitStack, redirect_stdout
from datetime import datetime
from pathlib import Path
from unittest.mock import patch
from _support import SCRIPT_DIR  # noqa: F401
from daily_common import ET
import run_daily_refresh_scheduler as scheduler
import run_runtime_scheduler as runtime


class OwnerRefreshWindowsTests(unittest.TestCase):
    def run_at(self, state, clock, *, success=True, completion_clock=True, day='2026-09-29'):
        now = datetime.fromisoformat(f'{day}T{clock}').replace(tzinfo=ET)
        market_day = scheduler.latest_published_market_session(now).isoformat()
        handoff = {'cycle_date': day, 'expected_market_session': market_day,
                   'started_at': now.isoformat(), 'outcome': 'passed' if success else 'failed',
                   'steps': [{'name': 'market_refresh', 'exit_code': 0 if success else 1}]}
        if completion_clock:
            handoff['completed_at'] = now.isoformat()
        # Source admission is an independent boundary, not a scheduler flag.
        # Retain this synthetic proof only after the isolated child succeeds.
        def refresh(snapshot_mode, *, refresh_public=False):
            if success:
                self.market_receipt = {'expected_market_session': market_day,
                    'observed_at': now.isoformat()}
            return scheduler.subprocess.CompletedProcess([], 0 if success else 1)

        def admission(root, *, current, not_before=None):
            proof = getattr(self, 'market_receipt', None)
            return proof if proof and (not_before is None or proof['observed_at'] >= not_before) else None

        with ExitStack() as stack:
            for name, value in [('now_et', now), ('iso_now', now.isoformat()), ('cycle_date', day),
                                ('load_active_state', {'operational_from': '2026-08-01'}),
                                ('load_inhibit', {'active': False})]:
                stack.enter_context(patch.object(scheduler, name, return_value=value))
            stack.enter_context(patch.object(scheduler, 'read_json', side_effect=lambda p, d: handoff if p == scheduler.DAILY_REFRESH_STATE_PATH else state))
            stack.enter_context(patch.object(scheduler, 'atomic_write_json'))
            stack.enter_context(patch.object(scheduler, 'publish_automation_alert'))
            stack.enter_context(patch.object(scheduler, 'clear_automation_alert'))
            stack.enter_context(patch('news_schedule.run_due_news_checks', return_value={}))
            stack.enter_context(patch('market_admission.current_admission', side_effect=admission))
            stack.enter_context(patch.object(scheduler.sys, 'argv', ['refresh']))
            run = stack.enter_context(patch.object(scheduler, '_run_refresh_pipeline', side_effect=refresh))
            stack.enter_context(patch.object(scheduler.subprocess, 'Popen',
                side_effect=AssertionError('scheduler fixture must not spawn a real refresh')))
            with redirect_stdout(io.StringIO()):
                scheduler.main()
        return run

    def test_morning_success_preserves_independent_afternoon_refresh(self):
        state = {'dates': {}}
        morning = self.run_at(state, '08:02')
        self.assertEqual(morning.call_count, 1)
        self.assertEqual(morning.call_args.args[0], 'fetch')
        self.assertTrue(morning.call_args.kwargs['refresh_public'])
        day = state['dates']['2026-09-29']
        self.assertNotIn('13:30', day['refresh_slots_completed'])
        self.assertEqual(self.run_at(state, '08:45').call_count, 0)
        afternoon = self.run_at(state, '13:35')
        self.assertEqual(afternoon.call_count, 1)
        self.assertEqual(afternoon.call_args.args[0], 'reuse_validated_snapshot')
        self.assertIn('14:00', day['refresh_slots_completed'])
        self.assertEqual(self.run_at(state, '14:10').call_count, 0)

    def test_afternoon_calendar_wakes_reach_normal_scheduler_and_preserve_expiry(self):
        day = '2026-12-09'
        completed_morning = list(scheduler.EOD_PUBLICATION_RETRY_SLOTS)
        template = scheduler.ROOT / '07_automation/scheduler/com.steven.equity_research.dailyrefresh.plist.template'
        calendar = plistlib.loads(template.read_bytes())['StartCalendarInterval']
        wakes = [f"{row['Hour']:02}:{row['Minute']:02}" for row in calendar]
        self.assertEqual(wakes, ['13:30', '14:25'])

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()

            def wake(state, clock, *, success=True):
                now = datetime.fromisoformat(f'{day}T{clock}').replace(tzinfo=ET)
                if runtime._defer_normal_refresh(root, current=now, phase='before_runtime_lock'):
                    return 0
                return self.run_at(state, clock, success=success, day=day).call_count

            # The old fifteen-minute cadence could miss every eligible instant.
            old = {'dates': {day: {'refresh_slots_completed': completed_morning.copy()}}}
            for clock in ('13:37', '13:52', '14:07', '14:22', '14:37'):
                self.assertEqual(wake(old, clock), 0)
            self.assertEqual(old['dates'][day]['refresh_slots_missed'], ['13:30', '14:00'])

            for primary_passes in (True, False):
                with self.subTest(primary_passes=primary_passes):
                    state = {'dates': {day: {'refresh_slots_completed': completed_morning.copy()}}}
                    self.assertEqual(wake(state, wakes[0], success=primary_passes), 1)
                    self.assertEqual(wake(state, '14:00'), 0)
                    self.assertEqual(wake(state, wakes[1]), 0 if primary_passes else 1)
                    self.assertEqual(wake(state, '14:30'), 0)
                    self.assertTrue(state['dates'][day]['refresh_fully_passed'])
                    self.assertNotIn('refresh_slots_missed', state['dates'][day])

    def test_incomplete_success_receipt_keeps_recovery_eligible(self):
        state = {'dates': {}}
        self.run_at(state, '08:02', completion_clock=False)
        self.assertFalse(state['dates']['2026-09-29']['refresh_fully_passed'])

    def test_missing_morning_data_gets_bounded_retry_then_afternoon_recovery(self):
        state = {'dates': {}}
        self.run_at(state, '08:02', success=False)
        self.assertEqual(self.run_at(state, '08:15', success=False).call_count, 0)
        retry = self.run_at(state, '08:35', success=False)
        self.assertEqual(retry.call_args.args[0], 'fetch')
        afternoon = self.run_at(state, '13:35')
        self.assertEqual(afternoon.call_count, 1)
        self.assertEqual(afternoon.call_args.args[0], 'fetch')
        self.assertFalse(state['dates']['2026-09-29'].get('decision_completed', False))

    def test_evening_wake_archives_missed_slots_without_late_catchup_fetch(self):
        state = {'dates': {}}
        self.assertEqual(self.run_at(state, '20:00').call_count, 0)
        self.assertEqual(set(state['dates']['2026-09-29']['refresh_slots_missed']), set(scheduler.WEEKDAY_SLOTS))

    def test_stale_same_cycle_handoff_does_not_establish_market_ready(self):
        now = datetime.fromisoformat('2026-09-29T13:30:00-04:00')
        state = {'cycle_date': '2026-09-29', 'expected_market_session': '2026-09-28',
                 'started_at': '2026-09-29T08:00:00-04:00',
                 'steps': [{'name': 'market_refresh', 'exit_code': 0}]}
        self.assertFalse(scheduler._market_step_passed(state, expected_cycle_date='2026-09-29',
            expected_market_session='2026-09-28', not_before=now.isoformat()))


if __name__ == '__main__':
    unittest.main()
