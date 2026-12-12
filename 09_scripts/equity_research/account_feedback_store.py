"""Durable human feedback coordinator. Canonical CSV/JSON remain authoritative.

The journal records a prepared multi-file transition before any replacement.
A short account lock guards each write and recovery. Public research uses
separate runtime/daily locks; its failure never rolls back accepted human facts.
"""
from __future__ import annotations

import csv
import fcntl
import hashlib
import html
import io
import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from zoneinfo import ZoneInfo

from chase_statement import ACTIVITY_LEDGER, STATEMENT_INDEX, activity_register, snapshot_context
from account_common import observed_shares, validate_account_state
from account_feedback_gate import LOCAL_SCOPE_KIND, SCHEMA as PENDING_SCHEMA
from execution_common import EXECUTION_FIELDS, validate_execution_row
from validate_execution_fill import CONFIRMED_FIELDS
from reconcile_account_state import RECONCILIATION_FIELDS
from portfolio_archive import archive_before_replace
from account_access import account_lock, input_version, validate_account_publication

ET = ZoneInfo('America/New_York')
ACCOUNT = '05_risk_and_positions/current_account_state.local.json'
POSITIONS = '05_risk_and_positions/current_positions.local.csv'
ORDERS = '05_risk_and_positions/current_open_orders.local.json'
LEDGER = '06_execution_records/manual_executions.local.csv'
CONFIRMED = '06_execution_records/confirmed_execution_report.csv'
RECONCILED = '06_execution_records/reconciliation_report.csv'
PENDING = '06_execution_records/dashboard_feedback_pending.local.json'
JOURNAL = '06_execution_records/dashboard_feedback.local/journal.sqlite3'
MARKET = '03_source_data/equity_research/market_data_snapshot.csv'
MANUAL = '05_risk_and_positions/manual_account_snapshot.local.json'
HISTORICAL_SCHEMA = 'equity_owner_historical_fill_reconciliation_v1'
HISTORICAL_INPUTS = (ACCOUNT, POSITIONS, ORDERS, LEDGER, CONFIRMED, RECONCILED,
                     PENDING, MANUAL, MARKET,
                     '05_risk_and_positions/account_record_policy.local.json')
SYMBOL = re.compile(r'[A-Z][A-Z0-9.\-]{0,11}')
CENT = Decimal('.01')
# Keep a short intake window after an accepted record so the next human fill
# does not immediately race a long public-research job. Account writes still
# use both existing locks, and a continuous batch cannot defer research forever.
INTAKE_QUIET_SECONDS = 90
INTAKE_MAX_BATCH_SECONDS = 180


class FeedbackError(ValueError):
    def __init__(self, code, details=None, status=422):
        super().__init__(code)
        self.code, self.details, self.status = code, details or {}, status


def encoded(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False, indent=2) + '\n').encode()


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def read(root, rel, optional=False):
    root = root.resolve()
    from decision_publication import MEMBERS, snapshot_paths
    if str(rel) in MEMBERS:
        try:
            path = snapshot_paths(root, [rel])[str(rel)]
        except ValueError as exc:
            raise FeedbackError('unsafe_runtime_path') from exc
    else:
        path = root / rel
    if not path.resolve().is_relative_to(root):
        raise FeedbackError('unsafe_runtime_path')
    for part in (path, *path.parents):
        if part == root.parent: break
        if part.is_symlink(): raise FeedbackError('unsafe_runtime_path')
    if optional and not path.exists():
        return b''
    if not path.is_file() or path.stat().st_size > 16_000_000:
        raise FeedbackError('runtime_input_unavailable', {'path': rel})
    return path.read_bytes()


def rows(raw):
    return list(csv.DictReader(io.StringIO(raw.decode()))) if raw else []


def latest_chase_statement_observation(root):
    """A completed Chase snapshot has already incorporated its activity window."""
    raw = read(root, STATEMENT_INDEX, optional=True)
    if not raw and not (root / STATEMENT_INDEX).exists():
        return None
    try:
        index = json.loads(raw)
        if index['schema'] != 'chase_activity_windows_v1' or not isinstance(index['windows'], list):
            raise ValueError('invalid activity window index')
        observations = [datetime.fromisoformat(window['account_as_of']) for window in index['windows']]
        if any(observed.tzinfo is None for observed in observations):
            raise ValueError('missing observation timezone')
        return max(observations, default=None)
    except (KeyError, TypeError, ValueError) as exc:
        raise FeedbackError('chase_statement_index_invalid') from exc


def verify_publication(root, decision):
    """Verify the final visible publication, beyond hashes on stale content."""
    account=json.loads(read(root,ACCOUNT))
    expected={r['ticker']:Decimal(r['shares_optional']) for r in rows(read(root,POSITIONS))}
    held=decision.get('held_positions',[])
    actual={r['ticker']:Decimal(str(r['current_shares'])) for r in held}
    if len(actual)!=len(held) or expected!=actual:
        raise ValueError('published_shares_differ_from_account')
    visible=decision['account']
    cash=Decimal(str(visible['cash_available']))
    invested=sum((Decimal(str(r['current_shares']))*Decimal(str(r['current_price'])) for r in held),Decimal(0))
    if (cash!=Decimal(str(account['cash_available'])) or abs(invested-Decimal(str(visible['invested_capital'])))>CENT
            or abs(cash+invested-Decimal(str(visible['account_total_value'])))>CENT):
        raise ValueError('published_account_does_not_reconcile')
    from email_brief import render_email
    _,plain,html=render_email(decision)
    for rel,expected_text in [('07_automation/email_briefs/daily_email_brief.txt',plain),('07_automation/email_briefs/daily_email_brief.html',html)]:
        if read(root,rel).decode()!=expected_text:
            raise ValueError('published_brief_differs_from_decision')


def csv_bytes(data, fields):
    handle = io.StringIO(newline='')
    writer = csv.DictWriter(handle, fieldnames=fields, lineterminator='\n')
    writer.writeheader()
    writer.writerows(data)
    return handle.getvalue().encode()


def dec(value, name, *, zero=False, integer=False):
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        raise FeedbackError('invalid_field', {'field': name})
    try:
        result = Decimal(str(value))
    except InvalidOperation:
        raise FeedbackError('invalid_field', {'field': name})
    if (not result.is_finite() or result < 0 or (not zero and result == 0)
            or result > Decimal('1000000000') or (integer and result != result.to_integral_value())):
        raise FeedbackError('invalid_field', {'field': name})
    return result


def cash(value):
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def chase_statement_protection_note(working_orders):
    observation = (
        'Working sell limit orders were observed at the stated time. This observation does not establish protective stop orders.'
        if working_orders else 'Zero working orders were observed at the stated time.'
    )
    return observation + ' Prior order outcomes require separate confirmation.'


def version(root):
    return sha(b''.join(read(root, p) for p in (ACCOUNT, POSITIONS, ORDERS)))


def atomic(root, rel, content):
    path = root / rel
    read(root, rel, optional=True)  # Reject symlinks before archive/replace.
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    archive_before_replace(path, content)
    descriptor, name = tempfile.mkstemp(prefix='.account-feedback-', dir=path.parent)
    try:
        with os.fdopen(descriptor, 'wb') as handle:
            handle.write(content); handle.flush(); os.fsync(handle.fileno())
        os.replace(name, path)
        fd = os.open(path.parent, os.O_RDONLY)
        try: os.fsync(fd)
        finally: os.close(fd)
    finally:
        if os.path.exists(name): os.unlink(name)


