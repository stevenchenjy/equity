import csv
import io
import json
import subprocess
from contextlib import contextmanager
from types import SimpleNamespace
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import Mock, patch
from datetime import date, datetime
from _support import SCRIPT_DIR  # noqa: F401
from account_feedback_store import ET, Store, FeedbackError, ACCOUNT, POSITIONS, ORDERS, LEDGER, CONFIRMED, RECONCILED, PENDING, MARKET, MANUAL, encoded, rows, version, read, sha
from chase_statement import ACTIVITY_LEDGER, COLUMNS, SOURCE_DIR, STATEMENT_INDEX
from tactical_review import review_open_orders


@contextmanager
def mock_refresh_child(**options):
    # Only the feedback worker's launch is simulated. Publication still resolves its real Git revision.
    child = Mock(**options)
    local = SimpleNamespace(run=child, STDOUT=subprocess.STDOUT, TimeoutExpired=subprocess.TimeoutExpired)
    with patch('account_feedback_store.subprocess', local):
        yield child


class FeedbackTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.store=Store(self.root,self.root/'runtime.lock',refresh=False,intake_quiet_seconds=0)
        self.put(ACCOUNT,dict(account_total_value=1200,prior_account_value=1200,new_external_cash=0,cash_available=1000,cash_reserved=0,
            investment_horizon_years=5,cash_needed_within_three_years='no',core_allocation_target_pct=50,active_stock_target_pct=30,
            active_stock_hard_cap_pct=40,cash_target_pct=20,single_stock_default_cap_pct=10,single_stock_hard_cap_pct=20,
            last_updated='2026-09-29T15:00:00-04:00',cash_basis='owner_recorded'))
        self.put(POSITIONS,'ticker,entry_date,entry_price,position_pct,shares_optional,thesis,horizon_class,planned_review_date,invalidation_rule\nABC,2026-09-01,100,20,2,Test,long_horizon,2026-10-01,Test\n')
        self.put(ORDERS,dict(schema_version='phase5r_open_orders_v1',as_of='2026-09-29T15:00:00-04:00',complete=True,orders=[]))
        self.put(MARKET,'ticker,last_price,data_quality_label,market_session_date\nABC,100,ok,2026-09-29\nXYZ,50,ok,2026-09-29\n')

    def put(self,rel,value):
        p=self.root/rel; p.parent.mkdir(parents=True,exist_ok=True)
        p.write_bytes(value.encode() if isinstance(value,str) else encoded(value))

    def payload(self,**changes):
        f=dict(ticker='ABC',side='buy',status='filled',shares='1',amount='100',amount_mode='price',fee_status='known',fees='0',
               date='2026-09-29',time='14:00',notes='',order_type='LIMIT',order_price='',stop_price='',time_in_force='DAY',remaining='',
               linked_order='',prior_partial=False,cash='',holdings=[],inventory_complete=False,not_in_account=True,
               account_observed=False,no_open_orders=False,terminal_confirmed=False,partial_recorded=False)
        f.update(changes)
        return dict(request_id=str(uuid.uuid4()),feedback=f,account_version=version(self.root),snapshot_id=None,plan=None)

    def submit(self,p):
        preview=self.store.preview(p)
        p['preview_hash']=preview['preview_hash']
        return self.store.submit(p)

    def simple_payload(self, **changes):
        p=self.payload(time='')
        for key in ('amount_mode','fee_status','fees','time'):
            p['feedback'].pop(key)
        p['feedback'].update(entry_mode='simple', **changes)
        return p

    def test_compact_fill_uses_owner_zero_fee_price_and_date_only_contract(self):
        p=self.simple_payload(amount='123.45')
        r=self.submit(p)
        self.assertEqual(r['stage'],'applied')
        self.assertEqual(r['event_time_precision'],'date_only')
        self.assertEqual((r['feedback']['amount_mode'],r['feedback']['fee_status'],r['feedback']['fees'],r['feedback']['time']),('price','known','0',''))
        self.assertEqual(r['changes']['cash_after'],876.55)
        self.assertEqual(rows((self.root/LEDGER).read_bytes())[0]['fees'],'0')
        self.assertEqual(self.store.submit(p),r)
        self.assertEqual(len(rows((self.root/LEDGER).read_bytes())),1)

    def test_chase_statement_blocks_replay_and_allows_later_fill(self):
        self.put(STATEMENT_INDEX, {'schema': 'chase_activity_windows_v1', 'windows': [
            {'account_as_of': '2026-09-29T15:00:00-04:00'},
            {'account_as_of': '2026-09-27T15:00:00-04:00'},
        ]})
        before = {path: read(self.root, path) for path in (ACCOUNT, POSITIONS, ORDERS)}
        for date, time in [('2026-09-28', '14:00'), ('2026-09-29', ''), ('2026-09-29', '15:00')]:
            with self.subTest(date=date, time=time):
                pending = self.submit(self.payload(date=date, time=time))
                self.assertEqual(pending['stage'], 'pending')
                self.assertIn('accepted Chase statement', pending['missing'][0])
        self.assertEqual(before, {path: read(self.root, path) for path in before})
        self.assertFalse((self.root / LEDGER).exists())

        same_day_later = self.store.preview(self.payload(date='2026-09-29', time='15:01'))
        self.assertEqual(same_day_later['missing'], [])
        applied = self.submit(self.payload(date='2026-09-30', time='', side='sell'))
        self.assertEqual(applied['stage'], 'applied')
        self.assertEqual(applied['changes']['shares_after'], 1)
        self.assertEqual(applied['changes']['cash_after'], 1100)

    def chase_snapshot_with_working_limit(self, pending, **working_changes):
        self.put(MANUAL, {})
        self.put(POSITIONS, 'ticker,entry_date,entry_price,position_pct,shares_optional,thesis,horizon_class,'
                 'planned_review_date,invalidation_rule,notes\nABC,2026-09-01,100,20,2,Test,long_horizon,2026-10-01,Test,\n')
        data = io.StringIO()
        writer = csv.writer(data)
        writer.writerow(COLUMNS)
        writer.writerow((1, '2026-09-30', 'Sell', 'ABC', 'ABC ROME: ACTUAL123', '2026-10-01',
                         'Pending', '100.00', '-1', '99.99'))
        writer.writerow((2, '2026-09-29', 'Buy', 'ABC', 'ABC', '2026-09-30', '', '100.00', '2', '-200.00'))
        activity_sha = sha(data.getvalue().encode())
        self.put(f'{SOURCE_DIR}/{activity_sha}.csv', data.getvalue())
        working = dict(broker_order_number='KNOWN123', ticker='ABC', side='Sell', broker_status='Open',
                       order_type='Limit', time_in_force='GTD', expiration_date='2027-03-29',
                       order_time_displayed_et='2026-09-30T15:32:00-04:00', order_time_precision='minute',
                       quantity='1', remaining_quantity='1', limit_price_usd='120.00')
        working.update(working_changes)
        visible_number = working['broker_order_number'] if working.get('replaces_order_sha256') else 'KNOWN123'
        chase = {
            'account': 'Chase Self-Directed example', 'currency': 'USD',
            'source': {'positions_and_balances_reported_asof_et': '2026-09-30T20:05:00-04:00',
                       'order_status_reported_asof_et': '2026-09-30T20:03:33-04:00'},
            'order_status': {'filters': 'All orders', 'rows_visible': 2, 'working_orders_visible': 1,
                             'visible_orders': [{'order_number': visible_number, 'ticker': 'ABC', 'broker_status': 'Open'},
                                                {'order_number': 'FILLED123', 'ticker': 'ABC', 'broker_status': 'Executed'}],
                             'working_orders': [working]},
            'transactions': {'sha256': activity_sha, 'broker_reported_and_captured_row_count': 2,
                             'first_displayed_trade_date_et': '2026-09-29', 'last_displayed_trade_date_et': '2026-09-30',
                             'types': {'Buy': 1, 'Sell': 1}},
            'read_only_reconciliation': {'approved_snapshot': {'sha256': sha(read(self.root, MANUAL))},
                                         'approved_positions': {'sha256': sha(read(self.root, POSITIONS))},
                                         'approved_observation_at_et': '2026-09-29T15:00:00-04:00'},
            'positions': [{'ticker': 'ABC', 'quantity_shares': '1', 'displayed_unit_price_usd': '100.00',
                           'market_value_usd': '100.00', 'cost_usd': '107.00'}],
            'balances_usd': {'cash_and_sweep_funds': '1099.99', 'cash_available_to_trade': '1099.99',
                             'cash_available_to_withdraw': '1000.00', 'unsettled_trades_proceeds': '99.99',
                             'positions_market_value_excluding_cash_and_sweep': '100.00', 'account_value': '1199.99'}
        }
        observation = {'schema': 'private_brokerage_observation_v1', 'accounts': {'chase': chase}}
        observation_sha = sha(encoded(observation))
        self.put(f'{SOURCE_DIR}/{observation_sha}.json', observation)
        payload = self.payload(status='account', date='2026-09-30', time='', account_observed=True,
                               cash='1099.99', inventory_complete=True, no_open_orders=False,
                               orders_match=True, observed_order_ids=['chase-' + visible_number],
                               holdings=[{'ticker': 'ABC', 'shares': '1', 'entry_price': '107.00'}],
                               chase_observation_sha256=observation_sha)
        payload.update(record_id=pending['id'], revision=pending['revision'])
        return payload

    def test_statement_reconciles_pending_sale_and_retains_observed_dated_working_limit(self):
        history = {'order_id': 'historic', 'ticker': 'XYZ', 'side': 'sell', 'status': 'filled', 'remaining_quantity': 0}
        self.put(ORDERS, {'schema_version': 'phase5r_open_orders_v1', 'orders': [history],
                          'protection_note': 'Zero active orders observed at stated time.'})
        pending = self.submit(self.payload(side='sell', date='2026-09-30', time='', fee_status='unknown'))
        payload = self.chase_snapshot_with_working_limit(pending)
        accepted = self.submit(payload)
        self.assertEqual((accepted['revision'], accepted['stage']), (2, 'applied'))
        self.assertEqual((accepted['changes']['cash_after'], accepted['changes']['chase_statement']['account_value']),
                         (1099.99, '1199.99'))
        self.assertEqual(accepted['changes']['chase_statement']['reconciled_pending_sale'],
                         {'record_id': pending['id'], 'revision': 1, 'activity_display_row': '1'})
        position = rows(read(self.root, POSITIONS))[0]
        self.assertEqual((position['shares_optional'], position['entry_price']), ('1', '107.00'))
        orders = json.loads(read(self.root, ORDERS))
        self.assertEqual(orders['orders'][0], history)
        working = orders['orders'][1]
        self.assertEqual((working['order_id'], working['status'], working['remaining_quantity'], working['limit_price'],
                          working['time_in_force'], working['expiration_date']),
                         ('chase-KNOWN123', 'open', 1, 120.0, 'GTD', '2027-03-29'))
        self.assertEqual(orders['current_inventory_observation']['orders_shown'], [working])
        self.assertEqual(orders['as_of'], '2026-09-30T20:03:33-04:00')
        self.assertEqual(orders['protection_note'], 'Working sell limit orders were observed at the stated time. This observation '
                         'does not establish protective stop orders. Prior order outcomes require separate confirmation.')
        reviewed = review_open_orders(orders, datetime.fromisoformat('2026-09-30T20:06:00-04:00'),
                                      date(2026, 9, 30), [{'ticker': 'ABC', 'current_shares': '1'}])
        self.assertTrue(reviewed['broker_inventory_verified'])
        self.assertEqual(reviewed['active_tickers'], ['ABC'])
        self.assertEqual(reviewed['cash_reservation_usd'], 0.0)
        self.assertEqual(rows(read(self.root, ACTIVITY_LEDGER))[0]['amount_usd_displayed'], '99.99')
        self.assertFalse((self.root / LEDGER).exists())
        self.assertEqual(json.loads(read(self.root, PENDING))['records'], [])
        self.assertIn(pending, self.store.events(pending['id']))
        self.assertEqual(self.store.submit(payload), accepted)
        self.assertEqual(len(rows(read(self.root, ACTIVITY_LEDGER))), 2)

    def test_statement_refuses_conflicting_active_orders_or_an_unmatched_pending_sale(self):
        pending = self.submit(self.payload(side='sell', date='2026-09-30', time='', fee_status='unknown'))
        for change, reason in (({'expiration_date': '2026-09-29'}, 'working sell limit facts'),
                               ({'remaining_quantity': '2', 'quantity': '2'}, 'exceed reconciled holdings'),
                               ({'broker_order_number': 'UNSEEN'}, 'working sell limit facts')):
            with self.subTest(change=change), self.assertRaises(FeedbackError) as caught:
                self.store.preview(self.chase_snapshot_with_working_limit(pending, **change))
            self.assertIn(reason, caught.exception.details['reason'])

        unrelated = self.submit(self.payload(side='sell', date='2026-09-30', time='', amount='101.00', fee_status='unknown'))
        with self.assertRaises(FeedbackError) as caught:
            self.store.preview(self.chase_snapshot_with_working_limit(unrelated))
        self.assertIn('does not match exactly one', caught.exception.details['reason'])

        self.put(ORDERS, {'orders': [{'order_id': 'local-active', 'ticker': 'XYZ', 'status': 'open'}]})
        before = {path: read(self.root, path) for path in (ACCOUNT, POSITIONS, ORDERS, PENDING)}
        with self.assertRaisesRegex(FeedbackError, 'chase_statement_existing_order_unreconciled'):
            self.store.preview(self.chase_snapshot_with_working_limit(pending))
        self.assertEqual(before, {path: read(self.root, path) for path in before})

    def revised_chase_order_snapshot(self, **changes):
        pending = self.submit(self.payload(side='sell', date='2026-09-30', time='', fee_status='unknown'))
        predecessor = dict(order_id='chase-KNOWN123', broker_order_reference='KNOWN123', ticker='ABC',
                           side='sell', status='open', order_type='LIMIT', time_in_force='GTD',
                           quantity=2, remaining_quantity=2, limit_price=120.0, stop_price=None,
                           session_date='2026-09-29', expiration_date='2027-03-28',
                           submitted_at='2026-09-29T15:32:00-04:00', submitted_time_precision='approximate',
                           source='chase_statement_observation')
        self.put(ORDERS, {'schema_version': 'phase5r_open_orders_v1', 'orders': [predecessor]})
        revision = dict(broker_order_number='KNOWN123-1', replaces_broker_order_number='KNOWN123',
                        replaces_order_sha256=sha(encoded(predecessor)))
        revision.update(changes)
        return predecessor, self.chase_snapshot_with_working_limit(pending, **revision)

    def test_chase_order_revision_replaces_only_exact_predecessor_and_preserves_history(self):
        predecessor, payload = self.revised_chase_order_snapshot()
        accepted = self.submit(payload)
        self.assertEqual(accepted['stage'], 'applied')
        orders = json.loads(read(self.root, ORDERS))
        self.assertEqual(len(orders['orders']), 1)
        successor = orders['orders'][0]
        self.assertEqual((successor['order_id'], successor['remaining_quantity'], successor['expiration_date']),
                         ('chase-KNOWN123-1', 1, '2027-03-29'))
        self.assertEqual(successor['prior_broker_order_observations'][-1]['order'], predecessor)
        self.assertEqual(successor['prior_broker_order_observations'][-1]['observation'],
                         accepted['changes']['chase_statement']['observation'])
        self.assertFalse((self.root / LEDGER).exists())
        reviewed = review_open_orders(orders, datetime.fromisoformat('2026-09-30T20:06:00-04:00'),
                                      date(2026, 9, 30), [{'ticker': 'ABC', 'current_shares': '1'}])
        self.assertEqual(reviewed['active_tickers'], ['ABC'])
        self.assertNotIn('sell_reservations_exceed_recorded_holdings', reviewed['global_blockers'])
        self.assertEqual(self.store.submit(payload), accepted)

    def test_chase_order_revision_cannot_release_unrelated_or_unbound_reservations(self):
        for mutation in ({'broker_order_number': 'OTHER-1'},
                         {'replaces_broker_order_number': 'OTHER'},
                         {'replaces_order_sha256': '0' * 64},
                         {'broker_order_number': 'KNOWN123-2'},
                         {'order_time_displayed_et': '2026-09-29T15:32:00-04:00'},
                         {'limit_price_usd': '121.00'},
                         {'replaces_broker_order_number': None}):
            with self.subTest(mutation=mutation):
                # Independent temporary stores keep the pending-record fixture isolated.
                self.setUp()
                predecessor, payload = self.revised_chase_order_snapshot(**mutation)
                before = {path: read(self.root, path) for path in (ACCOUNT, POSITIONS, ORDERS, PENDING)}
                with self.assertRaises(FeedbackError):
                    self.store.preview(payload)
                self.assertEqual(before, {path: read(self.root, path) for path in before})

    def total_payload(self, **changes):
        p=self.simple_payload(**changes)
        p['feedback']['entry_mode']='simple_total'
        p['feedback'].pop('order_type',None)
        return p

    def test_total_fill_buy_and_sell_keep_total_cash_without_inventing_order_type(self):
        buy=self.submit(self.total_payload(shares='2',amount='201'))
        self.assertEqual(buy['stage'],'applied')
        self.assertEqual(buy['changes']['cash_after'],799)
        self.assertEqual(buy['changes']['fill_price'],100.5)
        self.assertEqual(buy['feedback']['order_type'],'UNSPECIFIED')
        self.assertEqual(buy['feedback']['amount_mode'],'net')
        sell=self.submit(self.total_payload(side='sell',shares='4',amount='440'))
        self.assertEqual(sell['changes']['cash_after'],1239)
        self.assertEqual(sell['changes']['shares_after'],0)
        self.assertEqual(sell['changes']['fill_price'],110)
        self.assertEqual(rows((self.root/LEDGER).read_bytes())[-1]['order_type'],'UNSPECIFIED')
        self.assertEqual(len(rows((self.root/LEDGER).read_bytes())),2)

    def test_total_fill_partial_inherits_only_the_known_matching_order_type(self):
        order=self.submit(self.simple_payload(status='pending',shares='3',order_price='100'))
        p=self.total_payload(status='partial',shares='2',amount='199',remaining='1')
        result=self.submit(p)
        self.assertEqual(result['stage'],'applied')
        self.assertEqual(result['changes']['cash_after'],801)
        self.assertEqual(result['changes']['fill_price'],99.5)
        self.assertEqual(result['feedback']['order_type'],'LIMIT')
        self.assertEqual(result['feedback']['linked_order'],order['order_id'])
        self.assertEqual(json.loads((self.root/ORDERS).read_text())['orders'][0]['remaining_quantity'],1)
        self.assertEqual(self.store.submit(p),result)
        self.assertEqual(len(rows((self.root/LEDGER).read_bytes())),1)

    def test_amount_protocol_versions_cannot_silently_reinterpret_multi_share_fills(self):
        new=self.store.preview(self.total_payload(shares='2',amount='100'))
        old=self.store.preview(self.simple_payload(shares='2',amount='100'))
        self.assertEqual(new['changes']['cash_after'],900)
        self.assertEqual(old['changes']['cash_after'],800)
        p=self.total_payload(amount_mode='price')
        with self.assertRaisesRegex(FeedbackError,'simple_entry_contract_conflict'):self.store.preview(p)
        # Unknown is valid for a fill, never for an unexecuted order.
        with self.assertRaisesRegex(FeedbackError,'invalid_order_type'):
            self.store.preview(self.simple_payload(status='pending',order_type='UNSPECIFIED'))
        self.assertEqual(self.store.history(),[])

    def test_compact_contract_never_silently_reinterprets_legacy_money_or_time(self):
        for field,value in [('amount_mode','gross'),('amount_mode','net'),('fee_status','unknown'),('fees','1'),('time','14:00')]:
            with self.subTest(field=field,value=value):
                with self.assertRaisesRegex(FeedbackError,'simple_entry_contract_conflict'):
                    self.store.preview(self.simple_payload(**{field:value}))
        self.assertEqual(self.store.history(),[])
        self.assertFalse((self.root/LEDGER).exists())

    def test_compact_pending_date_has_no_fabricated_submission_time(self):
        r=self.submit(self.simple_payload(status='pending',shares='3',order_price='100'))
        self.assertEqual(r['stage'],'applied')
        order=json.loads((self.root/ORDERS).read_text())['orders'][0]
        self.assertIsNone(order['submitted_at'])
        self.assertEqual(order['submitted_time_precision'],'date_only')
        self.assertEqual(order['session_date'],'2026-09-29')
        self.assertEqual(order['status'],'open')
        self.assertEqual(json.loads((self.root/ACCOUNT).read_text())['cash_available'],1000)
        self.assertFalse((self.root/LEDGER).exists())
        # Shared order checks consume session_date and prices, not an invented time.
        from investment_plans import _order_scopes
        from zoneinfo import ZoneInfo
        current=datetime(2026,9,29,14,0,tzinfo=ZoneInfo('America/New_York'))
        issues,_,_=_order_scopes(json.loads((self.root/ORDERS).read_text()),{'ABC':2},current,local_authority=True,local_risk_zero=True)
        self.assertEqual(issues,[])

    def test_compact_partial_and_final_fill_resolve_unique_order_without_typing_id(self):
        pending=self.submit(self.simple_payload(status='pending',shares='3',order_price='100'))
        preview=self.store.preview(self.simple_payload(status='partial',shares='1',remaining='2'))
        self.assertEqual(preview['changes']['linked_order'],dict(ticker='ABC',side='buy',remaining_quantity=3,
            limit_price=100.0,stop_price=None,order_type='LIMIT',time_in_force='DAY',session_date='2026-09-29'))
        self.assertNotIn('order_id',preview['changes']['linked_order'])
        first=self.submit(self.simple_payload(status='partial',shares='1',remaining='2'))
        second=self.submit(self.simple_payload(status='partial',shares='1',remaining='1'))
        final=self.submit(self.simple_payload(status='filled',shares='1'))
        self.assertEqual([r['feedback']['linked_order'] for r in (first,second,final)],[pending['order_id']]*3)
        self.assertEqual(rows((self.root/POSITIONS).read_bytes())[0]['shares_optional'],'5')
        self.assertEqual(json.loads((self.root/ACCOUNT).read_text())['cash_available'],700)
        order=json.loads((self.root/ORDERS).read_text())['orders'][0]
        self.assertEqual((order['status'],order['remaining_quantity']),('filled',0))
        self.assertEqual(len(rows((self.root/LEDGER).read_bytes())),3)

    def test_compact_order_ambiguity_requires_choice_and_does_not_change_cash(self):
        first=self.submit(self.simple_payload(status='pending',shares='3',order_price='100'))
        second=self.submit(self.simple_payload(status='pending',shares='3',order_price='99'))
        before={p:(self.root/p).read_bytes() for p in (ACCOUNT,POSITIONS,ORDERS)}
        for status in ('partial','filled','cancelled'):
            with self.subTest(status=status):
                p=self.simple_payload(status=status,shares='1',remaining='2',terminal_confirmed=True)
                preview=self.store.preview(p)
                self.assertEqual(preview['missing'],['请选择对应挂单'])
                self.assertIsNone(preview['changes'])
        self.assertEqual(before,{p:(self.root/p).read_bytes() for p in before})
        r=self.submit(self.simple_payload(status='partial',shares='1',remaining='2',linked_order=second['order_id']))
        self.assertEqual(r['stage'],'applied')
        orders={r['order_id']:r for r in json.loads((self.root/ORDERS).read_text())['orders']}
        self.assertEqual(orders[first['order_id']]['remaining_quantity'],3)
        self.assertEqual(orders[second['order_id']]['remaining_quantity'],2)

    def test_compact_explicit_independent_fill_does_not_consume_matching_order(self):
        self.submit(self.simple_payload(status='pending',shares='3',order_price='100'))
        self.submit(self.simple_payload(status='pending',shares='3',order_price='99'))
        p=self.simple_payload(shares='1',order_link_mode='independent')
        preview=self.store.preview(p)
        self.assertEqual(preview['missing'],[])
        self.assertNotIn('linked_order',preview['changes'])
        result=self.submit(p)
        self.assertEqual(result['feedback']['linked_order'],'')
        orders=json.loads((self.root/ORDERS).read_text())['orders']
        self.assertEqual([o['remaining_quantity'] for o in orders],[3,3])
        self.assertEqual([o['status'] for o in orders],['open','open'])
        self.assertEqual(len(rows((self.root/LEDGER).read_bytes())),1)
        with self.assertRaisesRegex(FeedbackError,'invalid_order_link_mode'):
            self.store.preview(self.simple_payload(status='partial',shares='1',remaining='2',order_link_mode='independent'))

    def test_compact_does_not_auto_resolve_historical_reservation_or_wrong_side(self):
        pending=self.submit(self.simple_payload(status='pending',shares='3',order_price='100'))
        orders=json.loads((self.root/ORDERS).read_text())
        orders['orders'][0]['record_scope']='unresolved_historical_reservation'
        self.put(ORDERS,orders)
        partial=self.store.preview(self.simple_payload(status='partial',shares='1',remaining='2'))
        self.assertEqual(partial['missing'],['对应挂单'])
        # An explicit mismatched selection cannot cancel another side's order.
        with self.assertRaisesRegex(FeedbackError,'order_facts_conflict'):
            self.store.preview(self.simple_payload(status='cancelled',side='sell',linked_order=pending['order_id'],terminal_confirmed=True))

    def test_terminal_owner_claim_releases_only_named_reservation_with_unknown_prior_fills(self):
        order = self.submit(self.simple_payload(status='pending', side='sell', shares='1', order_price='100'))
        oid = order['order_id']
        original = [read(self.root, name, optional=True) for name in (POSITIONS, ACCOUNT, LEDGER)]
        claim = dict(schema_version='owner_terminal_order_observation_v1', account='Chase', observed_date='2026-09-29',
                     owner_statement='All sells are canceled', status='cancelled', orders=[dict(ticker='ABC', side='sell', order_id=oid)])
        raw = encoded(claim)
        digest = sha(raw)
        path = self.root / '06_execution_records/dashboard_feedback.local/owner_facts' / (digest + '.json')
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_bytes(raw)
        payload = self.simple_payload(status='cancelled', side='sell', linked_order=oid, prior_partial=None,
             owner_terminal_source=digest, terminal_confirmed=True)
        with self.assertRaisesRegex(FeedbackError, 'owner_terminal_order_identity_changed'):
            self.store.preview({**payload, 'feedback':{**payload['feedback'], 'ticker':'XYZ'}})
        accepted = self.submit(payload)
        self.assertIsNone(accepted['feedback']['prior_partial'])
        entry = json.loads(read(self.root, ORDERS))['orders'][0]
        self.assertEqual((entry['remaining_quantity'],entry['status']), (0,'cancelled'))
        self.assertIsNone(entry['owner_terminal_observation']['executed_quantity'])
        self.assertEqual(original, [read(self.root, name, optional=True) for name in (POSITIONS, ACCOUNT, LEDGER)])

    def test_compact_cancellation_resolves_unique_order_and_preserves_partial_fills(self):
        self.submit(self.simple_payload(status='pending',shares='3',order_price='100'))
        self.submit(self.simple_payload(status='partial',shares='1',remaining='2'))
        r=self.submit(self.simple_payload(status='cancelled',prior_partial=True,partial_recorded=True,terminal_confirmed=True))
        self.assertEqual(r['stage'],'applied')
        self.assertEqual(rows((self.root/POSITIONS).read_bytes())[0]['shares_optional'],'3')
        self.assertEqual(json.loads((self.root/ACCOUNT).read_text())['cash_available'],900)
        self.assertEqual(len(rows((self.root/LEDGER).read_bytes())),1)
        self.assertEqual(json.loads((self.root/ORDERS).read_text())['orders'][0]['status'],'cancelled')

    def test_legacy_pending_still_requires_explicit_time_and_keeps_approximate_precision(self):
        initial_orders = json.loads(read(self.root, ORDERS))
        self.put(ORDERS, {**initial_orders, 'protection_note': 'Zero active orders observed at stated time.'})
        self.assertEqual(self.store.preview(self.payload(status='pending',shares='3',order_price='100',time=''))['missing'],['挂单时间'])
        r=self.submit(self.payload(status='pending',shares='3',order_price='100',time='14:00'))
        order_state = json.loads(read(self.root, ORDERS))
        self.assertNotIn('protection_note', order_state)
        order=order_state['orders'][0]
        self.assertEqual(r['event_time_precision'],'approximate')
        self.assertEqual(order['submitted_at'],'2026-09-29T14:00:00-04:00')

    def test_first_buy_and_sale_to_all_cash(self):
        r=self.submit(self.payload(ticker='XYZ',amount='50',fees='1'))
        self.assertEqual(r['stage'],'applied'); self.assertEqual(json.loads((self.root/ACCOUNT).read_text())['cash_available'],949)
        self.assertEqual({r['ticker']:r['shares_optional'] for r in rows((self.root/POSITIONS).read_bytes())},{'ABC':'2','XYZ':'1'})
        self.submit(self.payload(side='sell',shares='2'))
        self.submit(self.payload(ticker='XYZ',side='sell',shares='1',amount='50'))
        self.assertEqual(rows((self.root/POSITIONS).read_bytes()),[])
        self.assertEqual(json.loads((self.root/ACCOUNT).read_text())['cash_available'],1199)
        self.assertEqual(len(rows((self.root/LEDGER).read_bytes())),3)
        self.assertEqual(len(rows((self.root/RECONCILED).read_bytes())),3)

    def test_unknown_fee_pending_then_complete_without_duplicate(self):
        p=self.payload(fee_status='unknown',fees='')
        before=(self.root/ACCOUNT).read_bytes()
        r=self.submit(p)
        self.assertEqual(r['stage'],'pending'); self.assertEqual((self.root/ACCOUNT).read_bytes(),before)
        self.assertEqual(len(json.loads((self.root/PENDING).read_text())['records']),1)
        new=self.payload(); new.update(record_id=r['id'],revision=r['revision'])
        complete=self.submit(new)
        self.assertEqual(complete['revision'],2); self.assertEqual(complete['stage'],'applied')
        self.assertEqual(json.loads((self.root/PENDING).read_text())['records'],[])
        self.assertEqual(len(rows((self.root/LEDGER).read_bytes())),1)
        self.assertEqual(self.store.submit(new),complete)
        new['feedback']['shares']='2'
        with self.assertRaisesRegex(FeedbackError,'request_id_reused'): self.store.submit(new)

    def test_stale_account_is_not_rebased(self):
        p=self.payload(); self.submit(self.payload())
        with self.assertRaisesRegex(FeedbackError,'account_version_changed'): self.store.preview(p)

    def test_partial_increment_then_cancel(self):
        r=self.submit(self.payload(status='pending',shares='3',order_price='100'))
        oid=r['order_id']
        self.submit(self.payload(status='partial',shares='1',remaining='2',linked_order=oid))
        self.submit(self.payload(status='partial',shares='1',remaining='1',linked_order=oid))
        r=self.submit(self.payload(status='cancelled',linked_order=oid,prior_partial=True,partial_recorded=True,terminal_confirmed=True))
        self.assertEqual(r['stage'],'applied')
        self.assertEqual(rows((self.root/POSITIONS).read_bytes())[0]['shares_optional'],'4')
        order=json.loads((self.root/ORDERS).read_text())['orders'][0]
        self.assertEqual((order['status'],order['remaining_quantity']),('cancelled',0))
        self.assertEqual(len(rows((self.root/LEDGER).read_bytes())),2)

    def test_unknown_public_price_keeps_facts(self):
        r=self.submit(self.payload(ticker='NEW',amount='10'))
        self.assertFalse(r['changes']['valuation_complete'])
        self.assertIn('NEW',{r['ticker'] for r in rows((self.root/POSITIONS).read_bytes())})

    def test_all_cash_owner_snapshot_preserves_contribution_history(self):
        r=self.submit(self.payload(status='account',date=datetime.now(ET).date().isoformat(), time='',cash='1200',holdings=[],account_observed=True,inventory_complete=True,no_open_orders=True))
        self.assertEqual(r['stage'],'applied'); self.assertEqual(rows((self.root/POSITIONS).read_bytes()),[])
        self.assertEqual(json.loads((self.root/ACCOUNT).read_text())['prior_account_value'],1200)

    def test_recovery_after_mid_transition_keeps_exactly_one_fill(self):
        import account_feedback_store as feedback
        original=feedback.atomic; counter=[0]
        def fail(root,rel,content):
            counter[0]+=1
            if counter[0]==3: raise OSError('simulated process failure')
            return original(root,rel,content)
        p=self.payload(); p['preview_hash']=self.store.preview(p)['preview_hash']
        with patch('account_feedback_store.atomic',fail):
            with self.assertRaises(OSError): self.store.submit(p)
        result=Store(self.root,self.root/'runtime.lock',refresh=False).submit(p)
        self.assertEqual(result['stage'],'applied')
        self.assertEqual(len(rows((self.root/LEDGER).read_bytes())),1)

    def test_external_change_during_recovery_fails_without_overwrite(self):
        import account_feedback_store as feedback
        original=feedback.atomic
        def fail(root,rel,content):
            if rel==ACCOUNT: raise OSError('simulated process failure')
            return original(root,rel,content)
        p=self.payload(); p['preview_hash']=self.store.preview(p)['preview_hash']
        with patch('account_feedback_store.atomic',fail):
            with self.assertRaises(OSError): self.store.submit(p)
        self.put(ACCOUNT,{'external':'new state'})
        with self.assertRaisesRegex(FeedbackError,'recovery_conflict'): self.store.submit(p)
        self.assertEqual(json.loads((self.root/ACCOUNT).read_text()),{'external':'new state'})

    def test_new_fill_is_saved_while_both_research_locks_are_held(self):
        import fcntl,time
        daily=self.root/'00_project_control/run_logs/daily_pipeline.lock'
        daily.parent.mkdir(parents=True,exist_ok=True)
        with (self.root/'runtime.lock').open('a+b') as lock,daily.open('a+b') as pipeline:
            fcntl.flock(lock,fcntl.LOCK_EX);fcntl.flock(pipeline,fcntl.LOCK_EX)
            started=time.monotonic()
            payload=self.total_payload();saved=self.submit(payload)
            self.assertLess(time.monotonic()-started,1)
            self.assertEqual(saved['stage'],'applied')
            self.assertEqual(self.store.submit(payload),saved)
        self.assertEqual(len(rows((self.root/LEDGER).read_bytes())),1)

    def test_completed_request_receipt_is_readable_during_research_without_reapplying(self):
        import fcntl
        p=self.total_payload()
        saved=self.submit(p)
        before={rel:(self.root/rel).read_bytes() for rel in (ACCOUNT,POSITIONS,LEDGER,ORDERS,PENDING)}
        with (self.root/'runtime.lock').open('a+b') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX)
            self.assertEqual(self.store.submit(p),saved)
            changed=json.loads(json.dumps(p));changed['feedback']['amount']='200'
            with self.assertRaisesRegex(FeedbackError,'request_id_reused'):self.store.submit(changed)
            self.assertEqual(self.store.preview(self.total_payload())['missing'],[])
        self.assertEqual(before,{rel:(self.root/rel).read_bytes() for rel in before})
        self.assertEqual(len(rows((self.root/LEDGER).read_bytes())),1)

    def test_prepared_request_must_recover_under_lock_before_returning_a_receipt(self):
        import fcntl
        p=self.total_payload();p['preview_hash']=self.store.preview(p)['preview_hash']
        with patch('account_feedback_store.atomic',side_effect=OSError('interrupted write')):
            with self.assertRaises(OSError):self.store.submit(p)
        with (self.root/'runtime.lock').open('a+b') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX)
            self.assertEqual(self.store.submit(p)['stage'],'applied')
        self.assertEqual(self.store.submit(p)['stage'],'applied')
        self.assertEqual(len(rows((self.root/LEDGER).read_bytes())),1)

    def test_worker_releases_account_and_sqlite_writes_during_public_research(self):
        import threading,subprocess
        self.submit(self.total_payload(amount='100'));self.store.refresh=True
        entered,released=threading.Event(),threading.Event()
        def public_child(*args,**kwargs):
            entered.set()
            if not released.wait(3):raise AssertionError('intake waited for research')
            raise subprocess.TimeoutExpired('public research',1800)
        with mock_refresh_child(side_effect=public_child):
            worker=threading.Thread(target=self.store.work_once);worker.start()
            try:
                self.assertTrue(entered.wait(2))
                other=Store(self.root,self.root/'runtime.lock',intake_quiet_seconds=0)
                second=self.total_payload(side='sell',shares='1',amount='110')
                second['preview_hash']=other.preview(second)['preview_hash']
                saved=other.submit(second)
                self.assertFalse(released.is_set())
                self.assertEqual(saved['changes']['cash_after'],1010)
                self.assertEqual(other.submit(second)['id'],saved['id'])
            finally:
                released.set();worker.join(3)
            self.assertFalse(worker.is_alive())
        self.assertEqual(len(rows((self.root/LEDGER).read_bytes())),2)
        self.assertTrue(all(r['research_status']=='queued' for r in self.store.history()))
        self.assertEqual(json.loads((self.root/ACCOUNT).read_text())['cash_available'],1010)

    def test_oversell_and_invalid_net_cash_are_rejected(self):
        with self.assertRaisesRegex(FeedbackError,'insufficient_recorded_shares'): self.store.preview(self.payload(side='sell',shares='3'))
        with self.assertRaisesRegex(FeedbackError,'net_amount_less_than_fees'): self.store.preview(self.payload(amount_mode='net',amount='1',fees='2'))

    def test_latest_publication_completes_fills_added_after_worker_started(self):
        import subprocess
        from account_access import capture_version
        self.submit(self.total_payload(amount='100'));self.store.refresh=True
        def renderer(d):
            text='Current cash '+str(d['account']['cash_available'])+'; ABC '+str(d['held_positions'][0]['current_shares'])
            return 'Subject',text,'<p>'+text+'</p>'
        def child(command,**kwargs):
            if '--recompose-current-coverage' in command:return subprocess.CompletedProcess(command,0)
            other=Store(self.root,self.root/'runtime.lock',intake_quiet_seconds=0)
            second=self.total_payload(side='sell',shares='1',amount='110')
            second['preview_hash']=other.preview(second)['preview_hash'];other.submit(second)
            d={'account_input_version':capture_version(self.root),
               'account':{'cash_available':1010,'invested_capital':200,'account_total_value':1210},
               'held_positions':[{'ticker':'ABC','current_shares':2,'current_price':100}],
               'workflow_integrity':{'input_hashes':{p:sha(read(self.root,p)) for p in (ACCOUNT,POSITIONS,ORDERS,PENDING)}}}
            from create_daily_decision_and_brief import publish_decision_artifacts
            _, plain, html = renderer(d)
            publish_decision_artifacts(self.root, d, plain, plain, html, {})
            self.put('00_project_control/run_logs/daily_refresh_state.local.json',{
                'started_at':datetime.now().astimezone().replace(microsecond=0).isoformat(),
                'email_attempted':False,'outcome':'passed','hard_failures':[],'decision_created':True})
            return subprocess.CompletedProcess(command,0)
        with mock_refresh_child(side_effect=child),patch('email_brief.render_email',side_effect=renderer):
            self.assertTrue(self.store.work_once())
        self.assertEqual(len(rows(read(self.root,LEDGER))),2)
        self.assertTrue(all(r['research_status']=='passed' for r in self.store.history()))

    def test_all_cash_loader_and_generated_weights(self):
        import account_common as common
        import calculate_dynamic_weights as weights
        self.put(POSITIONS,(self.root/POSITIONS).read_text().splitlines()[0]+'\n')
        with patch.object(common,'CURRENT_POSITIONS',self.root/POSITIONS):
            self.assertEqual(common.load_positions(),[])
        account=json.loads((self.root/ACCOUNT).read_text())
        out=self.root/'05_risk_and_positions/generated/current';out.mkdir(parents=True)
        with patch.multiple(weights,load_active_inhibit=lambda:None,load_research_account_state=lambda:account,
                            load_positions=lambda:[],load_market_rows=lambda _: {},load_packets=lambda: {},load_thesis_reviews=lambda: {},append_run_log=lambda *a,**k:None,
                            DYNAMIC_WEIGHTS=out/'weights.csv',PORTFOLIO_SUMMARY=out/'summary.csv'):
            weights.main()
        result=rows((out/'summary.csv').read_bytes())[0]
        self.assertEqual((result['position_count'],result['current_holdings_value'],result['account_total_value']),('0','0.00','1000.00'))
        self.assertEqual(rows((out/'weights.csv').read_bytes()),[])

    def test_incomplete_feedback_suspends_retained_protection(self):
        from investment_plans import load_plan_context
        self.submit(self.payload(fee_status='unknown',fees=''))
        self.put('05_risk_and_positions/investment_plans.local.json',{})
        context=dict(plans=[dict(ticker='ABC',role='long_horizon',status='maintained',order_draft={'stop_price':90},eligible_quantity=2,blockers=[])],
                     conflicts=[],global_blockers=[],ticker_blockers={},strategy_blockers={},unresolved_tickers=[],block_new_capital=False)
        with patch('investment_plans.evaluate_plans',return_value=context):
            result=load_plan_context(self.root,[],datetime.now().astimezone())
        self.assertIn('reported_account_feedback_unresolved',result['global_blockers'])
        self.assertIsNone(result['plans'][0]['order_draft']);self.assertEqual(result['plans'][0]['eligible_quantity'],0)

    def test_pending_projection_types_a_fill_and_preserves_its_financial_identity(self):
        from account_feedback_gate import SCHEMA

        fill = self.submit(self.payload(side='sell', fee_status='unknown', fees=''))
        pending = read(self.root, PENDING)
        projection = json.loads(pending)
        self.assertEqual(projection['schema_version'], SCHEMA)
        row, = projection['records']
        self.assertEqual(row['scope'], {'kind': 'single_ticker_fill', 'side': 'sell', 'status': 'filled'})
        self.assertEqual((row['id'], row['ticker'], row['revision']), (fill['id'], 'ABC', 1))
        self.assertRegex(row['record_sha256'], r'^[a-f0-9]{64}$')

        with self.store.locked(), self.store.db() as conn:
            changed = {**fill, 'research_status': 'failed', 'research_completed_at': '2026-09-30T11:00:00-04:00'}
            self.assertEqual(self.store.export(conn, replacement=changed), pending)
            self.assertIsNone(json.loads(self.store.export(conn, replacement={**fill, 'stage': 'applying'}))['records'][0]['scope'])
            self.assertIsNone(json.loads(self.store.export(conn, replacement={**fill, 'stage': 'recovery_conflict'}))['records'][0]['scope'])
            self.put(PENDING, {'schema_version': 'equity_dashboard_pending_v1', 'records': [{
                key: row[key] for key in ('id', 'ticker', 'stage', 'missing')}]})
            self.store.recover(conn)
        self.assertEqual(read(self.root, PENDING), pending)

    def test_pending_account_snapshot_is_unscoped_even_with_a_named_ticker(self):
        today = datetime.now(ET).date().isoformat()
        account = self.submit(self.payload(status='account', date=today, time='', cash='', account_observed=False))
        row, = json.loads(read(self.root, PENDING))['records']
        self.assertEqual((row['id'], row['ticker'], row['scope']), (account['id'], 'ABC', None))

    def test_two_concurrent_devices_cannot_apply_same_baseline_twice(self):
        import concurrent.futures
        p=self.payload();q=self.payload()
        for request in (p,q): request['preview_hash']=self.store.preview(request)['preview_hash']
        def apply(request):
            try:return Store(self.root,self.root/'runtime.lock',refresh=False).submit(request)['stage']
            except FeedbackError as exc:return exc.code
        with concurrent.futures.ThreadPoolExecutor(2) as pool: result=list(pool.map(apply,(p,q)))
        self.assertEqual(result.count('applied'),1)
        self.assertTrue(any(v in {'runtime_refresh_in_progress','account_version_changed'} for v in result))
        self.assertEqual(len(rows((self.root/LEDGER).read_bytes())),1)

    def test_failed_research_retains_accepted_cash_and_shares(self):
        import subprocess
        self.submit(self.payload());self.store.refresh=True
        before={p:(self.root/p).read_bytes() for p in (ACCOUNT,POSITIONS,LEDGER)}
        with mock_refresh_child(side_effect=subprocess.TimeoutExpired('public research',1800)):
            self.store.work_once()
        self.assertEqual(self.store.history()[0]['research_status'],'failed')
        self.assertEqual(before,{p:(self.root/p).read_bytes() for p in before})

    def test_consecutive_fills_stay_available_before_one_bounded_research_batch(self):
        import subprocess
        from datetime import timedelta
        from zoneinfo import ZoneInfo
        self.store.intake_quiet_seconds=90
        self.store.refresh=True
        first=self.submit(self.total_payload(amount='100'))
        started=datetime.fromisoformat(first['recorded_at'])
        with patch('account_feedback_store.datetime',wraps=datetime) as clock,mock_refresh_child() as child:
            clock.now.return_value=started+timedelta(seconds=60)
            self.assertFalse(self.store.work_once())
            # Preview and apply the next entry while public research is deferred.
            second=self.submit(self.total_payload(side='sell',shares='1',amount='110'))
            self.assertEqual(second['changes']['cash_after'],1010)
            clock.now.return_value=started+timedelta(seconds=100)
            restarted=Store(self.root,self.root/'runtime.lock')
            self.assertFalse(restarted.work_once())
            child.assert_not_called()
            before={p:(self.root/p).read_bytes() for p in (ACCOUNT,POSITIONS,LEDGER)}
            clock.now.return_value=started+timedelta(seconds=150)
            child.side_effect=subprocess.TimeoutExpired('public research',1800)
            self.assertTrue(self.store.work_once())
            self.assertEqual(child.call_count,1)
        self.assertEqual(before,{p:(self.root/p).read_bytes() for p in before})
        self.assertEqual(len(rows((self.root/LEDGER).read_bytes())),2)
        self.assertTrue(all(r['research_status']=='failed' for r in self.store.history()))

    def test_continuous_intake_and_interrupted_runs_cannot_starve_research(self):
        from datetime import timedelta
        first=datetime.now().astimezone()
        records=[{'stage':'applied','research_status':'queued','recorded_at':first.isoformat()},
                 {'stage':'applied','research_status':'queued','recorded_at':(first+timedelta(seconds=170)).isoformat()}]
        self.store.intake_quiet_seconds=90
        with patch('account_feedback_store.datetime',wraps=datetime) as clock:
            clock.now.return_value=first+timedelta(seconds=179)
            self.assertTrue(self.store.intake_waiting(records))
            clock.now.return_value=first+timedelta(seconds=180)
            self.assertFalse(self.store.intake_waiting(records))
            records[0]['research_status']='running'
            clock.now.return_value=first+timedelta(seconds=175)
            self.assertFalse(self.store.intake_waiting(records))

    def test_intake_is_rechecked_after_acquiring_the_research_lock(self):
        self.submit(self.total_payload())
        self.store.refresh=True
        with patch.object(self.store,'intake_waiting',side_effect=[False,True]) as waiting,mock_refresh_child() as child:
            self.assertFalse(self.store.work_once())
            self.assertEqual(waiting.call_count,2)
            child.assert_not_called()
        self.assertEqual(self.store.history()[0]['research_status'],'queued')

    def test_explicit_cli_refresh_is_not_left_queued_by_the_intake_delay(self):
        import contextlib,io,subprocess
        import record_feedback as cli
        payload=self.total_payload()
        payload['preview_hash']=self.store.preview(payload)['preview_hash']
        request_file=self.root/'owner-request.json'
        request_file.write_text(json.dumps(payload))
        with patch.object(cli,'DEFAULT_ROOT',self.root),patch.object(cli,'RUNTIME_LOCK',self.root/'runtime.lock'),\
             patch('sys.argv',['record_feedback.py',str(request_file),'--apply','--refresh']),\
             mock_refresh_child(side_effect=subprocess.TimeoutExpired('public research',1800)) as child,\
             contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(cli.main(),0)
        self.assertEqual(child.call_count,1)
        record=self.store.history()[0]
        self.assertEqual(record['stage'],'applied')
        self.assertEqual(record['research_status'],'failed')

    def test_all_cash_keeps_public_watchlist_research_without_invented_holdings(self):
        import refresh_daily_evidence as evidence
        self.put(POSITIONS,'ticker,shares_optional\n')
        with patch.multiple(evidence,POSITIONS_PATH=self.root/POSITIONS,researched_tickers=lambda:([],['SPY','XYZ'])),patch('sys.argv',['refresh_daily_evidence.py','--check']):
            self.assertEqual(evidence.main(),0)
            self.put(POSITIONS,'ticker,shares_optional\n,1\n')
            with self.assertRaisesRegex(RuntimeError,'no held tickers found'):evidence.main()


if __name__=='__main__': unittest.main()
