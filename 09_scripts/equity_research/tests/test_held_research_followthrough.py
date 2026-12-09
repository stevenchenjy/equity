import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from _support import SCRIPT_DIR
from delivery_assessments import STORE_REL
from held_research_followthrough import build


class HeldReviewTests(unittest.TestCase):
    def test_review_due_when_elapsed_and_position_changes_remain_visible(self):
        clock = datetime(2026, 10, 8, 14, tzinfo=timezone.utc)
        position = dict(ticker='XYZ', recorded_shares=2)
        decision = {'held_positions':[{'ticker':'XYZ','asset_role':'active_stock'},
                                      {'ticker':'SPY','asset_role':'core_allocation'}],
                    'held_position_risk':{'holdings':[position, {'ticker':'SPY','recorded_shares':1}]}}
        record = dict(reviewed_at=clock.isoformat(), next_review_at=(clock+timedelta(hours=1)).isoformat(),
            record_sha256='abc', entries=[dict(ticker='XYZ',sources=[],next_step='Check the original cash statement.',
            held_research=dict(recorded_shares='2', valuation_input='Cash attributable to common shares',
                               falsifier='Runoff cash outlays exceed the estimate.'))])
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / STORE_REL).parent.mkdir(parents=True)
            (root / STORE_REL).touch()
            with patch('delivery_assessments._priority_store', return_value={'records':[record]}):
                def result(at):
                    rows = build(decision, root=root, current=at)['rows']
                    self.assertEqual([v['ticker'] for v in rows], ['XYZ'])
                    return rows[0]['status']
                self.assertEqual(result(clock), 'reviewed')
                self.assertEqual(result(clock+timedelta(hours=1)), 'review_due')
                position['recorded_shares'] = 1
                self.assertEqual(result(clock), 'inventory_changed')
                record['entries'][0]['held_research']['falsifier'] = ''
                self.assertEqual(result(clock), 'unverified')