class Store:
    def __init__(self, root: Path, runtime_lock: Path, *, refresh=True,
                 intake_quiet_seconds=INTAKE_QUIET_SECONDS):
        self.root, self.runtime_lock, self.refresh = root.resolve(), runtime_lock, refresh
        self.intake_quiet_seconds = intake_quiet_seconds
        self.mutex = threading.RLock()
        self.wake = threading.Event()

    @contextmanager
    def locked(self):
        # Serialize only short account transactions, never public research.
        with self.mutex, account_lock(self.root):
            yield

    @contextmanager
    def research_locked(self):
        self.runtime_lock.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with self.runtime_lock.open('a+b') as outer:
            try: fcntl.flock(outer, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError: raise FeedbackError('runtime_refresh_in_progress', status=503)
            daily = self.root / '00_project_control/run_logs/daily_pipeline.lock'
            daily.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            with daily.open('a+b') as inner:
                try: fcntl.flock(inner, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError: raise FeedbackError('runtime_refresh_in_progress', status=503)
                yield

    @contextmanager
    def db(self):
        path = self.root / JOURNAL
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        for part in (path,*path.parents):
            if part==self.root.parent: break
            if part.is_symlink(): raise FeedbackError('unsafe_runtime_path')
        if path.exists() and (not path.is_file() or path.stat().st_uid!=os.getuid() or path.stat().st_nlink!=1):
            raise FeedbackError('unsafe_journal')
        path.parent.chmod(0o700)
        con = sqlite3.connect(path, timeout=10)
        path.chmod(0o600)
        con.row_factory = sqlite3.Row
        con.execute('PRAGMA synchronous=FULL')
        con.executescript('''
          CREATE TABLE IF NOT EXISTS records(id TEXT PRIMARY KEY, body TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS requests(id TEXT PRIMARY KEY, payload TEXT NOT NULL, record_id TEXT NOT NULL, state TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS writes(request_id TEXT, path TEXT, before BLOB NOT NULL, after BLOB NOT NULL, PRIMARY KEY(request_id,path));
          CREATE TABLE IF NOT EXISTS events(sequence INTEGER PRIMARY KEY, record_id TEXT, body TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS review_requests(id TEXT PRIMARY KEY, payload TEXT NOT NULL, body TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS review_events(sequence INTEGER PRIMARY KEY, request_id TEXT NOT NULL, body TEXT NOT NULL);
        ''')
        try: yield con
        finally: con.close()

    def history(self):
        with self.db() as con:
            result = [json.loads(r['body']) for r in con.execute('SELECT body FROM records ORDER BY rowid DESC LIMIT 500')]
            corrections = {}
            dates = {}
            for row in con.execute('SELECT body FROM records'):
                record = json.loads(row['body'])
                if record['stage'] == 'applied' and record.get('correction'):
                    corrections.setdefault(record['correction']['record_id'], []).append(record['id'])
                reconciliation = record.get('historical_reconciliation')
                if record['stage'] == 'applied' and reconciliation:
                    change = reconciliation['date_correction']
                    dates[change['record_id']] = dict(original_date=change['expected_date'],
                        corrected_date=change['corrected_date'], record_id=record['id'],
                        revision=record['revision'], recorded_at=record['recorded_at'],
                        reason=change['reason'], owner_source=reconciliation['owner_instruction'])
            for record in result:
                record['corrected_by'] = corrections.get(record['id'], [])
                if record['id'] in dates:
                    record['effective_date'] = dates[record['id']]['corrected_date']
                    record['execution_date_correction'] = dates[record['id']]
        return result

    def events(self, record_id):
        with self.db() as con:
            if not con.execute('SELECT 1 FROM records WHERE id=?', (record_id,)).fetchone():
                raise FeedbackError('record_not_found', status=404)
            return [json.loads(r['body']) for r in con.execute('SELECT body FROM events WHERE record_id=? ORDER BY sequence', (record_id,))]

    def export(self, con, replacement=None):
        data = [json.loads(r['body']) for r in con.execute('SELECT body FROM records')]
        if replacement:
            data = [r for r in data if r['id'] != replacement['id']] + [replacement]
        unresolved = []
        for record in data:
            feedback, stage = record['feedback'], record['stage']
            ticker, side, status = feedback.get('ticker'), feedback.get('side'), feedback['status']
            if stage not in {'pending', 'applying', 'recovery_conflict'} or status == 'skipped':
                continue
            scope = None
            if (stage == 'pending' and status in {'filled', 'partial'} and side in {'buy', 'sell'}
                    and isinstance(ticker, str) and SYMBOL.fullmatch(ticker)
                    and record.get('correction') is None and record.get('historical_reconciliation') is None
                    and record.get('production_effect') is False and record.get('changes') is None):
                scope = {'kind': LOCAL_SCOPE_KIND, 'side': side, 'status': status}
            identity = {key: record.get(key) for key in ('id', 'revision', 'request_id', 'feedback',
                'stage', 'missing', 'changes', 'production_effect', 'correction', 'historical_reconciliation')}
            unresolved.append(dict(id=record['id'], ticker=ticker, stage=stage, missing=record['missing'],
                                   revision=record['revision'], record_sha256=sha(encoded(identity)), scope=scope))
        return encoded({'schema_version': PENDING_SCHEMA, 'records': sorted(unresolved, key=lambda r:r['id'])})

    def pending_brief(self, writes, now):
        """Invalidate the visible unsent draft in the same durable transition."""
        account=json.loads(writes.get(ACCOUNT,read(self.root,ACCOUNT)))
        positions=rows(writes.get(POSITIONS,read(self.root,POSITIONS)))
        lines=['Equity Research — account updated; research refreshing',
               'Recorded: '+now.isoformat(),
               'Recorded cash: $'+format(Decimal(str(account['cash_available'])),'.2f'),
               'Recorded holdings: '+('; '.join(r['ticker']+' '+r['shares_optional']+' shares' for r in positions) or 'none'),
               'The previous trade instructions are superseded. Current research will recompose automatically.',
               'No new trade instructions in this pending update. No email or order was executed.']
        plain='\n\n'.join(lines)+'\n'
        body='<!doctype html><html lang="en"><meta charset="utf-8"><title>Equity Research</title><body>'+''.join('<p>'+html.escape(line)+'</p>' for line in lines)+'</body></html>\n'
        return {'07_automation/email_briefs/daily_email_brief.txt':plain.encode(),
                '07_automation/email_briefs/daily_email_brief.html':body.encode()}

    def recover(self, con):
        for req in con.execute("SELECT * FROM requests WHERE state='prepared'").fetchall():
            changes = con.execute('SELECT * FROM writes WHERE request_id=? ORDER BY path', (req['id'],)).fetchall()
            # Verify the entire transition before rolling it forward.
            if any(read(self.root, w['path'], optional=True) not in (w['before'], w['after']) for w in changes):
                r = json.loads(con.execute('SELECT body FROM records WHERE id=?', (req['record_id'],)).fetchone()[0])
                r['stage'], r['error'] = 'recovery_conflict', 'external_state_changed_during_recovery'
                con.execute('UPDATE records SET body=? WHERE id=?', (encoded(r).decode(), r['id'])); con.commit()
                atomic(self.root, PENDING, self.export(con))
                raise FeedbackError('recovery_conflict', status=409)
            atomic(self.root, PENDING, self.export(con))
            from decision_publication import TEXT, HTML, publish_account_update
            pending_bodies = {}
            for w in changes:
                if w['path'] in (TEXT, HTML):
                    pending_bodies[w['path']] = w['after']
                elif read(self.root, w['path'], optional=True) != w['after']:
                    atomic(self.root, w['path'], w['after'])
            if pending_bodies:
                # Prepared transactions from before generation adoption carry
                # these same two exact bodies. Finish both through one switch.
                publish_account_update(self.root, pending_bodies[TEXT], pending_bodies[HTML])
            r = json.loads(con.execute('SELECT body FROM records WHERE id=?', (req['record_id'],)).fetchone()[0])
            r['stage'] = r.pop('final_stage', 'applied')
            con.execute('UPDATE records SET body=? WHERE id=?', (encoded(r).decode(), r['id']))
            con.execute('INSERT INTO events(record_id,body) VALUES(?,?)', (r['id'],encoded(r).decode()))
            con.execute("UPDATE requests SET state='complete' WHERE id=?", (req['id'],)); con.commit()
            atomic(self.root, PENDING, self.export(con))
        if (self.root/PENDING).exists() or con.execute('SELECT 1 FROM records LIMIT 1').fetchone():
            expected=self.export(con)
            if read(self.root,PENDING,optional=True)!=expected: atomic(self.root,PENDING,expected)

    def proposal(self, payload, con=None, *, historical=None):
        if not isinstance(payload, dict) or not isinstance(payload.get('feedback'), dict):
            raise FeedbackError('invalid_request')
        if payload.get('historical_reconciliation') is not None and historical is None:
            raise FeedbackError('historical_reconciliation_cli_required')
        if payload.get('account_version') != version(self.root):
            raise FeedbackError('account_version_changed', {'account_version': version(self.root)}, 409)
        f = dict(payload['feedback'])
        # The compact owner form has one monetary meaning and a standing zero-fee
        # instruction. Older CLI requests and retained records keep their original
        # price/gross/net, fee and approximate-time semantics.
        # Keep the original per-share compact protocol for old open tabs/retries.
        # A distinct version makes the new total-cash amount unambiguous.
        simple = f.get('entry_mode') in ('simple','simple_total')
        if 'entry_mode' in f and not simple:
            raise FeedbackError('invalid_entry_mode')
        if simple:
            compact = {'amount_mode':'net' if f['entry_mode']=='simple_total' else 'price',
                       'fee_status':'known', 'fees':'0', 'time':''}
            if any(key in f and f[key] != value for key,value in compact.items()):
                raise FeedbackError('simple_entry_contract_conflict')
            f.update(compact)
            if f['entry_mode']=='simple_total' and f.get('status') in {'filled','partial'}:
                f.setdefault('order_type','UNSPECIFIED')
        link_mode = f.get('order_link_mode','auto')
        if not isinstance(link_mode,str) or link_mode not in {'auto','independent'} or (link_mode == 'independent'
                and (not simple or f.get('status') != 'filled' or f.get('linked_order'))):
            raise FeedbackError('invalid_order_link_mode')
        correction = payload.get('correction')
        if correction is not None:
            if (not isinstance(correction, dict) or set(correction) != {'record_id', 'reason'}
                    or not isinstance(correction['record_id'], str)
                    or not isinstance(correction['reason'], str)
                    or not correction['reason'].strip() or len(correction['reason']) > 1500
                    or f.get('status') != 'account'):
                raise FeedbackError('invalid_account_correction')
            if con is None:
                raise FeedbackError('correction_requires_coordinator')
            original = con.execute('SELECT body FROM records WHERE id=?', (correction['record_id'],)).fetchone()
            original = json.loads(original['body']) if original else None
            if (not original or original['stage'] != 'applied' or original.get('production_effect') is not True
                    or original['feedback']['status'] not in {'filled', 'partial', 'account'}):
                raise FeedbackError('correction_reference_not_applied', status=409)
        email_id=payload.get('email_version_id')
        if email_id is not None:
            if not isinstance(email_id,str) or re.fullmatch('[0-9a-f]{64}',email_id) is None: raise FeedbackError('invalid_email_reference')
            ledger=rows(read(self.root,'07_automation/email_delivery/daily_delivery_ledger.csv'))
            archived=read(self.root,'07_automation/email_delivery/sent_decisions.local/'+email_id+'.json')
            if sha(archived)!=email_id or not any(r.get('decision_sha256')==email_id and r.get('status','').endswith('sent') for r in ledger):
                raise FeedbackError('email_reference_unverified')
        replacement = None
        if payload.get('replacement_proposal_id') is not None:
            if historical is not None:
                raise FeedbackError('historical_adjustment_cannot_fund_replacement')
            from replacement_followup import sale_reference
            published = read(self.root, '04_research/company_research/daily_decision.json')
            if payload.get('snapshot_id') != sha(published):
                raise FeedbackError('replacement_snapshot_changed', status=409)
            try:
                replacement = sale_reference(json.loads(published), payload['replacement_proposal_id'], f)
            except (KeyError, TypeError, ValueError, AttributeError) as exc:
                raise FeedbackError('replacement_sale_reference_invalid') from exc
        plan = payload.get('plan')
        if plan is not None:
            if (not isinstance(plan,dict) or set(plan)!={'plan_id','version','record_hash'}
                    or not isinstance(plan['plan_id'],str) or len(plan['plan_id'])>200 or type(plan['version']) is not int
                    or not isinstance(plan['record_hash'],str) or not re.fullmatch('[0-9a-f]{64}',plan['record_hash'])):
                raise FeedbackError('invalid_plan_reference')
            # References only: no client-supplied plan becomes trading authority.
            published = read(self.root,'04_research/company_research/daily_decision.json')
            decision = json.loads(published)
            if payload.get('snapshot_id')!=sha(published) or not any(all(p.get(k)==v for k,v in plan.items()) for p in decision.get('plan_continuity',{}).get('plans',[])):
                raise FeedbackError('plan_reference_changed',status=409)
        string_keys = ('ticker','side','status','shares','amount','amount_mode','fee_status','fees','date','time','notes','order_type','order_price','stop_price','time_in_force','remaining','linked_order','cash')
        if any(not isinstance(f.get(k), str) or len(f[k]) > (1500 if k == 'notes' else 200) for k in string_keys):
            raise FeedbackError('invalid_request_fields')
        if f['status'] not in {'skipped','pending','partial','filled','cancelled','account'} or f['side'] not in {'buy','sell'}:
            raise FeedbackError('invalid_status')
        f['ticker'] = f['ticker'].strip().upper()
        if f['status'] != 'account' and SYMBOL.fullmatch(f['ticker']) is None:
            raise FeedbackError('invalid_ticker')
        try:
            event = datetime.strptime(f['date'] + ' ' + (f['time'] or '00:00'), '%Y-%m-%d %H:%M').replace(tzinfo=ET)
        except ValueError: raise FeedbackError('invalid_event_date')
        now = datetime.now(ET)
        if event.date() > now.date() or (f['time'] and event > now): raise FeedbackError('future_event')
        terminal_source = f.get('owner_terminal_source')
        if terminal_source is not None:
            # A terminal status settles the reservation. It does not establish historical fills.
            if (f['status'] != 'cancelled' or not f['linked_order'] or f.get('terminal_confirmed') is not True
                    or 'prior_partial' not in f or f['prior_partial'] is not None
                    or not isinstance(terminal_source, str) or not re.fullmatch(r'[0-9a-f]{64}', terminal_source)):
                raise FeedbackError('invalid_owner_terminal_observation')
            raw_source = read(self.root, '06_execution_records/dashboard_feedback.local/owner_facts/' + terminal_source + '.json')
            if sha(raw_source) != terminal_source:
                raise FeedbackError('owner_terminal_evidence_changed')
            claim = json.loads(raw_source)
            if (claim.get('schema_version') != 'owner_terminal_order_observation_v1' or claim.get('account') != 'Chase'
                    or claim.get('status') != 'cancelled' or not isinstance(claim.get('owner_statement'), str)
                    or not claim['owner_statement'].strip() or claim.get('observed_date') != f['date']
                    or {'ticker': f['ticker'], 'side': f['side'], 'order_id': f['linked_order']} not in claim.get('orders', [])):
                raise FeedbackError('owner_terminal_order_identity_changed')
        if (type(f.get('inventory_complete')) is not bool
                or (terminal_source is None and type(f.get('prior_partial')) is not bool)):
            raise FeedbackError('invalid_flags')
        account = validate_account_state(json.loads(read(self.root, ACCOUNT)))
        old_positions = rows(read(self.root, POSITIONS))
        positions = {r['ticker']: dict(r) for r in old_positions}
        orders = json.loads(read(self.root, ORDERS))
        missing, writes = [], {}
        active = {'open','pending','partial_fill','partially_filled'}
        if simple and link_mode != 'independent' and f['status'] in {'filled','partial','cancelled'} and not f['linked_order']:
            matching = [r for r in orders['orders'] if r.get('status') in active
                and r.get('record_scope') != 'unresolved_historical_reservation'
                and r.get('ticker') == f['ticker'] and r.get('side') == f['side']]
            if len(matching) == 1:
                f['linked_order'] = matching[0]['order_id']
            elif len(matching) > 1:
                missing.append('请选择对应挂单')
        changes = {'cash_before': account['cash_available'], 'cash_after': account['cash_available'],
                   'holdings_before': [{'ticker':r['ticker'],'shares':r['shares_optional']} for r in old_positions]}
        if replacement:
            changes['replacement_proposal'] = replacement
        def need(key, label, **kwargs):
            if not f[key].strip(): missing.append(label); return None
            return dec(f[key], key, **kwargs)
        status, ticker = f['status'], f['ticker']
        fee = qty = price = None
        if status in {'filled','partial'}:
            qty, amount = need('shares','股数',integer=True), need('amount','成交金额')
            if f['fee_status'] == 'unknown': missing.append('费用')
            elif f['fee_status'] == 'known': fee = need('fees','费用',zero=True)
            else: raise FeedbackError('invalid_fee_status')
            if f['amount_mode'] not in {'price','gross','net'}: raise FeedbackError('invalid_amount_mode')
            if f.get('not_in_account') is not True: missing.append('确认这笔成交尚未计入当前账户')
            prior_dates = [r.get('fill_date','') for r in rows(read(self.root,CONFIRMED,optional=True)) if r.get('canonical_state_applied')=='yes']
            if prior_dates and f['date'] < max(prior_dates) and historical is None:
                missing.append('较晚成交已计入账户；先完整账户核对，避免倒序重复应用')
            statement_observed = latest_chase_statement_observation(self.root)
            if statement_observed is not None and event <= statement_observed:
                missing.append('The reported fill might already be included in the accepted Chase statement. Reconcile the statement before applying the fill.')
            if f['order_type'] not in {'LIMIT','MARKET','STOP','STOP_LIMIT','UNSPECIFIED'}: raise FeedbackError('invalid_order_type')
            if status == 'partial':
                need('remaining','剩余挂单股数',integer=True)
                if not f['linked_order'] and '请选择对应挂单' not in missing:
                    missing.append('对应挂单' if simple else '已记录的对应订单编号')
            if qty and amount and fee is not None:
                gross = amount * qty if f['amount_mode'] == 'price' else amount
                if f['amount_mode'] == 'net': gross = amount - fee if f['side']=='buy' else amount + fee
                if gross <= 0: raise FeedbackError('net_amount_less_than_fees')
                price = gross / qty
                before = dec(positions[ticker]['shares_optional'], 'held') if ticker in positions else Decimal(0)
                after = before + qty if f['side']=='buy' else before - qty
                if after < 0: raise FeedbackError('insufficient_recorded_shares')
                current_cash = dec(account['cash_available'],'cash',zero=True)
                post_cash = cash(current_cash - gross - fee if f['side']=='buy' else current_cash + gross - fee)
                if post_cash < dec(account['cash_reserved'],'reserved',zero=True): raise FeedbackError('insufficient_recorded_cash')
                changes.update(cash_after=float(post_cash), ticker=ticker, shares_before=observed_shares(before), shares_after=observed_shares(after), fill_price=float(price), fees=float(fee))
                if after == 0: positions.pop(ticker)
                else:
                    previous = positions.get(ticker)
                    entry = (dec(previous['entry_price'],'entry') * before + gross + fee) / after if previous and f['side']=='buy' else price + fee / qty if not previous else dec(previous['entry_price'],'entry')
                    positions[ticker] = {**(previous or self.new_position(ticker,f['date'],entry)), 'shares_optional':str(after), 'entry_price':str(entry.quantize(Decimal('.000001')))}
                account.update(cash_available=float(post_cash), cash_basis='ledger_estimate', last_updated=now.isoformat())
        if status == 'pending':
            qty = need('shares','委托股数',integer=True)
            if f['order_type'] not in {'LIMIT','MARKET','STOP','STOP_LIMIT'}: raise FeedbackError('invalid_order_type')
            if f['order_type'] in {'LIMIT','STOP_LIMIT'}: need('order_price','委托限价')
            if f['order_type'] in {'STOP','STOP_LIMIT'}: need('stop_price','触发价')
            if f['time_in_force'] == 'unknown': missing.append('订单有效期')
            elif f['time_in_force'] not in {'DAY','GTC'}: raise FeedbackError('invalid_order_duration')
            if not f['time'] and not simple: missing.append('挂单时间')
        linked = next((r for r in orders['orders'] if r.get('order_id')==f['linked_order']), None)
        if status in {'filled','partial','cancelled'} and f['linked_order']:
            if linked is None or linked.get('status') not in active: raise FeedbackError('active_order_not_found')
            if (status != 'cancelled' or simple or terminal_source is not None) and (linked['ticker'] != ticker or linked['side'] != f['side']): raise FeedbackError('order_facts_conflict')
            if simple:
                changes['linked_order'] = {key:linked.get(key) for key in ('ticker','side','remaining_quantity',
                    'limit_price','stop_price','order_type','time_in_force','session_date')}
                if f.get('order_type')=='UNSPECIFIED' and linked.get('order_type') in {'LIMIT','MARKET','STOP','STOP_LIMIT'}:
                    f['order_type']=linked['order_type']
            if status != 'cancelled' and qty:
                remaining = dec(linked.get('remaining_quantity'),'remaining',integer=True)
                if qty > remaining: raise FeedbackError('fill_exceeds_remaining_order')
                new_remaining = remaining - qty
                if status == 'filled' and new_remaining != 0: raise FeedbackError('order_still_has_remaining_shares')
                if status == 'partial' and f['remaining'] and new_remaining != dec(f['remaining'],'remaining',integer=True): raise FeedbackError('remaining_order_conflict')
        if status == 'cancelled':
            if not f['linked_order'] and '请选择对应挂单' not in missing:
                missing.append('对应挂单' if simple else '对应订单编号')
            if f['prior_partial'] and f.get('partial_recorded') is not True: missing.append('确认撤单前成交已单独计入账户')
            if f.get('terminal_confirmed') is not True: missing.append('确认券商已显示撤单完成')
        statement = None
        if 'chase_observation_sha256' in f:
            if status != 'account':
                raise FeedbackError('chase_statement_requires_account_snapshot')
            pending_sale = None
            if payload.get('record_id'):
                existing = con.execute('SELECT body FROM records WHERE id=?', (payload['record_id'],)).fetchone()
                existing = json.loads(existing['body']) if existing else None
                if not existing or existing['stage'] != 'pending' or existing['revision'] != payload.get('revision'):
                    raise FeedbackError('record_revision_changed', status=409)
                if existing['feedback']['status'] != 'account':
                    pending_sale = existing
            try:
                statement = snapshot_context(self.root, f['chase_observation_sha256'], f, now, account,
                    old_positions, sha(read(self.root, MANUAL)), sha(read(self.root, POSITIONS)), pending=pending_sale)
            except ValueError as exc:
                raise FeedbackError('chase_statement_invalid', {'reason': str(exc)}) from exc
        if status == 'account':
            if statement is None and f['date']!=now.date().isoformat(): missing.append('账户核对须是今天的当前观察；历史快照不覆盖当前账户')
            reported_cash = need('cash','现金',zero=True)
            if f.get('account_observed') is not True: missing.append('确认完整账户观察')
            if not isinstance(f.get('holdings'),list) or len(f['holdings']) > 100: raise FeedbackError('invalid_holdings')
            observed = {}
            for r in f['holdings']:
                if not isinstance(r,dict) or not isinstance(r.get('ticker'),str): raise FeedbackError('invalid_holdings')
                symbol = r['ticker'].strip().upper()
                if SYMBOL.fullmatch(symbol) is None or symbol in observed: raise FeedbackError('invalid_holdings')
                shares = dec(r.get('shares'),'holding_shares',integer=statement is None)
                old = positions.get(symbol)
                if not old and not r.get('entry_price'): missing.append(symbol+' 平均成本')
                entry = dec(r['entry_price'],'entry_price') if r.get('entry_price') else dec(old['entry_price'],'entry_price') if old else Decimal(1)
                observed[symbol] = {**(old or self.new_position(symbol,f['date'],entry)), 'shares_optional':str(shares), 'entry_price':str(entry)}
            observed_orders = (statement or {}).get('working_orders')
            if observed_orders:
                # Missing orders never establish a terminal state. A source-bound
                # immediate broker revision may replace its exact earlier observation.
                order_facts = ('ticker', 'side', 'status', 'quantity', 'remaining_quantity', 'limit_price',
                               'stop_price', 'order_type', 'time_in_force', 'session_date', 'expiration_date')
                by_id = {row['order_id']: row for row in observed_orders}
                replacements = {}
                for successor in observed_orders:
                    predecessor = successor.get('replaces_order_id')
                    if predecessor:
                        if predecessor in replacements or predecessor in by_id:
                            raise FeedbackError('chase_statement_order_revision_conflict', {'order_id': predecessor}, 409)
                        replacements[predecessor] = successor
                prior_ids, replaced_ids = set(), set()
                for order in orders['orders']:
                    order_id = order.get('order_id', order.get('id'))
                    current = order.get('status') in active and order.get('record_scope') != 'unresolved_historical_reservation'
                    if order_id in by_id:
                        if (not current or order_id in prior_ids
                                or any(order.get(key) != by_id[order_id][key] for key in order_facts)):
                            raise FeedbackError('chase_statement_existing_order_conflict', {'order_id': order_id}, 409)
                        prior_ids.add(order_id)
                    elif order_id in replacements:
                        successor = replacements[order_id]
                        stable = ('ticker', 'side', 'order_type', 'time_in_force', 'limit_price', 'stop_price')
                        try:
                            later = datetime.fromisoformat(successor['submitted_at']) > datetime.fromisoformat(order['submitted_at'])
                            reduced = 0 < successor['remaining_quantity'] <= order['remaining_quantity']
                        except (KeyError, TypeError, ValueError):
                            later = reduced = False
                        if (not current or order.get('source') != 'chase_statement_observation'
                                or order_id in replaced_ids or successor.get('replaces_order_sha256') != sha(encoded(order))
                                or order.get('broker_order_reference') != order_id.removeprefix('chase-')
                                or any(order.get(key) != successor.get(key) for key in stable)
                                or not later or not reduced):
                            raise FeedbackError('chase_statement_order_revision_conflict', {'order_id': order_id}, 409)
                        successor['prior_broker_order_observations'] = [
                            *order.get('prior_broker_order_observations', []),
                            {'order': order, 'observation': statement['observation']}]
                        replaced_ids.add(order_id)
                    elif current:
                        raise FeedbackError('chase_statement_existing_order_unreconciled', {'order_id': order_id}, 409)
                if replaced_ids != set(replacements):
                    raise FeedbackError('chase_statement_order_revision_predecessor_missing', status=409)
                orders['orders'] = [row for row in orders['orders']
                                    if row.get('order_id', row.get('id')) not in replaced_ids]
                orders['orders'].extend(row for row in observed_orders if row['order_id'] not in prior_ids)
            elif f.get('inventory_complete'):
                current_orders=[r for r in orders['orders'] if r.get('status') in active and r.get('record_scope')!='unresolved_historical_reservation']
                if f.get('no_open_orders') is True:
                    if current_orders: missing.append('先核对已记录挂单的终态或成交')
                elif (f.get('orders_match') is not True or not isinstance(f.get('observed_order_ids'),list)
                      or any(not isinstance(v,str) for v in f['observed_order_ids'])
                      or set(f['observed_order_ids'])!={r.get('order_id') for r in current_orders}):
                    missing.append('先逐笔登记挂单，然后确认券商完整列表与已记录订单一致')
            if not missing:
                positions = observed
                account.update(cash_available=float(reported_cash), cash_basis='owner_recorded',last_updated=now.isoformat())
                changes['cash_after'] = float(reported_cash)
                if f['inventory_complete']:
                    orders['complete'], orders['as_of'] = True, now.isoformat()
                    shown=[] if f.get('no_open_orders') else [r for r in orders['orders'] if r.get('status') in active and r.get('record_scope')!='unresolved_historical_reservation']
                    orders['current_inventory_observation'] = {'as_of':orders['as_of'],'complete':True,'orders_shown':shown,
                        'source':{'path':JOURNAL,'sha256':sha(encoded(f))}}
                    # No-orders observation never erases unresolved historical reservations.
                else: orders['complete'] = False
                orders.pop('protection_note', None)
                orders.pop('broker_balance_observation', None)
        changes['holdings_after'] = [{'ticker':r['ticker'],'shares':r['shares_optional']} for r in positions.values()]
        if not missing and status in {'filled','partial','account'}:
            market = {r['ticker']:r for r in rows(read(self.root, MARKET,optional=True))}
            valuation_complete = all(r['ticker'] in market and market[r['ticker']].get('data_quality_label')=='ok' for r in positions.values())
            total = cash(dec(account['cash_available'],'cash',zero=True)+sum((dec(market[r['ticker']]['last_price'],'mark')*dec(r['shares_optional'],'shares') for r in positions.values()),Decimal(0))) if valuation_complete else dec(account['account_total_value'],'total')
            if statement is not None:
                total = dec(statement['account_value'], 'broker_total')
                account['last_updated'] = statement['account_as_of']
                orders['as_of'] = orders['current_inventory_observation']['as_of'] = statement['orders_as_of']
                orders['source'] = 'Chase order-status observation retained with the complete broker statement.'
                orders['protection_note'] = chase_statement_protection_note(statement.get('working_orders', []))
                changes['chase_statement'] = statement
                for symbol, position in positions.items():
                    position['position_pct'] = format(Decimal(statement['current_position_values'][symbol]) * 100 / total, '.4f')
                    if symbol in statement['opened_dates']:
                        position['entry_date'] = statement['opened_dates'][symbol]
                    position['notes'] = f['notes']
                index = json.loads(read(self.root, STATEMENT_INDEX, optional=True) or b'{"schema":"chase_activity_windows_v1","windows":[]}')
                if index.get('schema') != 'chase_activity_windows_v1' or not isinstance(index.get('windows'), list):
                    raise FeedbackError('chase_statement_index_invalid')
                previous = index['windows']
                existing = read(self.root, ACTIVITY_LEDGER, optional=True)
                if ((previous and activity_register(self.root, previous) != existing)
                        or (not previous and existing)
                        or any(item['account'] != statement['account'] for item in previous)):
                    raise FeedbackError('chase_transaction_register_changed')
                previous.append(statement)
                try:
                    writes[ACTIVITY_LEDGER] = activity_register(self.root, previous)
                except (ValueError, InvalidOperation) as exc:
                    raise FeedbackError('chase_statement_activity_unreconciled', {'reason': str(exc)}, 409) from exc
                writes[STATEMENT_INDEX] = encoded(index)
            if status == 'account' and f.get('inventory_complete'):
                # An available cash balance alone never establishes settlement.
                settled = f.get('available_settled_cash')
                if statement is not None:
                    settled = statement['available_to_trade'] if dec(statement['unsettled_proceeds'], 'unsettled', zero=True) == 0 else None
                if settled is not None:
                    value = dec(settled, 'available_settled_cash', zero=True)
                    if value > reported_cash:
                        raise FeedbackError('settled_cash_exceeds_reported_cash')
                    orders['broker_balance_observation'] = dict(as_of=account['last_updated'], amount_usd=str(value),
                        settled_cash_verified=True, source=orders['current_inventory_observation']['source'])
            account['account_total_value'] = float(total)
            validate_account_state(account)
            changes['valuation_complete'] = valuation_complete
            fields = next(csv.reader(io.StringIO(read(self.root,POSITIONS).decode())))
            writes[POSITIONS], writes[ACCOUNT] = csv_bytes(list(positions.values()),fields), encoded(account)
        if historical is not None:
            changes['balance_basis'] = 'current_local_ledger_reconciliation_not_historical_balance'
            changes['execution_date_correction'] = historical['date_correction']
        # Do not publish changes from an incomplete submission.
        return f, sorted(set(missing)), changes, writes, orders, now, price

    @staticmethod
    def new_position(ticker, day, entry):
        return dict(ticker=ticker,entry_date=day,entry_price=str(entry),position_pct='0',shares_optional='',
                    thesis='Owner-reported holding; thesis review pending',horizon_class='long_horizon',
                    planned_review_date=day,invalidation_rule='Analyst review pending; no automatic exit')

    def historical_context(self, payload, con):
        """Validate a source-bound operator request, never a browser bypass flag.

        This narrow path settles one already-saved unlinked historical full
        fill and one date-only correction. It derives today's local-ledger
        delta; it makes no historical cash or broker-account observation.
        """
        def require(ok, reason):
            if not ok:
                raise FeedbackError('historical_reconciliation_invalid', {'reason': reason}, 409)

        require(isinstance(payload, dict), 'request')
        require(isinstance(payload.get('record_id'), str) and type(payload.get('revision')) is int
            and payload['revision'] > 0, 'pending_record_reference')
        h = payload.get('historical_reconciliation')
        require(isinstance(h, dict) and set(h) == {'schema_version', 'owner_instruction',
            'pending_record_sha256', 'original_record_sha256', 'input_hashes', 'date_correction'}
            and h['schema_version'] == HISTORICAL_SCHEMA, 'schema')
        try:
            from account_authority import load_authority
            authority = load_authority(self.root, datetime.now(ET))
        except (OSError, ValueError, KeyError, TypeError):
            authority = {}
        require(authority.get('mode') == 'owner_local_ledger'
            and authority.get('local_planning_enabled') is True, 'owner_local_ledger_required')
        require(payload.get('account_version') == version(self.root), 'account_version_changed')
        require(not payload.get('correction') and not payload.get('plan')
            and not payload.get('email_version_id'), 'unlinked_operator_request_required')
        expected = h['input_hashes']
        require(isinstance(expected, dict) and set(expected) == set(HISTORICAL_INPUTS), 'input_hash_scope')
        for rel in HISTORICAL_INPUTS:
            raw = read(self.root, rel, optional=True)
            actual = sha(raw) if (self.root / rel).exists() else None
            require(expected[rel] == actual, 'input_changed:' + rel)
        source = h['owner_instruction']
        require(isinstance(source, dict) and set(source) == {'path', 'sha256'}
            and isinstance(source['path'], str)
            and not Path(source['path']).is_absolute() and '..' not in Path(source['path']).parts
            and re.fullmatch('[0-9a-f]{64}', str(source['sha256'])) is not None, 'owner_source')
        original_source = read(self.root, source['path'])
        require(sha(original_source) == source['sha256'], 'owner_source_changed')
        try:
            facts = json.loads(original_source)
        except (ValueError, TypeError):
            raise FeedbackError('historical_reconciliation_invalid', {'reason': 'owner_source_facts'}, 409)
        require(isinstance(facts, dict) and isinstance(facts.get('confirmed_facts'), dict), 'owner_source_facts')
        try:
            observed = datetime.fromisoformat(facts['recorded_at'])
            additional = facts['confirmed_facts']['additional_purchase']
            old_fact = facts['confirmed_facts']['existing_purchase_correction']
        except (ValueError, TypeError, KeyError):
            raise FeedbackError('historical_reconciliation_invalid', {'reason': 'owner_source_facts'}, 409)
        require(observed.tzinfo is not None and observed <= datetime.now(ET), 'owner_source_clock')
        require(all(facts.get(k) is False for k in ('broker_observation_claimed', 'trade_placed', 'email_sent')),
            'owner_source_authority')
        require(isinstance(additional, dict) and isinstance(old_fact, dict), 'owner_source_facts')
        pending = con.execute('SELECT body FROM records WHERE id=?', (payload.get('record_id'),)).fetchone()
        require(pending is not None, 'pending_record_missing')
        require(sha(pending['body'].encode()) == h['pending_record_sha256'], 'pending_record_changed')
        pending = json.loads(pending['body'])
        require(pending['stage'] == 'pending' and pending.get('production_effect') is False
            and pending['revision'] == payload.get('revision')
            and facts.get('existing_pending_record_id') == pending['id'], 'pending_record_identity')
        f = payload.get('feedback')
        require(isinstance(f, dict) and f.get('entry_mode') == 'simple_total'
            and f.get('status') == 'filled' and f.get('side') == 'buy'
            and f.get('order_type', 'UNSPECIFIED') == 'UNSPECIFIED'
            and f.get('not_in_account') is True and not f.get('linked_order')
            and f.get('order_link_mode', 'auto') in {'auto', 'independent'}, 'historical_full_buy_required')
        require(all(f.get(k) == pending['feedback'].get(k) for k in ('ticker', 'side', 'status', 'shares', 'date')),
            'pending_fill_identity_changed')
        require(additional.get('ticker') == f['ticker'] and additional.get('side') == f['side']
            and additional.get('date') == f['date']
            and dec(additional.get('shares'), 'owner_shares', integer=True) == dec(f['shares'], 'shares', integer=True)
            and dec(additional.get('total_amount_usd'), 'owner_total') == dec(f.get('amount'), 'amount'),
            'additional_fill_differs_from_owner')
        change = h['date_correction']
        require(isinstance(change, dict) and set(change) == {'record_id', 'execution_id',
            'expected_date', 'corrected_date', 'reason'} and all(isinstance(v, str) for v in change.values())
            and 1 <= len(change['reason'].strip()) <= 1500, 'date_correction')
        original = con.execute('SELECT body FROM records WHERE id=?', (change['record_id'],)).fetchone()
        require(original is not None and sha(original['body'].encode()) == h['original_record_sha256'],
            'original_record_changed')
        original = json.loads(original['body'])
        require(original['stage'] == 'applied' and original.get('production_effect') is True
            and original['feedback']['status'] == 'filled' and original['feedback']['side'] == 'buy'
            and not original['feedback'].get('linked_order')
            and original['feedback']['ticker'] == f['ticker']
            and original.get('execution_id') == change['execution_id']
            and original['feedback']['date'] == change['expected_date']
            and original['id'] != pending['id'], 'original_fill_identity')
        try:
            new_date = datetime.strptime(change['corrected_date'], '%Y-%m-%d').date()
        except (TypeError, ValueError):
            raise FeedbackError('historical_reconciliation_invalid', {'reason': 'corrected_date'}, 409)
        require(new_date <= datetime.now(ET).date() and change['corrected_date'] != change['expected_date'],
            'corrected_date')
        require(old_fact.get('record_id') == original['id'] and old_fact.get('ticker') == f['ticker']
            and old_fact.get('corrected_date') == change['corrected_date']
            and dec(old_fact.get('shares'), 'owner_old_shares', integer=True) == dec(original['feedback']['shares'], 'old_shares')
            and dec(old_fact.get('total_amount_usd'), 'owner_old_total') ==
                dec(original['changes']['fill_price'], 'old_price') * dec(original['feedback']['shares'], 'old_shares')
                + dec(original['changes']['fees'], 'old_fees', zero=True), 'date_correction_differs_from_owner')
        for record in (json.loads(r['body']) for r in con.execute('SELECT body FROM records')):
            prior = record.get('historical_reconciliation')
            require(not (record['stage'] == 'applied' and prior
                and prior['date_correction']['record_id'] == original['id']), 'original_date_already_corrected')
        for rel in (LEDGER, CONFIRMED):
            matched = [r for r in rows(read(self.root, rel)) if r['execution_id'] == change['execution_id']]
            require(len(matched) == 1, 'execution_reference:' + rel)
            row = matched[0]
            validate_execution_row(row)
            require(row['fill_date'] == change['expected_date'] and row['ticker'] == f['ticker']
                and row['side'] == 'buy' and row['order_status'] == 'filled'
                and dec(row['shares'], 'old_shares') == dec(original['feedback']['shares'], 'old_shares')
                and dec(row['fill_price'], 'old_price') == dec(original['changes']['fill_price'], 'old_price')
                and dec(row['fees'], 'old_fees', zero=True) == dec(original['changes']['fees'], 'old_fees', zero=True)
                and all(dec(row[k], 'old_' + k, zero=True) == dec(original['changes'][k], 'old_' + k, zero=True)
                    for k in ('shares_before', 'shares_after', 'cash_before', 'cash_after')),
                'execution_facts_changed:' + rel)
            if rel == CONFIRMED:
                require(row.get('canonical_state_applied') == 'yes', 'original_execution_not_applied')
        orders = json.loads(read(self.root, ORDERS))
        require(not any(r.get('ticker') == f['ticker'] and r.get('status') in
            {'open', 'pending', 'partial_fill', 'partially_filled'} for r in orders['orders']),
            'known_ticker_order_requires_separate_reconciliation')
        retained = '06_execution_records/dashboard_feedback.local/owner_facts/' + source['sha256'] + '.json'
        existing = read(self.root, retained, optional=True)
        require(not (self.root / retained).exists() or existing == original_source, 'retained_owner_source_conflict')
        return dict(schema_version=HISTORICAL_SCHEMA, owner_instruction=dict(path=retained,
            sha256=source['sha256'], original_locator=source['path']), date_correction=change,
            input_hashes=expected, pending_record_sha256=h['pending_record_sha256'],
            original_record_sha256=h['original_record_sha256'],
            authority='owner_local_ledger', broker_observation_claimed=False,
            reconstructed_historical_cash_claimed=False, source_bytes=original_source)

    def preview(self, payload):
        return self._preview(payload)

    def historical_preview(self, payload):
        return self._preview(payload, historical=True)

    def _preview(self, payload, *, historical=False):
        with self.locked(), self.db() as con:
            self.recover(con)
            context = self.historical_context(payload, con) if historical else None
            f, missing, changes, *_ = self.proposal(payload, con, historical=context)
            if historical and missing:
                raise FeedbackError('historical_reconciliation_incomplete', {'missing': missing})
            if payload.get('correction') and missing:
                raise FeedbackError('complete_account_correction_required', {'missing': missing})
            return dict(missing=missing, changes=None if missing else changes,
                        preview_hash=sha(encoded({'payload':payload,'missing':missing,'changes':changes})))

    def submit(self, payload):
        return self._submit(payload)

    def historical_submit(self, payload):
        return self._submit(payload, historical=True)

    def _submit(self, payload, *, historical=False):
        if not isinstance(payload, dict): raise FeedbackError('invalid_request')
        if not historical and payload.get('historical_reconciliation') is not None:
            raise FeedbackError('historical_reconciliation_cli_required')
        request_id = payload.get('request_id')
        try: uuid.UUID(request_id)
        except (ValueError, TypeError, AttributeError): raise FeedbackError('invalid_request_id')
        body = encoded(payload).decode()
        # A lost HTTP response does not make an already completed write pending.
        # Read its durable receipt without taking the research mutation lock.
        # Prepared/conflicted transitions still require locked recovery below.
        with self.db() as con:
            previous = con.execute('''SELECT q.payload,q.state,r.body FROM requests q
                JOIN records r ON r.id=q.record_id WHERE q.id=?''',(request_id,)).fetchone()
            if previous:
                if previous['payload'] != body: raise FeedbackError('request_id_reused',status=409)
                record = json.loads(previous['body'])
                if previous['state']=='complete' and record['stage'] in {'pending','applied'}:
                    return record
        with self.locked(), self.db() as con:
            self.recover(con)
            previous = con.execute('SELECT * FROM requests WHERE id=?',(request_id,)).fetchone()
            if previous:
                if previous['payload'] != body: raise FeedbackError('request_id_reused',status=409)
                return json.loads(con.execute('SELECT body FROM records WHERE id=?',(previous['record_id'],)).fetchone()[0])
            context = self.historical_context(payload, con) if historical else None
            f, missing, changes, writes, orders, now, price = self.proposal(payload, con, historical=context)
            if historical and missing:
                raise FeedbackError('historical_reconciliation_incomplete', {'missing': missing})
            if payload.get('correction') and missing:
                raise FeedbackError('complete_account_correction_required', {'missing': missing})
            preview_payload = {k:v for k,v in payload.items() if k != 'preview_hash'}
            expected = sha(encoded({'payload':preview_payload,'missing':missing,'changes':changes}))
            if payload.get('preview_hash') != expected: raise FeedbackError('preview_required',status=409)
            rid = payload.get('record_id') or request_id
            old = con.execute('SELECT body FROM records WHERE id=?',(rid,)).fetchone()
            old = json.loads(old[0]) if old else None
            if old and (old['stage'] != 'pending' or payload.get('revision') != old['revision']): raise FeedbackError('record_revision_changed',status=409)
            if payload.get('record_id') and not old: raise FeedbackError('record_not_found',status=404)
            record = dict(id=rid, revision=(old['revision']+1 if old else 1), recorded_at=now.isoformat(),
                feedback=f, missing=missing, plan=payload.get('plan'), snapshot_id=payload.get('snapshot_id'),
                account_version_before=payload['account_version'], event_time_precision='approximate' if f['time'] else 'date_only',
                stage='pending' if missing else 'applied', research_status='queued' if f['status']!='skipped' else 'not_needed',
                production_effect=not missing and f['status']!='skipped', changes=None if missing else changes,
                request_id=request_id, email_sent=False)
            record['research_requested_at'] = now.isoformat()
            record['email_version_id']=payload.get('email_version_id') or (old.get('email_version_id') if old else None)
            record['correction'] = payload.get('correction')
            if context is not None:
                record['historical_reconciliation'] = {k:v for k,v in context.items() if k != 'source_bytes'}
                writes[context['owner_instruction']['path']] = context['source_bytes']
            if not missing:
                status = f['status']
                if status=='pending':
                    oid = 'dashboard-'+rid
                    orders['orders'].append(dict(order_id=oid,ticker=f['ticker'],side=f['side'],quantity=int(f['shares']),remaining_quantity=int(f['shares']),
                        order_type=f['order_type'],time_in_force=f['time_in_force'],session_date=f['date'],status='open',
                        limit_price=float(f['order_price']) if f['order_price'] else None,stop_price=float(f['stop_price']) if f['stop_price'] else None,
                        submitted_at=datetime.strptime(f['date']+' '+f['time'],'%Y-%m-%d %H:%M').replace(tzinfo=ET).isoformat() if f['time'] else None,
                        submitted_time_precision='approximate' if f['time'] else 'date_only',source='owner_dashboard'))
                    record['order_id'] = oid
                elif status in {'filled','partial','cancelled'} and f['linked_order']:
                    linked = next(r for r in orders['orders'] if r.get('order_id')==f['linked_order'])
                    if f.get('owner_terminal_source'):
                        linked['owner_terminal_observation'] = {'sha256': f['owner_terminal_source'], 'observed_date': f['date'],
                            'authority': 'owner_reported', 'executed_quantity': None, 'broker_cancellation_time': None}
                        if 'current_status_verified' in linked:
                            linked['current_status_verified'] = False
                    linked['remaining_quantity'] = int(f['remaining']) if status=='partial' else 0
                    linked['status'] = 'partial_fill' if status=='partial' else 'cancelled' if status=='cancelled' else 'filled'
                if status in {'pending','filled','partial','cancelled'} and context is None:
                    orders['complete'] = False
                    orders.pop('current_inventory_observation',None)
                    orders.pop('broker_balance_observation',None)
                    orders.pop('protection_note', None)
                if status!='skipped' and context is None: writes[ORDERS] = encoded(orders)
                if status in {'filled','partial'}:
                    eid = 'dashboard-'+rid
                    row = {field:'' for field in EXECUTION_FIELDS}
                    row.update(execution_id=eid,ticker=f['ticker'],side=f['side'],shares=f['shares'],order_type=f['order_type'],
                        order_status='partial_fill' if status=='partial' else 'filled',fill_date=f['date'],fill_price=str(price),fees=f['fees'],
                        shares_before=str(changes['shares_before']),shares_after=str(changes['shares_after']),cash_before=str(changes['cash_before']),
                        cash_after=str(changes['cash_after']),account_total_after='',source='owner_dashboard',
                        notes='actual filled shares; '+f['notes']+'; record='+rid)
                    if context is not None:
                        row['source'] = 'owner_local_ledger_historical_reconciliation'
                        row['notes'] += '; cash_before/after are current local-ledger reconciliation balances, not historical broker balances'
                    validate_execution_row(row)
                    ledger = rows(read(self.root,LEDGER,optional=True))
                    if any(r['execution_id']==eid for r in ledger): raise FeedbackError('execution_already_recorded',status=409)
                    writes[LEDGER] = csv_bytes(ledger+[row],EXECUTION_FIELDS)
                    confirmed = {**row, 'validation_status':'confirmed_fill','reconciliation_eligible':'yes','canonical_state_applied':'yes',
                        'financial_values_source':'owner_fill_and_ledger_cash','positions_sha256_at_intake':sha(read(self.root,POSITIONS)),
                        'account_state_sha256_at_intake':sha(read(self.root,ACCOUNT))}
                    writes[CONFIRMED] = csv_bytes(rows(read(self.root,CONFIRMED,optional=True))+[confirmed],CONFIRMED_FIELDS)
                    recon = {field:'' for field in RECONCILIATION_FIELDS}
                    recon.update(execution_id=eid,ticker=f['ticker'],execution_status=row['order_status'],reconciliation_status='applied',canonical_state_applied='yes',
                        shares_before=row['shares_before'],actual_shares_filled=row['shares'],shares_after=row['shares_after'],fill_price=row['fill_price'],fees=row['fees'],
                        cash_before=row['cash_before'],cash_before_source='canonical_account_state',calculated_cash_after=row['cash_after'],selected_cash_after=row['cash_after'],
                        cash_reconciliation_difference='0',positions_sha256_before=sha(read(self.root,POSITIONS)),positions_sha256_after=sha(writes[POSITIONS]),
                        account_sha256_before=sha(read(self.root,ACCOUNT)),account_sha256_after=sha(writes[ACCOUNT]),reference_price_timestamp=now.isoformat(),
                        notes='Human facts applied by the account feedback coordinator; public valuation and research are separate.')
                    if changes.get('replacement_proposal'):
                        from replacement_followup import PREFIX
                        recon['notes'] = PREFIX + json.dumps(dict(proposal=changes['replacement_proposal'],
                            decision_sha256=payload['snapshot_id']), sort_keys=True, separators=(',', ':'))
                    writes[RECONCILED] = csv_bytes(rows(read(self.root,RECONCILED,optional=True))+[recon],RECONCILIATION_FIELDS)
                    record['execution_id'] = eid
                    if context is not None:
                        change = context['date_correction']
                        for rel, fields in ((LEDGER, EXECUTION_FIELDS), (CONFIRMED, CONFIRMED_FIELDS)):
                            revised = rows(writes[rel])
                            old_row = next(r for r in revised if r['execution_id'] == change['execution_id'])
                            old_row['fill_date'] = change['corrected_date']
                            old_row['notes'] += '; owner date correction recorded by ' + rid + ': ' + change['expected_date'] + ' -> ' + change['corrected_date']
                            validate_execution_row(old_row)
                            writes[rel] = csv_bytes(revised, fields)
                        # The separate reconciliation audit states what the new
                        # current-ledger delta means; historical cash is unknown.
                        latest = rows(writes[RECONCILED])
                        latest[-1]['cash_before_source'] = 'current_owner_local_ledger_historical_reconciliation'
                        latest[-1]['notes'] += ' Historical fill date retained; balances are the current local-ledger application, not a reconstructed broker history.'
                        writes[RECONCILED] = csv_bytes(latest, RECONCILIATION_FIELDS)
                if status=='account':
                    observation='06_execution_records/dashboard_feedback.local/observations/'+rid+'-v'+str(record['revision'])+'.json'
                    observed=encoded({'record_id':rid,'revision':record['revision'],'observed_at':now.isoformat(),'feedback':f,'correction':record['correction']})
                    writes[observation]=observed
                    if f['inventory_complete']:
                        orders['current_inventory_observation']['source']={'path':observation,'sha256':sha(observed)}
                        if orders.get('broker_balance_observation'):
                            orders['broker_balance_observation']['source'] = orders['current_inventory_observation']['source']
                        writes[ORDERS]=encoded(orders)
                    writes[MANUAL] = encoded(dict(schema_version='phase5r_owner_snapshot_v1',owner_snapshot=True,source_note='Owner confirmed full account',
                        observed_at=now.isoformat(),positions_sha256_before=sha(read(self.root,POSITIONS)),positions_sha256_after=sha(writes[POSITIONS]),
                        account_sha256_before=sha(read(self.root,ACCOUNT)),account_sha256_after=sha(writes[ACCOUNT]),confirmed_execution_sha256=sha(read(self.root,CONFIRMED)) if (self.root/CONFIRMED).exists() else None))
                    manual=json.loads(writes[MANUAL])
                    manual.update(source={'path':observation,'sha256':sha(observed)},correction=record['correction'])
                    if 'chase_statement' in changes:
                        statement = changes['chase_statement']
                        manual.update(observed_at=statement['account_as_of'], recorded_at=now.isoformat(),
                            valuation_basis='manual_ui_observation', chase_statement=statement,
                            source_note=f['notes'])
                    writes[MANUAL]=encoded(manual)
            if f['status']!='skipped': writes.update(self.pending_brief(writes,now))
            if context is not None:
                # Recheck the exact source/account/CSV/record fingerprints at
                # the prepare boundary, after deriving every intended byte.
                self.historical_context(payload, con)
            final = record['stage']
            record['stage'],record['final_stage'] = 'applying',final
            con.execute('INSERT OR REPLACE INTO records VALUES(?,?)',(rid,encoded(record).decode()))
            con.execute('INSERT INTO events(record_id,body) VALUES(?,?)',(rid,encoded(record).decode()))
            con.execute('INSERT INTO requests VALUES(?,?,?,?)',(request_id,body,rid,'prepared'))
            # First publish a planning barrier, including crash during account transition.
            for rel, content in writes.items():
                con.execute('INSERT INTO writes VALUES(?,?,?,?)',(request_id,rel,read(self.root,rel,optional=True),content))
            con.commit()
            self.recover(con)
            result = json.loads(con.execute('SELECT body FROM records WHERE id=?',(rid,)).fetchone()[0])
            self.wake.set()
            return result

    def retry(self, record_id):
        with self.locked(), self.db() as con:
            row = con.execute('SELECT body FROM records WHERE id=?',(record_id,)).fetchone()
            if row is None: raise FeedbackError('record_not_found',status=404)
            r = json.loads(row[0])
            if r.get('research_status') not in {'failed','degraded'}: raise FeedbackError('research_not_retryable',status=409)
            r['research_status']='queued'; r.pop('error',None)
            r['research_requested_at']=datetime.now(ET).isoformat()
            con.execute('UPDATE records SET body=? WHERE id=?',(encoded(r).decode(),record_id)); con.commit()
        self.wake.set()
        return r

    def reviews(self):
        """Analyst work is a separate queue, never a deterministic refresh result."""
        with self.db() as con:
            result = [json.loads(r['body']) for r in con.execute('SELECT body FROM review_requests ORDER BY rowid DESC LIMIT 500')]
        for request in result:
            receipt = request.get('receipt')
            if receipt:
                try:
                    request['receipt_verified'] = sha(read(self.root,receipt['path'])) == receipt['sha256']
                except (FeedbackError,OSError):
                    request['receipt_verified'] = False
        return result

    def request_review(self, payload):
        if not isinstance(payload,dict): raise FeedbackError('invalid_request')
        try: uuid.UUID(payload.get('request_id'))
        except (ValueError,TypeError,AttributeError): raise FeedbackError('invalid_request_id')
        if set(payload) != {'request_id','account_version','snapshot_id','tickers','question'}:
            raise FeedbackError('invalid_review_request')
        question,tickers = payload['question'],payload['tickers']
        if (not isinstance(question,str) or not 5 <= len(question.strip()) <= 2000
                or not isinstance(tickers,list) or len(tickers)>20
                or any(not isinstance(t,str) or SYMBOL.fullmatch(t) is None for t in tickers)
                or len(set(tickers))!=len(tickers)):
            raise FeedbackError('invalid_review_request')
        body = encoded(payload).decode()
        with self.locked(),self.db() as con:
            self.recover(con)
            previous = con.execute('SELECT payload,body FROM review_requests WHERE id=?',(payload['request_id'],)).fetchone()
            if previous:
                if previous['payload'] != body: raise FeedbackError('request_id_reused',status=409)
                return json.loads(previous['body'])
            if payload['account_version'] != version(self.root): raise FeedbackError('account_version_changed',status=409)
            if payload['snapshot_id'] != sha(read(self.root,'04_research/company_research/daily_decision.json')):
                raise FeedbackError('review_snapshot_changed',status=409)
            now = datetime.now(ET).isoformat()
            request = dict(id=payload['request_id'],status='queued',question=question.strip(),tickers=tickers,
                account_version=payload['account_version'],snapshot_id=payload['snapshot_id'],created_at=now,updated_at=now,
                production_effect=False,email_sent=False,trade_placed=False)
            con.execute('INSERT INTO review_requests VALUES(?,?,?)',(request['id'],body,encoded(request).decode()))
            con.execute('INSERT INTO review_events(request_id,body) VALUES(?,?)',(request['id'],encoded(request).decode()))
            con.commit()
            return request

    def review_events(self, request_id):
        with self.db() as con:
            if not con.execute('SELECT 1 FROM review_requests WHERE id=?',(request_id,)).fetchone():
                raise FeedbackError('review_request_not_found',status=404)
            return [json.loads(r['body']) for r in con.execute('SELECT body FROM review_events WHERE request_id=? ORDER BY sequence',(request_id,))]

    @staticmethod
    def _save_review(con, request):
        request['updated_at'] = datetime.now(ET).isoformat()
        body = encoded(request).decode()
        con.execute('UPDATE review_requests SET body=? WHERE id=?',(body,request['id']))
        con.execute('INSERT INTO review_events(request_id,body) VALUES(?,?)',(request['id'],body))
        con.commit()
        return request

    def claim_review(self, request_id, *, rebind_current=False):
        """Local analyst admission; the browser cannot claim or complete a review."""
        with self.research_locked(),self.locked(),self.db() as con:
            self.recover(con)
            row = con.execute('SELECT body FROM review_requests WHERE id=?',(request_id,)).fetchone()
            if not row: raise FeedbackError('review_request_not_found',status=404)
            request = json.loads(row['body'])
            if request['status']=='completed': raise FeedbackError('review_already_completed',status=409)
            current = version(self.root)
            binding = request.get('review_account_version',request['account_version'])
            if current != binding and not rebind_current:
                raise FeedbackError('review_account_changed',{'account_version':current},409)
            snapshot = sha(read(self.root,'04_research/company_research/daily_decision.json'))
            if (request['status']=='running' and request.get('review_account_version')==current
                    and request.get('review_snapshot_id')==snapshot): return request
            request.update(status='running',review_account_version=current,review_snapshot_id=snapshot,
                rebound_from_account_version=binding if current!=binding else None)
            request.pop('receipt',None)
            return self._save_review(con,request)

    def finish_review(self, request_id, status, receipt_path):
        if status not in {'blocked','completed'}: raise FeedbackError('invalid_review_status')
        path = Path(receipt_path)
        if path.is_absolute():
            try: path = path.relative_to(self.root)
            except ValueError: raise FeedbackError('invalid_review_receipt_path')
        relative = path.as_posix()
        if not relative.startswith('08_reviews/analyst_followthrough.local/') or path.suffix!='.json':
            raise FeedbackError('invalid_review_receipt_path')
        with self.research_locked(),self.locked(),self.db() as con:
            self.recover(con)
            row = con.execute('SELECT body FROM review_requests WHERE id=?',(request_id,)).fetchone()
            if not row: raise FeedbackError('review_request_not_found',status=404)
            request = json.loads(row['body'])
            if request['status']=='completed': raise FeedbackError('review_already_completed',status=409)
            if request['status']!='running': raise FeedbackError('review_must_be_claimed',status=409)
            raw = read(self.root,relative)
            receipt = json.loads(raw)
            summary = receipt.get('summary') if isinstance(receipt,dict) else None
            if (not isinstance(receipt,dict) or receipt.get('schema_version')!='equity_dashboard_review_receipt_v1'
                    or receipt.get('request_id')!=request_id
                    or receipt.get('account_version')!=request['review_account_version']
                    or receipt.get('analysis_completed') is not (status=='completed')
                    or not isinstance(summary,str) or not 1 <= len(summary.strip()) <= 2000
                    or receipt.get('email_sent') is not False or receipt.get('trade_placed') is not False):
                raise FeedbackError('invalid_analyst_review_receipt')
            def valid_lines(value):
                return (isinstance(value,list) and 0<len(value)<=20
                        and all(isinstance(v,str) and 0<len(v.strip())<=2000 for v in value))
            if status=='completed':
                if version(self.root)!=request['review_account_version']:
                    request.update(status='blocked',blocker='account_changed_during_review',
                        rejected_receipt={'path':relative,'sha256':sha(raw)})
                    self._save_review(con,request)
                    raise FeedbackError('review_account_changed',status=409)
                decision_raw = read(self.root,'04_research/company_research/daily_decision.json')
                if receipt.get('decision_sha256')!=sha(decision_raw) or not valid_lines(receipt.get('conclusions')):
                    raise FeedbackError('review_conclusion_or_decision_unverified')
                sources = receipt.get('sources')
                if (not isinstance(sources,list) or not 0<len(sources)<=50
                        or any(not isinstance(s,dict) or set(s)!={'path','sha256'} or not isinstance(s['path'],str)
                               or not isinstance(s['sha256'],str) for s in sources)):
                    raise FeedbackError('review_sources_unverified')
                if any(sha(read(self.root,s['path']))!=s['sha256'] for s in sources):
                    raise FeedbackError('review_sources_unverified')
                decision = json.loads(decision_raw)
                hashes = decision.get('workflow_integrity',{}).get('input_hashes',{})
                from workflow_integrity import WORKFLOW_INPUTS
                if (not isinstance(hashes,dict) or set(hashes)!=WORKFLOW_INPUTS
                        or any(hashes[p]!=(sha(read(self.root,p)) if (self.root/p).exists() else None) for p in WORKFLOW_INPUTS)):
                    raise FeedbackError('review_publication_unverified',status=409)
                try: verify_publication(self.root,decision)
                except (OSError,ValueError,KeyError,TypeError,InvalidOperation):
                    raise FeedbackError('review_publication_unverified',status=409)
            elif not valid_lines(receipt.get('dependencies')):
                raise FeedbackError('review_dependencies_required')
            request.update(status=status,receipt=dict(path=relative,sha256=sha(raw),summary=summary.strip()))
            request.pop('blocker',None)
            return self._save_review(con,request)

    def work_once(self):
        # Read the durable outbox without taking the long research locks. This
        # delays research only; saved facts and preview/submit remain available.
        # Prepared writes and interrupted runs bypass the quiet window so their
        # existing recovery path is never delayed by newer owner reports.
        with self.db() as con:
            prepared = con.execute("SELECT 1 FROM requests WHERE state='prepared' LIMIT 1").fetchone()
            queued = [json.loads(r[0]) for r in con.execute('SELECT body FROM records')]
        queued = [r for r in queued if r['research_status'] in {'queued','running'}
                  and r['stage'] in {'pending','applied'}]
        if not prepared and self.intake_waiting(queued):
            return False
        with self.research_locked():
            with self.locked(), self.db() as con:
                self.recover(con)
                pending = [json.loads(r[0]) for r in con.execute('SELECT body FROM records')]
                pending = [r for r in pending if r['research_status'] in {'queued','running'} and r['stage'] in {'pending','applied'}]
                if not pending: return False
                if not prepared and self.intake_waiting(pending): return False
                for r in pending:
                    r['research_status']='running'
                    con.execute('UPDATE records SET body=? WHERE id=?',(encoded(r).decode(),r['id']))
                con.commit()
                bound_version=input_version(self.root)
                tickers = {r['ticker'] for r in rows(read(self.root,POSITIONS))}
            if not self.refresh: return False
            log = self.root / '00_project_control/run_logs/account_feedback_refresh.local.log'
            log.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
            # Only the existing public research pipeline; no sender or broker.
            script = self.root / '09_scripts/equity_research/run_daily_refresh.py'
            markets = {r['ticker'] for r in rows(read(self.root,MARKET,optional=True)) if r.get('data_quality_label')=='ok'}
            mode = 'reuse_validated_snapshot' if tickers <= markets else 'fetch'
            started=datetime.now(ET).replace(microsecond=0)
            try:
                with log.open('ab') as handle:
                    log.chmod(0o600)
                    if mode=='reuse_validated_snapshot':
                        projection=subprocess.run([sys.executable,str(script.with_name('run_full_universe_market_data.py')),
                            '--recompose-current-coverage','--no-lock'],cwd=self.root,stdout=handle,stderr=subprocess.STDOUT,timeout=60)
                        if projection.returncode: mode='fetch'
                    launcher=Path('/Users/messssi/Library/Application Support/EquityResearch/bin/dailyrefresh_launcher.py')
                    command=([sys.executable,str(launcher),'--feedback-refresh','--market-snapshot-mode',mode]
                        if self.root==Path('/Users/messssi/LocalRuntime/equity') else [sys.executable,str(script),'--run','--no-lock','--market-snapshot-mode',mode])
                    completed = subprocess.run(command,cwd=self.root,
                                               stdout=handle,stderr=subprocess.STDOUT,timeout=1800)
            except (OSError,ValueError,KeyError,TypeError,InvalidOperation,subprocess.TimeoutExpired):
                completed=None
            with self.locked(), self.db() as con:
                try:
                    if completed is None: raise ValueError('research_refresh_failed')
                    refresh_path = self.root / '00_project_control/run_logs/daily_refresh_state.local.json'
                    state = json.loads(refresh_path.read_text())
                    d = json.loads(read(self.root,'04_research/company_research/daily_decision.json'))
                    hashes = d.get('workflow_integrity',{}).get('input_hashes',{})
                    bound = all(hashes.get(p)==sha(read(self.root,p)) for p in (ACCOUNT,POSITIONS,ORDERS,PENDING))
                    if not bound or state.get('email_attempted') is not False or datetime.fromisoformat(state['started_at'])<started:
                        raise ValueError('refresh_publication_not_bound')
                    validate_account_publication(d,self.root)
                    verify_publication(self.root,d)
                    outcome = 'passed' if completed.returncode==0 and state.get('outcome')=='passed' else 'failed' if state.get('hard_failures') or state.get('decision_created') is not True else 'degraded'
                    error = None if outcome=='passed' else 'public_research_degraded'
                except (OSError,ValueError,KeyError,TypeError,InvalidOperation):
                    outcome,error = 'failed','research_refresh_failed'
                changed=input_version(self.root)!=bound_version
                selected={r['id'] for r in pending}
                for row in con.execute('SELECT body FROM records').fetchall():
                    r=json.loads(row[0])
                    # A successful latest-account publication covers subsequent
                    # entries too. Never overwrite a newer revision with a stale
                    # copy captured before the child ran.
                    if r['stage'] not in {'pending','applied'} or r['research_status'] not in {'queued','running'}: continue
                    if outcome!='passed' and r['id'] not in selected: continue
                    if outcome!='passed' and changed:
                        r['research_status'],r['error']='queued',None
                    else:
                        r['research_status'],r['research_completed_at'],r['error']=outcome,datetime.now(ET).isoformat(),error
                    con.execute('UPDATE records SET body=? WHERE id=?',(encoded(r).decode(),r['id']))
                    con.execute('INSERT INTO events(record_id,body) VALUES(?,?)',(r['id'],encoded(r).decode()))
                con.commit()
                return True

    def intake_waiting(self, records):
        if not records or any(r['research_status']=='running' for r in records):
            return False
        try:
            stamps=[datetime.fromisoformat(r.get('research_requested_at',r['recorded_at'])) for r in records]
            current=datetime.now(ET)
            newest=(current-max(stamps)).total_seconds()
            oldest=(current-min(stamps)).total_seconds()
            return (0 <= newest < self.intake_quiet_seconds
                    and 0 <= oldest < INTAKE_MAX_BATCH_SECONDS)
        except (TypeError,ValueError):
            return False  # Invalid clocks cannot create an unbounded deferral.

    def worker(self):
        while True:
            self.wake.wait(15); self.wake.clear()
            try: self.work_once()
            except (FeedbackError,OSError,sqlite3.Error): pass  # Retain outbox; retry after lock release/restart.
