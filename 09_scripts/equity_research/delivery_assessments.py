"""Purpose-bound daily briefs and explicit action/research-priority alerts.

This contract does not create investment eligibility, alter account facts or send
mail. Callers retain the existing publication, delivery and execution fences.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import date, datetime, time, timedelta
import hashlib
import html
import json
from pathlib import Path
import re

from daily_common import (ET, ExclusiveFileLock, atomic_write_json, canonical_sha256,
    is_us_market_session_date, read_json, sha256_file)
from investment_plans import regular_close
from opportunity_contract import AUTHORITY, inside, require, validate_receipts
from workflow_evaluation import aware

CONFIG_REL = Path('00_project_control/active_production_config.json')
STORE_REL = Path('04_research/company_research/priority_reviews.local.json')
PRIORITY_STORE_REL = STORE_REL
PRIORITY_BASE = Path('04_research/company_research/priority_reviews.local')
DECISION_REL = Path('04_research/company_research/daily_decision.json')
ARCHIVE_REL = Path('07_automation/email_delivery/sent_decisions.local')
REFRESH_REL = Path('00_project_control/run_logs/daily_refresh_state.local.json')
PURPOSE_MARKER = 'delivery_purpose_v1='
MEANING_MARKER = 'action_priority_v1='
HEX = re.compile(r'[a-f0-9]{64}')
TICKER = re.compile(r'[A-Z][A-Z0-9.\-]{0,9}')
MODES = {'scheduled_brief', 'intraday_alert', 'risk_review_alert'}
RISK_DELIVERY_SCHEMA = 'equity_risk_review_delivery_v1'
STATUS_BRIEF_SCHEMA = 'equity_mandatory_status_brief_v2'
STATUS_BRIEF_SCHEMAS = {'equity_mandatory_status_brief_v1', STATUS_BRIEF_SCHEMA}
RISK_MEANING_MARKER = 'risk_review_v1='
PRIORITY_INPUTS = (
    '03_source_data/equity_research/market_data_snapshot.csv',
    '05_risk_and_positions/current_account_state.local.json',
    '05_risk_and_positions/current_positions.local.csv',
    '05_risk_and_positions/current_open_orders.local.json',
    '05_risk_and_positions/investment_plans.local.json',
    '04_research/company_research/thesis_dossiers.local.json',
    '04_data/equity_research/valuation_research_inputs.local.json',
    '04_data/equity_research/company_valuation_admissions.local.json',
    '03_source_data/equity_research/official_news_events.local.json',
    '03_source_data/equity_research/official_news_status.local.json',
    '03_source_data/equity_research/earnings_events.local.json',
    '03_source_data/equity_research/earnings_events_status.local.json',
)
REQUIRED_PRIORITY_INPUTS = set(PRIORITY_INPUTS[:6])
CLOCK_CODES = {'review_due', 'scheduled_company_review_due', 'company_model_requires_reassessment',
    'company_review_requires_reassessment', 'maintained_company_research_incomplete',
    'order_snapshot_requires_recheck', 'expired_pending_verification', 'time_exit_due_pending_verification'}


def _text(value, maximum=1600):
    require(isinstance(value, str) and bool(value.strip()) and len(value) <= maximum,
        'priority_review_text_invalid')
    return ' '.join(value.split())


def delivery_policy_context(root: Path) -> dict:
    n = read_json(root / CONFIG_REL, {}).get('notifications', {})
    p = {'effective_from': n.get('delivery_assessment_effective_from'),
        'mandatory_daily_briefs': n.get('mandatory_daily_briefs') is True,
        'intraday_alerts_enabled': n.get('intraday_alerts_enabled') is True}
    return {'schema_version': 'equity_assessment_delivery_policy_v1', **p,
        'policy_sha256': canonical_sha256(p)}


def _source_meaning(relative: str, raw: bytes, *, root: Path, current: datetime):
    """Ignore only explicitly named collection clocks, never economic fields."""
    if relative.endswith('official_news_events.local.json'):
        value = json.loads(raw)
        return {'schema_version': value.get('schema_version'),
            'events': [{k: v for k, v in e.items() if k != 'last_seen_at'} for e in value.get('events', [])]}
    if relative.endswith('official_news_status.local.json'):
        value = json.loads(raw)
        keys = ('source_id', 'ticker', 'required', 'last_attempt_status', 'reason',
            'observed_event_count')
        events_path = root / '03_source_data/equity_research/official_news_events.local.json'
        require(events_path.is_file() and value.get('events_sha256') == canonical_sha256(read_json(events_path)),
            'priority_news_current_events_unverified')
        return {'manifest_sha256': value.get('manifest_sha256'),
            'sources': [{k: e.get(k) for k in keys} for e in value.get('sources', [])]}
    if relative.endswith('earnings_events.local.json'):
        # The index contains immutable scan references, not inline date rows.
        # Validate their source bytes before comparing the latest logical row
        # for each date; an identical repoll must not invalidate a review.
        from earnings_events import validated_scans
        dates = {}
        for scan in validated_scans(root, current=current):
            for row in scan.get('dates', []):
                dates[row['date']] = {**{k: row.get(k) for k in ('status', 'reason', 'quarantine')},
                    'events': _calendar_priority_events(row.get('events', []))}
        return {'schema_version': json.loads(raw).get('schema_version'), 'latest_dates': dates}
    if relative.endswith('earnings_events_status.local.json'):
        value = json.loads(raw)
        coverage = value.get('coverage', {})
        return {'status': value.get('status'),
            'coverage': {k: coverage.get(k) for k in ('status', 'scope', 'horizon_start', 'horizon_end',
                'days_requested', 'days_verified', 'failed_dates', 'full_market_coverage', 'issuer_confirmation')},
            'events': _calendar_priority_events(value.get('events', []),
                ignore={'last_observed_at', 'sources'})}
    return hashlib.sha256(raw).hexdigest()


def _calendar_priority_events(events: list, *, ignore=frozenset()) -> list:
    """Ignore provider ordering only after validated_scans checks original rows.

    row_sha256 remains effective: changes to market cap, earnings expectations,
    estimate count or any other original company field require reassessment.
    Quarantined rows and actual schedule/review state are not normalized away.
    """
    return sorted([{k: v for k, v in event.items() if k not in {'row_index', *ignore}}
        for event in events], key=lambda event: (str(event.get('event_id')), canonical_sha256(event)))


def priority_input_bindings(root: Path, *, current: datetime) -> dict:
    result = {}
    for relative in PRIORITY_INPUTS:
        path = root / relative
        if not path.is_file():
            require(relative not in REQUIRED_PRIORITY_INPUTS, 'priority_current_input_missing')
            result[relative] = None
            continue
        raw = path.read_bytes()
        result[relative] = {'sha256': hashlib.sha256(raw).hexdigest(),
            'meaning_sha256': canonical_sha256(_source_meaning(relative, raw, root=root, current=current))}
    return result


def _bindings_meaning(bindings):
    return {path: value['meaning_sha256'] if value else None for path, value in bindings.items()}


def _priority_meaning(entries):
    return [{'ticker': e['ticker'], 'reason': ' '.join(e['reason'].split()),
        'next_step': ' '.join(e['next_step'].split())} for e in entries]


def _validate_reviewed_event(entry, *, root, reviewed, retained=False):
    """Bind the analyst's selection to the issuer and actual retained event."""
    if 'material_event' not in entry:
        return
    event = entry['material_event']
    require(isinstance(event, dict) and set(event) == {'event_id', 'source_sha256', 'assumption', 'materiality'}
            and all(isinstance(value, str) for value in event.values())
            and HEX.fullmatch(event['source_sha256'])
            and event['materiality'] in {'informational', 'material', 'critical'}
            and event['assumption'] in {'customer_credit', 'customer_concentration', 'revenue_growth',
                'unit_economics', 'cash_conversion', 'balance_sheet', 'capital_structure', 'valuation',
                'earnings_expectations', 'guidance', 'regulatory_risk', 'business_model'}
            and len((entry['reason'] + ' ' + entry['next_step']).split()) <= 65,
            'priority_event_selector_invalid')
    sources = [s for s in entry['sources'] if s['sha256'] == event['source_sha256']]
    require(len(sources) == 1, 'priority_event_source_unbound')
    source, ticker, identity = sources[0], entry['ticker'], event['event_id']
    raw = inside(root, source['path']).read_bytes()
    require(hashlib.sha256(raw).hexdigest() == source['sha256'], 'priority_event_source_changed')
    # For a filing, the issuer's accession survives a new local byte encoding.
    if retained:
        require(source['path'] == str(PRIORITY_BASE / 'inputs' / source['sha256']),
                'priority_event_not_retained')
    locator = source.get('original_locator') if retained else source['path']
    if re.fullmatch(r'[0-9]{10}-[0-9]{2}-[0-9]{6}', identity):
        require(isinstance(locator, str) and '..' not in Path(locator).parts and raw.strip()
                and locator.startswith('02_filings/issuer_filings/' + ticker + '/' + identity + '/')
                and locator.endswith('/primary_document.raw'), 'priority_filing_event_unbound')
        return
    require(HEX.fullmatch(identity), 'priority_event_identity_invalid')
    document = json.loads(raw)
    require(locator == '03_source_data/equity_research/official_news_events.local.json'
            and isinstance(document, dict) and document.get('schema_version') == 'phase5r_official_news_events_v1'
            and isinstance(document.get('events'), list), 'priority_event_document_invalid')
    matches = [r for r in document.get('events', []) if isinstance(r, dict)
               and r.get('ticker') == ticker and r.get('event_id') == identity]
    require(len(matches) == 1, 'priority_issuer_event_unbound')
    row = matches[0]
    from thesis_evidence import substantive_news
    require(row.get('source_type') == 'official_issuer_announcement'
            and row.get('review_required') is True and row.get('title') and substantive_news(row)
            and isinstance(row.get('url'), str) and row['url'].startswith('https://')
            and hashlib.sha256((ticker + '\n' + row['url']).encode()).hexdigest() == identity
            and aware(row['published_at']) <= aware(source['available_at']) <= reviewed,
            'priority_issuer_event_invalid')


def _priority_store(root: Path, current: datetime) -> dict:
    value = read_json(root / STORE_REL, {'schema_version': 'equity_priority_review_store_v1',
        'records': [], **AUTHORITY})
    require(value.get('schema_version') == 'equity_priority_review_store_v1'
        and all(value.get(k) is False for k in AUTHORITY), 'priority_store_invalid')
    previous, last = '', None
    for version, record in enumerate(value.get('records', []), 1):
        stamp = aware(record['recorded_at'])
        require(record['version'] == version and record['previous_hash'] == previous
            and record['record_sha256'] == canonical_sha256({k: v for k, v in record.items() if k != 'record_sha256'})
            and (last is None or last <= stamp) and stamp <= current
            and all(record.get(k) is False for k in AUTHORITY), 'priority_history_invalid')
        require(aware(record['reviewed_at']) <= stamp, 'priority_history_clock_invalid')
        for entry in record['entries']:
            validate_receipts(entry['sources'], root=root, current=aware(record['reviewed_at']))
            _validate_reviewed_event(entry, root=root, reviewed=aware(record['reviewed_at']), retained=True)
        previous, last = record['record_sha256'], stamp
    return value


def validate_priority_proposal(root: Path, proposal: dict, *, current: datetime) -> dict:
    require(proposal.get('schema_version') == 'equity_research_priority_review_v1'
        and all(proposal.get(k) is False for k in AUTHORITY), 'priority_proposal_authority_invalid')
    reviewed, next_review = aware(proposal['reviewed_at']), aware(proposal['next_review_at'])
    require(reviewed <= current < next_review <= reviewed + timedelta(hours=48), 'priority_review_clock_invalid')
    _text(proposal.get('reviewer'), 160)
    require(proposal.get('change_basis') in {'new_primary_evidence', 'completed_analysis', 'risk_reassessment',
        'source_bound_event_change', 'unchanged_review'}, 'priority_review_basis_invalid')
    from decision_summary import presentation_issue, validate_priority_entry
    require(not presentation_issue(_text(proposal.get('review_summary'))), 'priority_review_summary_unreadable')
    entries = proposal.get('entries')
    require(isinstance(entries, list) and 1 <= len(entries) <= 3, 'priority_review_entries_invalid')
    require(len({e.get('ticker') for e in entries}) == len(entries), 'priority_review_duplicate_ticker')
    for entry in entries:
        require(TICKER.fullmatch(str(entry.get('ticker', ''))), 'priority_review_ticker_invalid')
        _text(entry.get('reason')); _text(entry.get('next_step'))
        orders = read_json(root / '05_risk_and_positions/current_open_orders.local.json', {}).get('orders', [])
        validate_priority_entry(entry, orders)
        if 'held_research' in entry:
            from held_research_followthrough import validate_held_review
            validate_held_review(entry)
        validate_receipts(entry.get('sources'), root=root, current=reviewed)
        _validate_reviewed_event(entry, root=root, reviewed=reviewed)
    require(HEX.fullmatch(str(proposal.get('basis_decision_sha256', '')))
        and sha256_file(root / DECISION_REL) == proposal['basis_decision_sha256'], 'priority_basis_decision_changed')
    priority_input_bindings(root, current=current)
    return proposal


def _retain(root: Path, source: dict) -> dict:
    raw = inside(root, source['path']).read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    require(digest == source['sha256'], 'priority_source_changed_before_admission')
    path = PRIORITY_BASE / 'inputs' / digest
    dest = root / path
    if dest.exists():
        require(sha256_file(dest) == digest, 'priority_retained_source_corrupt')
    else:
        dest.parent.mkdir(parents=True, exist_ok=True)
        with dest.open('xb') as stream:
            stream.write(raw); stream.flush()
            import os
            os.fsync(stream.fileno())
    return {**source, 'path': str(path), 'original_locator': source['path']}


def apply_priority_review(root: Path, proposal: dict, *, current: datetime, apply=False) -> dict:
    """Caller owns runtime/pipeline locks; this writer serializes its own store."""
    with ExclusiveFileLock(root / PRIORITY_BASE / 'store.lock'):
        old = _priority_store(root, current)
        proposal_hash = canonical_sha256(proposal)
        accepted = next((record for record in old['records'] if record.get('proposal_sha256') == proposal_hash), None)
        if accepted:
            return {'status': 'already_recorded', 'record_sha256': accepted['record_sha256'], **AUTHORITY}
        validate_priority_proposal(root, proposal, current=current)
        previous = old['records'][-1] if old['records'] else None
        if not apply:
            return {'status': 'validated', **AUTHORITY}
        record = deepcopy(proposal)
        for entry in record['entries']:
            entry['sources'] = [_retain(root, source) for source in entry['sources']]
        record.update(version=len(old['records']) + 1, previous_hash=previous['record_sha256'] if previous else '',
            recorded_at=current.isoformat(), proposal_sha256=proposal_hash,
            input_bindings=priority_input_bindings(root, current=current))
        record['record_sha256'] = canonical_sha256(record)
        new = {**deepcopy(old), 'records': [*old['records'], record]}
        require(read_json(root / STORE_REL, old) == old, 'priority_store_changed_before_publication')
        atomic_write_json(root / PRIORITY_BASE / 'history' / (record['record_sha256'] + '.json'), record)
        atomic_write_json(root / STORE_REL, new)
        return {'status': 'recorded', 'record_sha256': record['record_sha256'], 'version': record['version'], **AUTHORITY}


def priority_review_context(root: Path, current: datetime) -> dict:
    base = {'schema_version': 'equity_priority_review_context_v1', 'entries': [], **AUTHORITY}
    try:
        store = _priority_store(root, current)
        if not store['records']:
            return {**base, 'status': 'absent'}
        record = store['records'][-1]
        context = {**base, 'record_sha256': record['record_sha256'], 'version': record['version'],
            'reviewed_at': record['reviewed_at'], 'next_review_at': record['next_review_at'],
            'basis_decision_sha256': record['basis_decision_sha256'], 'change_basis': record['change_basis'],
            'review_summary': record['review_summary'], 'entries': deepcopy(record['entries']),
            'priority_meaning_sha256': canonical_sha256(_priority_meaning(record['entries']))}
        if current >= aware(record['next_review_at']):
            return {**context, 'status': 'review_due'}
        original = record['input_bindings']
        latest = priority_input_bindings(root, current=current)
        if _bindings_meaning(original) != _bindings_meaning(latest):
            from execution_common import allocation_policy_migration_equivalence
            from migrate_allocation_policy import ACCOUNT, POSITIONS
            changed = {key for key, value in _bindings_meaning(latest).items()
                       if _bindings_meaning(original).get(key) != value}
            # Only the outstanding ticket check survives a *proven* policy-only
            # rebind. The prior investment recommendation is still stale.
            if (changed == {ACCOUNT} and original.get(ACCOUNT)
                    and allocation_policy_migration_equivalence(root,
                        expected_account_sha256=original[ACCOUNT]['sha256'],
                        current_account_sha256=latest[ACCOUNT]['sha256'],
                        current_positions_sha256=latest[POSITIONS]['sha256'],
                        current_account_last_updated=read_json(root / ACCOUNT).get('last_updated')) is True):
                context['order_review_basis'] = 'verified_policy_only_migration'
            return {**context, 'status': 'inputs_changed'}
        return {**context, 'status': 'current'}
    except (ValueError, KeyError, TypeError, OSError):
        return {**base, 'status': 'unverified'}


def validate_priority_context(decision: dict, *, root: Path, current: datetime) -> None:
    require(decision.get('analyst_priority_review') == priority_review_context(root, current),
        'published_priority_review_changed')


def market_session_open(current: datetime) -> bool:
    local = current.astimezone(ET)
    return (is_us_market_session_date(local.date())
        and datetime.combine(local.date(), time(9, 30), ET) <= local < regular_close(local.date().isoformat()))


def _actions(decision: dict) -> list:
    result = []
    ignored = {'account_value', 'portfolio_weight_before', 'portfolio_weight_after', 'cash_before',
        'estimated_cash_after', 'price_basis', 'cost_assumption'}
    for row in decision.get('capital_decision', {}).get('decisions', []):
        draft = row.get('order_draft')
        if not draft or row.get('decision') not in {'ACTIONABLE_BUY', 'ACTIONABLE_ADD', 'REDUCE_REVIEW', 'EXIT_REVIEW'}:
            continue
        require(float(row.get('shares', 0)) > 0, 'alert_positive_draft_quantity_missing')
        result.append({'ticker': row['ticker'], 'decision': row['decision'], 'shares': row['shares'],
            'order_draft': {k: v for k, v in draft.items() if k not in ignored},
            'strategy_source': row.get('strategy_source')})
    return sorted(result, key=lambda row: row['ticker'])


def advice_projection(decision: dict) -> dict:
    if 'decision_summary' in decision:
        return {'actions': _actions(decision), **decision['decision_summary']['signals']}
    priority = decision.get('analyst_priority_review', {})
    return {'actions': _actions(decision), 'priority': _priority_meaning(priority.get('entries', []))
        if priority.get('status') == 'current' else []}


def advice_meaning_key(decision: dict) -> str:
    return MEANING_MARKER + canonical_sha256(advice_projection(decision))


def _receipt_rows(rows, current):
    from delivery_continuity import RECEIPTS
    result = []
    for index, row in enumerate(rows):
        if row.get('status') not in RECEIPTS:
            continue
        try:
            stamp = aware(row['timestamp'])
            if stamp <= current:
                result.append((stamp, index, row))
        except (ValueError, KeyError, TypeError):
            continue
    return sorted(result, key=lambda r: (r[0], r[1]))


def _attempt(row):
    digests = tuple(row.get(k, '') for k in ('decision_sha256', 'brief_text_sha256', 'brief_html_sha256'))
    if not all(HEX.fullmatch(digest) for digest in digests):
        return None
    scope = tuple(p for p in row.get('reason', '').split(';') if p.startswith((PURPOSE_MARKER, 'scheduled_slot=', 'owner_request_sha256=')))
    prefix = row.get('status', '').removesuffix('send_claimed').removesuffix('sent')
    return (prefix, *digests, scope)


def _pending_delivery(rows, current):
    receipts = _receipt_rows(rows, current)
    today = current.astimezone(ET).date()
    for index, (stamp, _, row) in enumerate(receipts):
        if stamp.astimezone(ET).date() != today and row.get('cycle_date') != today.isoformat():
            continue
        if str(row['status']).endswith('delivery_unknown'):
            return 'delivery_unknown'
        if str(row['status']).endswith('send_claimed') and not (_attempt(row) is not None and any(
            str(later['status']).endswith('sent') and _attempt(later) == _attempt(row)
            for _, _, later in receipts[index + 1:])):
            return 'send_claimed'
    return None


def _archived_receipt_baseline(row: dict, *, root: Path) -> dict:
    digest = row.get('decision_sha256', '')
    if not HEX.fullmatch(digest):
        return {'status': 'unverified', 'receipt_sha256': canonical_sha256(row)}
    try:
        raw = (root / ARCHIVE_REL / (digest + '.json')).read_bytes()
        require(hashlib.sha256(raw).hexdigest() == digest, 'baseline_archive_hash_mismatch')
        old = json.loads(raw)
        bodies = []
        for key, suffix in (('brief_text_sha256', '.txt'), ('brief_html_sha256', '.html')):
            body_digest = row.get(key, '')
            require(HEX.fullmatch(body_digest), 'baseline_body_digest_missing')
            body = (root / ARCHIVE_REL / (body_digest + suffix)).read_bytes()
            require(hashlib.sha256(body).hexdigest() == body_digest, 'baseline_body_hash_mismatch')
            bodies.append(body.decode('utf-8'))
        if old.get('schema_version') == RISK_DELIVERY_SCHEMA:
            validate_risk_review_envelope(old)
            require(tuple(bodies) == render_risk_review_alert(old)[1:], 'baseline_risk_render_mismatch')
            return {'status': 'risk_only', 'receipt_sha256': canonical_sha256(row),
                'decision_sha256': digest}
        if old.get('schema_version') in STATUS_BRIEF_SCHEMAS:
            # Presentation may evolve; exact older archived bodies still bind
            # the original advice chain. Never regenerate or rewrite history.
            accepted = [render_failure_brief(old)[1:]]
            if old['schema_version'] != STATUS_BRIEF_SCHEMA and old['failure_reason'] == 'capital_decision_inputs_changed_recompose_required':
                accepted.append(_render_failure_brief(old, historical_capital_copy=True)[1:])
            if old['schema_version'] != STATUS_BRIEF_SCHEMA and 'household_planning' not in old:
                accepted.extend((_render_prior_failure_cards(old)[1:], _render_legacy_failure_brief(old)[1:]))
            require(tuple(bodies) in accepted, 'baseline_status_render_mismatch')
            return {'status': 'status_only', 'receipt_sha256': canonical_sha256(row)}
        projection = advice_projection(old)
        if old.get('delivery_assessment'):
            validate_envelope(old)
            require(tuple(bodies) == render_intraday_alert(old)[1:], 'baseline_alert_render_mismatch')
            canonical_digest = old['delivery_assessment']['canonical_decision_sha256']
            canonical = (root / ARCHIVE_REL / (canonical_digest + '.json')).read_bytes()
            require(hashlib.sha256(canonical).hexdigest() == canonical_digest
                and canonical_sha256(json.loads(canonical)) == old['delivery_assessment']['canonical_content_sha256'],
                'baseline_alert_canonical_reference_unverified')
        elif 'decision_summary' in old:
            from email_brief import render_email
            require(tuple(bodies) == render_email(old)[1:], 'baseline_summary_render_mismatch')
        else:
            from attention_email import displayed_action
            text, document = bodies
            document_text = ' '.join(html.unescape(re.sub(r'<[^>]+>', '', document)).split())
            displayed = lambda value: value in text and ' '.join(value.split()) in document_text
            for action in projection['actions']:
                candidate = next(r for r in old['capital_decision']['decisions'] if r['ticker'] == action['ticker'])
                label, required_lines = displayed_action(old, candidate)
                require(displayed(label) and all(displayed(line) for line in required_lines),
                    'baseline_action_not_displayed')
            if not all(displayed(entry['ticker']) and displayed(entry['reason']) and displayed(entry['next_step'])
                    for entry in projection['priority']):
                projection['priority'] = []
        return {'status': 'verified', 'receipt_sha256': canonical_sha256(row),
            'decision_sha256': digest, 'projection': projection, 'prior_text_sha256': row['brief_text_sha256']}
    except (OSError, ValueError, KeyError, TypeError):
        return {'status': 'unverified', 'receipt_sha256': canonical_sha256(row)}


def latest_receipt_baseline(rows, *, root: Path, current: datetime) -> dict:
    receipts = _receipt_rows(rows, current)
    if not receipts:
        return {'status': 'absent'}
    latest = canonical_sha256(receipts[-1][2])
    # A truthful status-only checkpoint does not retract or acknowledge any
    # prior economic advice. Verify every contiguous status archive, then use
    # the immediately preceding substantive receipt; never search all history
    # for matching advice or step past an unverified/unknown delivery.
    for index in range(len(receipts) - 1, -1, -1):
        row = receipts[index][2]
        if str(row.get('status', '')).endswith('send_claimed') and _attempt(row) is not None and any(
                str(later['status']).endswith('sent') and _attempt(later) == _attempt(row)
                for _, _, later in receipts[index + 1:]):
            continue
        if not str(row.get('status', '')).endswith('sent'):
            return {'status': 'unverified', 'receipt_sha256': latest}
        baseline = _archived_receipt_baseline(row, root=root)
        if baseline['status'] in {'status_only', 'risk_only'}:
            continue
        return {**baseline, 'advice_receipt_sha256': baseline['receipt_sha256'], 'receipt_sha256': latest}
    return {'status': 'absent', 'receipt_sha256': latest}


def validate_current_publication(decision: dict, *, root: Path, current: datetime):
    from workflow_integrity import validate_published_workflow
    validate_published_workflow(decision, root=root, current=current)
    validate_priority_context(decision, root=root, current=current)


def _delivered_canonical(root: Path, baseline: dict) -> dict:
    digest = baseline.get('decision_sha256')
    path = inside(root, str(ARCHIVE_REL / (str(digest) + '.json')))
    require(sha256_file(path) == digest, 'retained_instruction_archive_changed')
    delivered = json.loads(path.read_bytes())
    if delivered.get('delivery_assessment'):
        envelope = validate_envelope(delivered)
        digest = envelope['canonical_decision_sha256']
        path = inside(root, str(ARCHIVE_REL / (digest + '.json')))
        require(sha256_file(path) == digest, 'retained_instruction_canonical_archive_changed')
        delivered = json.loads(path.read_bytes())
    return delivered


def _economic_rejection_changed(decision: dict, row: dict, baseline: dict, *, root: Path) -> bool:
    """Canonical economic failures with changed evidence are not mere expiry."""
    from capital_decision import CONDITION_FAILURES, INPUTS
    from plan_source_resolutions import proof_hashes
    if not any(reason in CONDITION_FAILURES for reason in row.get('reasons', [])):
        return False
    delivered = _delivered_canonical(root, baseline)
    before = delivered.get('capital_decision', {}).get('source_bindings', {})
    after = decision.get('capital_decision', {}).get('source_bindings', {})
    return (set(before) == set(after) == INPUTS | set(proof_hashes(root)) and any(before[path] != after[path] for path in before
        if path != '07_automation/email_delivery/daily_delivery_ledger.csv'))


def _retained_instruction_only(decision: dict, ticker: str, prior: dict, baseline: dict,
                               *, root: Path, current: datetime) -> bool:
    """A receipt-bound quantity hold is not a withdrawal of delivered advice."""
    code = 'earlier_instruction_execution_unreconciled'
    allowed = CLOCK_CODES | {code}
    contract = decision.get('capital_decision', {})
    row = next((row for row in contract.get('decisions', []) if row.get('ticker') == ticker), {})
    blockers = set(row.get('blockers', []))
    if (code not in blockers or not blockers <= allowed or decision.get('account_conflicts')
            or not set(contract.get('global_blockers', [])) <= allowed
            or not set(decision.get('workflow_integrity', {}).get('global_blockers', [])) <= allowed
            or row.get('order_draft') is not None or row.get('shares') != 0):
        return False
    delivered = _delivered_canonical(root, baseline)
    # Real valuation/entry failures can live in reasons rather than additional
    # blocker codes. Quiet only the proven ledger-only continuation case.
    prior_bindings = delivered.get('capital_decision', {}).get('source_bindings', {})
    current_bindings = contract.get('source_bindings', {})
    if (not prior_bindings or set(prior_bindings) != set(current_bindings)
            or any(prior_bindings[p] != current_bindings[p] for p in prior_bindings
                   if p != '07_automation/email_delivery/daily_delivery_ledger.csv')
            or delivered.get('workflow_integrity', {}).get('input_hashes')
                != decision.get('workflow_integrity', {}).get('input_hashes')
            or delivered.get('account_input_version') != decision.get('account_input_version')):
        return False
    from delivery_followthrough import validate_followthrough
    context = decision.get('delivery_followthrough', {})
    # Independently rebuild from the exact archived bodies and unchanged
    # account records. An added or forged continuation field cannot quiet mail.
    validate_followthrough(decision, root=root, current=current)
    if (context.get('status') != 'conditional_execution_followthrough'
            or context.get('canonical_state_changed') is not False
            or context.get('creates_trade_eligibility') is not False
            or context.get('prior_receipt_sha256') != baseline.get('advice_receipt_sha256', baseline['receipt_sha256'])):
        return False
    actions = [action for action in context.get('actions', []) if action.get('ticker') == ticker]
    return (len(actions) == 1 and actions[0].get('source') == 'exact_displayed_capital_draft'
        and actions[0].get('quantity') == prior['shares']
        and actions[0].get('side') == prior['order_draft']['side']
        and actions[0].get('continuation') in {'execution_reconciliation_required', 'same_plan_do_not_repeat', 'expired_reconcile'})


def _current_policy(decision, root, current):
    policy = delivery_policy_context(root)
    require(decision.get('assessment_delivery_policy') == policy, 'assessment_delivery_policy_changed')
    effective = policy['effective_from']
    require(isinstance(effective, str) and current.astimezone(ET).date().isoformat() >= effective,
        'assessment_delivery_not_active')
    return policy


def delivery_eligibility(decision: dict, *, root: Path, current: datetime, rows: list,
                         mode: str, scheduled_slot: str | None = None) -> dict:
    require(mode in MODES, 'assessment_delivery_mode_invalid')
    if mode == 'risk_review_alert':
        return risk_review_eligibility(decision, root=root, current=current, rows=rows,
                                       scheduled_slot=scheduled_slot)
    base = {'eligible': False, 'mode': mode, 'reason': '', 'meaning_key': advice_meaning_key(decision),
        'purpose_key': '', 'baseline_status': 'not_checked', 'action_changed': False,
        'priority_changed': False, 'changed_action_tickers': [], 'removed_action_tickers': [],
        'purpose_completed': False}
    try:
        policy = _current_policy(decision, root, current)
        local = current.astimezone(ET)
        require(is_us_market_session_date(local.date()), 'non_market_session')
        pending = _pending_delivery(rows, current)
        require(pending is None, 'existing_' + str(pending))
        if mode == 'scheduled_brief':
            require(policy['mandatory_daily_briefs'], 'mandatory_briefs_disabled')
            from delivery_schedule import active_delivery_window
            window = active_delivery_window(read_json(root / CONFIG_REL)['notifications'], current)
            require(window and window['id'] == scheduled_slot, 'outside_delivery_window')
            purpose = 'brief:' + local.date().isoformat() + ':' + str(scheduled_slot)
            for stamp, _, row in _receipt_rows(rows, current):
                if stamp.astimezone(ET).date() != local.date() or not str(row['status']).endswith('sent'):
                    continue
                reasons = row.get('reason', '').split(';')
                if PURPOSE_MARKER + purpose in reasons or (row.get('status') == 'sent'
                        and 'scheduled_slot=' + str(scheduled_slot) in reasons):
                    return {**base, 'purpose_key': purpose, 'purpose_completed': True,
                        'reason': 'mandatory_brief_already_sent'}
            if decision.get('schema_version') in STATUS_BRIEF_SCHEMAS:
                validate_failure_brief(decision, root=root, current=current)
            else:
                validate_current_publication(decision, root=root, current=current)
            return {**base, 'eligible': True, 'purpose_key': purpose, 'reason': 'mandatory_brief_due'}
        require(policy['intraday_alerts_enabled'], 'intraday_alerts_disabled')
        require(market_session_open(current), 'outside_regular_market_session')
        require(decision.get('schema_version') not in STATUS_BRIEF_SCHEMAS, 'status_brief_not_action_alert')
        validate_current_publication(decision, root=root, current=current)
        baseline = latest_receipt_baseline(rows, root=root, current=current)
        if baseline['status'] != 'verified':
            return {**base, 'baseline_status': baseline['status'], 'reason': 'initial_alert_baseline_quiet'
                if baseline['status'] == 'absent' else 'latest_delivery_archive_unverified'}
        before, after = baseline['projection'], advice_projection(decision)
        old_actions = {row['ticker']: row for row in before['actions']}
        new_actions = {row['ticker']: row for row in after['actions']}
        changed = sorted(t for t, row in new_actions.items() if old_actions.get(t) != row)
        removed = sorted(set(old_actions) - set(new_actions))
        # Expiry alone is a local status update, not another action email.
        actual_rows = {row['ticker']: row for row in decision.get('capital_decision', {}).get('decisions', [])}
        removed = [t for t in removed if not set(actual_rows.get(t, {}).get('blockers', [])) <= CLOCK_CODES
                   or _economic_rejection_changed(decision, actual_rows.get(t, {}), baseline, root=root)]
        removed = [t for t in removed if not _retained_instruction_only(
            decision, t, old_actions[t], baseline, root=root, current=current)]
        if 'decision_summary' in decision:
            from decision_summary import material_changes
            prior = _delivered_canonical(root, baseline)
            delta = material_changes(prior, decision, root=root)
            # Keep the existing execution/expiry exclusions above. The extra
            # comparison is for priority, risk, task and portfolio facts only.
            extra = {key: delta[key] for key in DELTA_FIELDS if key != 'prior_text_sha256'}
            eligible = bool(changed or removed or any(extra.values()))
            purpose = 'alert:' + local.date().isoformat() + ':' + base['meaning_key'].removeprefix(MEANING_MARKER) + ':' + baseline['receipt_sha256']
            return {**base, **extra, 'eligible': eligible, 'purpose_key': purpose,
                'baseline_status': 'verified', 'baseline_receipt_sha256': baseline['receipt_sha256'],
                'prior_text_sha256': baseline['prior_text_sha256'],
                'priority_changed': bool(extra['changed_priority_tickers']),
                'action_changed': bool(changed or removed),
                'changed_action_tickers': changed, 'removed_action_tickers': removed,
                'reason': 'material_decision_change' if eligible else 'no_material_decision_change'}
        priority_context = decision.get('analyst_priority_review', {})
        priority_changed = (priority_context.get('status') == 'current'
            and priority_context.get('change_basis') != 'unchanged_review' and before['priority'] != after['priority'])
        action_changed = bool(changed or removed)
        purpose = 'alert:' + local.date().isoformat() + ':' + base['meaning_key'].removeprefix(MEANING_MARKER) + ':' + baseline['receipt_sha256']
        return {**base, 'eligible': action_changed or priority_changed,
            'reason': 'eligible_action_or_priority_change' if action_changed or priority_changed else 'unchanged_action_and_priority',
            'purpose_key': purpose, 'baseline_status': 'verified', 'baseline_receipt_sha256': baseline['receipt_sha256'],
            'action_changed': action_changed, 'priority_changed': priority_changed,
            'changed_action_tickers': changed, 'removed_action_tickers': removed}
    except (ValueError, KeyError, TypeError, OSError) as exc:
        return {**base, 'reason': str(exc) or 'assessment_delivery_unverified'}


def risk_review_envelope(observation: dict, evaluation: dict) -> dict:
    """Bind only newly uncovered risk conditions; never adopt capital advice."""
    from risk_review_alerts import validate_archive
    validate_archive(observation)
    require(evaluation.get('eligible') is True, 'risk_delivery_not_eligible')
    artifact = {'schema_version': RISK_DELIVERY_SCHEMA,
        'cycle_date': observation['cycle_date'], 'generated_at': observation['generated_at'],
        'headline': observation['headline'], 'risk_review_alert': deepcopy(observation),
        'risk_delivery': {key: deepcopy(evaluation[key]) for key in
            ('mode', 'slot_id', 'purpose_key', 'meaning_key', 'selected_episode_keys', 'policy_sha256')},
        'automatic_action_allowed': False, 'trading_eligibility_granted': False,
        'email_authorized': False}
    artifact['decision_fingerprint'] = canonical_sha256(artifact)
    return validate_risk_review_envelope(artifact)


def validate_risk_review_envelope(artifact: dict) -> dict:
    from risk_review_alerts import validate_archive, episode_keys
    from short_assessment import due_slot
    fields = {'schema_version', 'cycle_date', 'generated_at', 'headline', 'risk_review_alert',
        'risk_delivery', 'automatic_action_allowed', 'trading_eligibility_granted',
        'email_authorized', 'decision_fingerprint'}
    require(isinstance(artifact, dict) and set(artifact) == fields
        and artifact['schema_version'] == RISK_DELIVERY_SCHEMA
        and all(artifact[k] is False for k in ('automatic_action_allowed', 'trading_eligibility_granted', 'email_authorized'))
        and artifact['decision_fingerprint'] == canonical_sha256({k: v for k, v in artifact.items()
            if k != 'decision_fingerprint'}), 'risk_delivery_archive_invalid')
    observation = validate_archive(artifact['risk_review_alert'])
    require(all(artifact[k] == observation[k] for k in ('cycle_date', 'generated_at', 'headline')),
        'risk_delivery_observation_mismatch')
    delivery = artifact['risk_delivery']
    require(isinstance(delivery, dict) and set(delivery) == {'mode', 'slot_id', 'purpose_key',
        'meaning_key', 'selected_episode_keys', 'policy_sha256'} and delivery['mode'] == 'risk_review_alert',
        'risk_delivery_scope_invalid')
    selected = delivery['selected_episode_keys']
    window = due_slot(aware(artifact['generated_at']))
    require(window.get('outcome') == 'due' and delivery['slot_id'] == window['slot_id']
        and delivery['purpose_key'] == 'risk-review:' + window['slot_id']
        and isinstance(selected, list) and selected == sorted(set(selected)) and bool(selected)
        and set(selected) <= set(episode_keys(observation))
        and delivery['meaning_key'] == RISK_MEANING_MARKER + canonical_sha256(selected)
        and HEX.fullmatch(str(delivery['policy_sha256'])), 'risk_delivery_episode_binding_invalid')
    return artifact


def render_risk_review_alert(artifact: dict) -> tuple[str, str, str]:
    validate_risk_review_envelope(artifact)
    from equity_naming import subject_prefix
    from risk_review_alerts import LEGACY_SCHEMA, SCHEMA, UNAVAILABLE
    observation = artifact['risk_review_alert']
    legacy = observation['schema_version'] == LEGACY_SCHEMA
    selected = set(artifact['risk_delivery']['selected_episode_keys'])
    if observation['schema_version'] == SCHEMA:
        from holding_review_email import render_notice
        return render_notice(observation, selected)
    # Old receipts bind both alternatives byte for byte, including the original timestamps.
    conditions = [row for row in observation['conditions'] if row['episode_key'] in selected]
    lines = [observation['headline'], ('Observed: ' if legacy else 'Risk review checked at ') + observation['generated_at'],
        'Risk review requested. No new order, replacement instruction or renewed plan is created.']
    for row in observation['risk_rows']:
        entries = [item for item in conditions if item['ticker'] == row['ticker']]
        if not entries:
            continue
        share_unit = 'share' if not legacy and row['recorded_shares'] == 1 else 'shares'
        lines += [row['ticker'] + ' — risk review requested',
            f"Recorded holding: {row['recorded_shares']:g} {share_unit}.",
            'Plan: ' + str(row['plan_state']).replace('_', ' ') + '.']
        lines.append('Plan identity: ' + str(row['plan_id']) + ', version ' + str(row['plan_version']) + '.'
                     if row.get('plan_id') else 'No current plan is recorded for this holding.')
        quote = row.get('quote')
        if quote:
            lines.append(f"Close ${quote['price']:.2f} on {quote['session']}; not live.")
            if row.get('basis_price_change_pct') is not None:
                lines.append(f"{row['basis_price_change_pct']:+.2f}% versus recorded average basis ${row['recorded_average_basis']:.2f}.")
        else:
            lines.append('Current ticker price unavailable; no current return is inferred.' if legacy else
                         'A verified completed-session close is unavailable.')
        for condition in entries:
            if legacy or condition['trigger'] != UNAVAILABLE:
                lines.append(condition['summary'])
            elif row['plan_state'] == 'expired_pending_verification':
                lines.append('The recorded plan expired. Reassess the holding before relying on it for a current decision.')
            elif row['plan_state'] == 'review_due':
                lines.append('The recorded plan has reached its review deadline. Reassess the holding using current evidence.')
            elif row['plan_state'] == 'time_exit_due_pending_verification':
                lines.append('The recorded exit deadline has passed. Verify outstanding orders and remaining shares before reassessment.')
            else:
                lines.append('A current risk review is required for the recorded holding. Check the unresolved items below.')
            if condition['reference'] is not None:
                lines.append('Observed condition: ' + condition['kind'].replace('_', ' ') +
                    f" ${condition['reference']:.2f}, " + condition['direction'].replace('_', ' ') + '.')
                if condition['observed_price'] is not None:
                    lines.append(f"Observation ${condition['observed_price']:.2f}: " + str(condition['observation_basis']) + '.')
                    lines.append('Observation time: ' + str(condition.get('observation_at'))
                        + '; session: ' + str(condition.get('observation_session'))
                        + ('; expires: ' + str(condition['expires_at']) if condition.get('expires_at') else '') + '.')
        dependencies = row.get('dependencies', [])
        if not legacy:
            shown = {row['plan_state'], 'held_plan_' + row['plan_state'], 'current_ticker_close_unavailable'}
            dependencies = [code for code in dependencies if code not in shown]
        if dependencies:
            lines.append('Unresolved: ' + '; '.join(str(code).replace('_', ' ') for code in dependencies) + '.')
        lines.append('Next: ' + row['next_step'] + ' Due: ' + str(row['review_due_by']) + '.')
    lines += ['Recorded basis may include wash-sale adjustments; these observations are not total portfolio drawdown.',
        'Current broker protection is not inferred from a research plan. Human review remains required.']
    plain = '\n\n'.join(lines) + '\n'
    document = ('<!doctype html><html lang="en"><head><meta charset="utf-8"></head>'
        '<body style="font-family:Arial,sans-serif;color:#183229;max-width:760px;margin:24px auto;padding:0 20px">'
        + ''.join('<p style="line-height:1.55">' + html.escape(line) + '</p>' for line in lines)
        + '</body></html>\n')
    return subject_prefix() + ' ' + observation['headline'], plain, document


def _risk_receipt_state(row: dict, *, root: Path) -> dict:
    """Only verified archived content can cover or explicitly recover an episode."""
    from risk_review_alerts import coverage_state_from_decision, coverage_conditions_from_decision, recovered_episode_keys
    def moments(conditions, fallback):
        return {item['episode_key']: aware(item['observation_at']) if item.get('observation_at') else fallback
                for item in conditions}
    values = []
    for field, suffix in (('decision_sha256', '.json'), ('brief_text_sha256', '.txt'), ('brief_html_sha256', '.html')):
        digest = row.get(field, '')
        require(HEX.fullmatch(digest), 'risk_delivery_receipt_digest_missing')
        raw = inside(root, str(ARCHIVE_REL / (digest + suffix))).read_bytes()
        require(hashlib.sha256(raw).hexdigest() == digest, 'risk_delivery_receipt_archive_changed')
        values.append(raw.decode('utf-8'))
    prior, plain, document = json.loads(values[0]), values[1], values[2]
    if prior.get('schema_version') == RISK_DELIVERY_SCHEMA:
        validate_risk_review_envelope(prior)
        require((plain, document) == render_risk_review_alert(prior)[1:], 'risk_delivery_receipt_render_changed')
        return {'active': prior['risk_delivery']['selected_episode_keys'],
            'recovered': recovered_episode_keys(prior['risk_review_alert']),
            'observed_at': aware(prior['generated_at']),
            'moments': moments(prior['risk_review_alert']['conditions'], aware(prior['generated_at']))}
    if prior.get('schema_version') in STATUS_BRIEF_SCHEMAS:
        require(_archived_receipt_baseline(row, root=root)['status'] == 'status_only', 'risk_status_receipt_unverified')
        return {'active': [], 'recovered': [], 'observed_at': aware(prior['generated_at']), 'moments': {}}
    report = prior.get('held_position_risk')
    if report is None:
        return {'active': [], 'recovered': [], 'observed_at': aware(row['timestamp']), 'moments': {}}
    if 'delivery_assessment' in prior:
        validate_envelope(prior)
        require((plain, document) == render_intraday_alert(prior)[1:], 'risk_prior_alert_render_changed')
    from held_position_risk import cards
    require(report.get('content_sha256') == canonical_sha256({k: v for k, v in report.items()
        if k != 'content_sha256'}), 'risk_prior_projection_hash_invalid')
    visible = ' '.join(html.unescape(re.sub(r'<[^>]+>', '', document)).split())
    from held_position_risk import HOLDINGS_BRIEF_VERSION
    legacy_concise = ('decision_summary' not in prior and 'delivery_assessment' not in prior
        and prior.get('email_holdings_display') == HOLDINGS_BRIEF_VERSION)
    if 'decision_summary' in prior or legacy_concise:
        from email_brief import render_email
        require((plain, document) == render_email(prior)[1:], 'risk_prior_card_not_displayed')
        # An unrelated delta does not cover any undisplayed holding episode.
        displayed = prior.get('delivery_assessment', {}).get('changed_risk_tickers',
            prior.get('decision_summary', {}).get('holding_states', {}))
        # The old WAIT label never identified which risk was present. Validate
        # both complete alternatives, but do not mark those episodes covered.
        conditions = [c for c in coverage_conditions_from_decision(prior) if c['ticker'] in displayed]
        return {'active': sorted(c['episode_key'] for c in conditions if c['active'] is True),
                'recovered': sorted(c['episode_key'] for c in conditions if c['active'] is False),
                'observed_at': aware(report['generated_at']),
                'moments': moments(conditions, aware(report['generated_at']))}
    for card in cards(prior):
        for line in (card['title'], *card['body'].splitlines()):
            require(line in plain and ' '.join(line.split()) in visible, 'risk_prior_card_not_displayed')
    return {**coverage_state_from_decision(prior), 'observed_at': aware(report['generated_at']),
        'moments': moments(coverage_conditions_from_decision(prior), aware(report['generated_at']))}


def _risk_receipt_fence(rows: list, *, root: Path, current: datetime) -> list:
    """Preserve legacy continuity without expiring risk-purpose uncertainty."""
    from delivery_continuity import RECEIPTS
    for row in rows:
        if row.get('status') in RECEIPTS:
            try:
                receipt_at = aware(row['timestamp'])
            except (ValueError, KeyError, TypeError):
                raise ValueError('risk_delivery_receipt_clock_invalid')
            require(receipt_at <= current, 'risk_delivery_receipt_clock_invalid')
    receipts = _receipt_rows(rows, current)
    pending = _pending_delivery(rows, current)
    require(pending is None, 'existing_' + str(pending))

    # Only the actual substantive receipt can supersede an old unscoped
    # transport uncertainty. A newer status/risk-only alias supplies no such
    # meaning, and a corrupt latest chain cannot establish a boundary.
    baseline = latest_receipt_baseline(rows, root=root, current=current)
    baseline_digest = baseline.get('advice_receipt_sha256') if baseline.get('status') == 'verified' else None
    baseline_at = next((stamp for stamp, _, row in receipts
                        if canonical_sha256(row) == baseline_digest), None)
    for index, (stamp, _, row) in enumerate(receipts):
        status = str(row['status'])
        if status.endswith('sent'):
            continue
        if status.endswith('send_claimed') and _attempt(row) is not None and any(
                str(later['status']).endswith('sent') and _attempt(later) == _attempt(row)
                for _, _, later in receipts[index + 1:]):
            continue
        parts = row.get('reason', '').split(';')
        scoped = status not in {'send_claimed', 'delivery_unknown'} or any(
            part.startswith((PURPOSE_MARKER, 'delivery_mode=', 'scheduled_slot=',
                             'owner_request_sha256=', RISK_MEANING_MARKER)) for part in parts)
        # Retained risk evidence also identifies the purpose if metadata has
        # been omitted. Missing old legacy archives cannot invent a purpose.
        digest = row.get('decision_sha256', '')
        if not scoped and HEX.fullmatch(digest):
            try:
                prior = json.loads((root / ARCHIVE_REL / (digest + '.json')).read_bytes())
                scoped = isinstance(prior, dict) and prior.get('schema_version') == RISK_DELIVERY_SCHEMA
            except (OSError, ValueError, TypeError):
                pass
        require(not scoped and baseline_at is not None and baseline_at > stamp,
                'existing_delivery_unknown' if status.endswith('delivery_unknown') else 'existing_send_claimed')
    return receipts


def risk_review_eligibility(decision: dict, *, root: Path, current: datetime, rows: list,
                            scheduled_slot: str | None = None) -> dict:
    from delivery_schedule import risk_review_alert_window
    from risk_review_alerts import validate_current, episode_keys
    base = {'eligible': False, 'mode': 'risk_review_alert', 'reason': '', 'purpose_key': '',
        'meaning_key': '', 'selected_episode_keys': [], 'purpose_completed': False}
    try:
        require(scheduled_slot is None, 'risk_alert_has_no_scheduled_delivery_window')
        notifications = read_json(root / CONFIG_REL)['notifications']
        window = risk_review_alert_window(notifications, current)
        require(window is not None, 'outside_risk_review_check')
        permission = notifications['risk_review_alerts']
        observation = decision.get('risk_review_alert') if decision.get('schema_version') == RISK_DELIVERY_SCHEMA else decision
        if observation is not decision:
            validate_risk_review_envelope(decision)
        validate_current(observation, root=root, current=current)
        purpose = 'risk-review:' + window['slot_id']
        base.update(slot_id=window['slot_id'], purpose_key=purpose,
                    policy_sha256=canonical_sha256(permission))
        all_receipts = _risk_receipt_fence(rows, root=root, current=current)
        receipts = [item for item in all_receipts
            if str(item[2]['status']).endswith('sent')
            and item[0].astimezone(ET).date().isoformat() >= permission['effective_from']]
        covered, observed = set(), {}
        for index, (sent_at, _, row) in enumerate(receipts):
            state = _risk_receipt_state(row, root=root)
            require(state['observed_at'] <= sent_at, 'risk_delivery_observation_after_receipt')
            if PURPOSE_MARKER + purpose in row.get('reason', '').split(';'):
                return {**base, 'purpose_completed': True, 'reason': 'risk_review_check_already_sent'}
            for key in state['recovered']:
                moment = state['moments'][key]
                require(moment <= state['observed_at'], 'risk_condition_observation_future')
                if key not in observed or moment > observed[key]:
                    covered.discard(key); observed[key] = moment
            for key in state['active']:
                moment = state['moments'][key]
                require(moment <= state['observed_at'], 'risk_condition_observation_future')
                if key not in observed or moment >= observed[key]:
                    covered.add(key); observed[key] = moment
        condition_moments = {item['episode_key']: aware(item['observation_at']) if item.get('observation_at')
                             else aware(observation['generated_at']) for item in observation['conditions']}
        selected = sorted(key for key in set(episode_keys(observation)) - covered
                          if key not in observed or condition_moments[key] > observed[key])
        return {**base, 'eligible': bool(selected), 'selected_episode_keys': selected,
            'meaning_key': RISK_MEANING_MARKER + canonical_sha256(selected),
            'reason': 'uncovered_held_risk_review' if selected else 'held_risk_already_covered_or_no_condition'}
    except (ValueError, KeyError, TypeError, OSError) as exc:
        return {**base, 'reason': str(exc) or 'risk_review_unverified'}


def build_failure_brief(root: Path, current: datetime, scheduled_slot: str, reason: str) -> dict:
    require(scheduled_slot in {'morning', 'afternoon'}, 'status_brief_slot_invalid')
    require(isinstance(reason, str) and re.fullmatch(r'[a-zA-Z0-9_:.-]{1,180}', reason), 'status_brief_reason_invalid')
    path = root / REFRESH_REL
    raw = path.read_bytes() if path.is_file() else None
    try:
        state = json.loads(raw) if raw else {}
    except (ValueError, TypeError):
        state = {}
    cycle = current.astimezone(ET).date().isoformat()
    from delivery_schedule import delivery_window_by_id
    window = delivery_window_by_id(read_json(root / CONFIG_REL)['notifications'], scheduled_slot)
    require(window is not None, 'status_brief_window_unconfigured')
    cutoff = datetime.fromisoformat(cycle + 'T' + window['refresh_not_before']).replace(tzinfo=ET)
    try:
        started = aware(state['started_at'])
        current_attempt = state.get('cycle_date') == cycle and cutoff <= started <= current
    except (ValueError, KeyError, TypeError):
        current_attempt = False
    observed = {'path': str(REFRESH_REL), 'sha256': hashlib.sha256(raw).hexdigest() if raw else None}
    status = ('missing_current_window_handoff' if not current_attempt else
        'current_refresh_pending' if not state.get('completed_at') else
        'current_refresh_failed' if state.get('outcome') not in {'passed', 'degraded_decision_created'} else
        'current_publication_unverified')
    summary = {'missing_current_window_handoff': 'No validated research handoff is available for this delivery window. No current refresh attempt is asserted.',
        'current_refresh_pending': 'The current research refresh has not completed. A current trading instruction is unavailable.',
        'current_refresh_failed': 'The current refresh did not establish a validated trading plan. Its failure remains recorded.',
        'current_publication_unverified': 'A refresh receipt exists, but a current safe trading publication could not be verified.'}[status]
    from market_evidence_clock import observed_clock
    result = {'schema_version': STATUS_BRIEF_SCHEMA, 'cycle_date': cycle,
        'market_sessions': observed_clock(root, current),
        'generated_at': current.isoformat(), 'scheduled_slot': scheduled_slot,
        'headline': 'Research status — no current trading instruction', 'failure_reason': reason,
        'status': status, 'status_summary': summary, 'observed_source': observed,
        'refresh_observation': {'current_window_attempt_observed': current_attempt,
            'observed_cycle_date': state.get('cycle_date'), 'observed_started_at': state.get('started_at'),
            'observed_completed_at': state.get('completed_at'), 'observed_outcome': state.get('outcome')},
        'assessment_delivery_policy': delivery_policy_context(root),
        'verification_scope': 'This status brief verifies neither market prices nor account facts. It contains no order, quantity or reused trading level.',
        'automatic_action_allowed': False,
        'boundaries': {'broker_connected': False, 'broker_account_read': False, 'order_code_created': False, 'trade_placed': False}}
    from held_position_risk import HOLDINGS_BRIEF_VERSION
    from household_planning import planning_context
    household = planning_context(root, current)
    if household is not None:
        result['household_planning'] = household
        result['verification_scope'] = 'Household figures are dated planning observations. Current prices, account buying power and trade eligibility are unverified.'
        if household['status'] == 'observed':
            result['email_holdings_display'] = HOLDINGS_BRIEF_VERSION
    result['decision_fingerprint'] = canonical_sha256({k: v for k, v in result.items() if k != 'generated_at'})
    return result


def validate_failure_brief(artifact: dict, *, root: Path, current: datetime) -> dict:
    stamp = aware(artifact['generated_at'])
    require(stamp <= current and stamp.astimezone(ET).date() == current.astimezone(ET).date(), 'status_brief_clock_invalid')
    expected = build_failure_brief(root, stamp, artifact['scheduled_slot'], artifact['failure_reason'])
    require(artifact == expected, 'status_brief_source_or_content_changed')
    return artifact


def validate_failure_brief_archive(artifact: dict) -> dict:
    """Pure historical type/content proof; never reread today's refresh state."""
    fields = {'schema_version', 'cycle_date', 'generated_at', 'scheduled_slot', 'headline',
        'failure_reason', 'status', 'status_summary', 'observed_source', 'refresh_observation',
        'assessment_delivery_policy', 'verification_scope', 'automatic_action_allowed', 'boundaries',
        'decision_fingerprint'}
    summaries = {'missing_current_window_handoff': 'No validated research handoff is available for this delivery window. No current refresh attempt is asserted.',
        'current_refresh_pending': 'The current research refresh has not completed. A current trading instruction is unavailable.',
        'current_refresh_failed': 'The current refresh did not establish a validated trading plan. Its failure remains recorded.',
        'current_publication_unverified': 'A refresh receipt exists, but a current safe trading publication could not be verified.'}
    scope = 'This status brief verifies neither market prices nor account facts. It contains no order, quantity or reused trading level.'
    if 'household_planning' in artifact:
        from household_planning import validate_archive
        validate_archive(artifact['household_planning'], aware(artifact['generated_at']))
        fields.add('household_planning')
        scope = 'Household figures are dated planning observations. Current prices, account buying power and trade eligibility are unverified.'
    if 'email_holdings_display' in artifact:
        from held_position_risk import HOLDINGS_BRIEF_VERSION
        require(artifact['email_holdings_display'] == HOLDINGS_BRIEF_VERSION
            and artifact.get('household_planning', {}).get('status') == 'observed',
            'status_brief_archive_holdings_display_invalid')
        fields.add('email_holdings_display')
    if artifact.get('schema_version') == STATUS_BRIEF_SCHEMA:
        clocks = artifact.get('market_sessions')
        require(isinstance(clocks, dict) and set(clocks) == {'required', 'latest_validated'},
                'status_brief_market_sessions_invalid')
        for day in clocks.values():
            require(day is None or (isinstance(day, str) and date.fromisoformat(day).isoformat() == day
                    and day <= artifact['cycle_date']), 'status_brief_market_session_date_invalid')
        require(not clocks['required'] or not clocks['latest_validated'] or clocks['latest_validated'] <= clocks['required'],
                'status_brief_market_sessions_inconsistent')
        fields.add('market_sessions')
    require(set(artifact) == fields and artifact.get('schema_version') in STATUS_BRIEF_SCHEMAS
        and artifact.get('scheduled_slot') in {'morning', 'afternoon'}
        and artifact.get('headline') == 'Research status — no current trading instruction'
        and re.fullmatch(r'[a-zA-Z0-9_:.-]{1,180}', str(artifact.get('failure_reason', '')))
        and artifact.get('status') in summaries
        and artifact.get('status_summary') == summaries[artifact['status']]
        and artifact.get('verification_scope') == scope
        and artifact.get('automatic_action_allowed') is False
        and artifact.get('boundaries') == {'broker_connected': False, 'broker_account_read': False,
            'order_code_created': False, 'trade_placed': False}, 'status_brief_archive_type_invalid')
    stamp = aware(artifact['generated_at'])
    require(artifact['cycle_date'] == stamp.astimezone(ET).date().isoformat()
        and artifact['decision_fingerprint'] == canonical_sha256({k: v for k, v in artifact.items()
            if k not in {'generated_at', 'decision_fingerprint'}}), 'status_brief_archive_fingerprint_invalid')
    source = artifact['observed_source']
    require(set(source) == {'path', 'sha256'} and source['path'] == str(REFRESH_REL)
        and (source['sha256'] is None or HEX.fullmatch(str(source['sha256']))), 'status_brief_archive_source_invalid')
    observation = artifact['refresh_observation']
    require(set(observation) == {'current_window_attempt_observed', 'observed_cycle_date',
        'observed_started_at', 'observed_completed_at', 'observed_outcome'}
        and type(observation['current_window_attempt_observed']) is bool
        and observation['current_window_attempt_observed'] == (artifact['status'] != 'missing_current_window_handoff'),
        'status_brief_archive_observation_invalid')
    policy = artifact['assessment_delivery_policy']
    require(set(policy) == {'schema_version', 'effective_from', 'mandatory_daily_briefs',
        'intraday_alerts_enabled', 'policy_sha256'}
        and policy['schema_version'] == 'equity_assessment_delivery_policy_v1'
        and all(type(policy[k]) is bool for k in ('mandatory_daily_briefs', 'intraday_alerts_enabled'))
        and policy['policy_sha256'] == canonical_sha256({k: v for k, v in policy.items()
            if k not in {'schema_version', 'policy_sha256'}}), 'status_brief_archive_policy_invalid')
    return artifact


def _render_legacy_failure_brief(artifact: dict) -> tuple[str, str, str]:
    """Exact pre-card format, admitted only when verifying retained archives."""
    validate_failure_brief_archive(artifact)
    from equity_naming import subject_prefix
    lines = [artifact['headline'], 'Observed: ' + artifact['generated_at'], artifact['status_summary'],
        artifact['verification_scope'], 'No earlier price, DAY order or trading quantity is renewed by this status update.',
        'Next: await a validated research publication; unresolved data and research requirements remain effective.']
    plain = '\n\n'.join(lines) + '\n'
    document = ('<!doctype html><html lang="en"><head><meta charset="utf-8"></head><body>'
        + ''.join('<p>' + html.escape(line) + '</p>' for line in lines) + '</body></html>\n')
    return subject_prefix() + ' ' + artifact['headline'] + ' — ' + artifact['cycle_date'], plain, document


def _render_prior_failure_cards(artifact: dict) -> tuple[str, str, str]:
    """Exact earlier card format for retained delivery verification only."""
    validate_failure_brief_archive(artifact)
    from email_brief import _render_cards
    from equity_naming import subject_prefix
    subject = subject_prefix() + ' ' + artifact['headline'] + ' — ' + artifact['cycle_date']
    sections = [
        {'title': 'Status only — no current trading instruction', 'kind': 'inactive',
            'body': 'Reason: ' + artifact['status_summary'] + '\n' + artifact['verification_scope'],
            'sources': []},
        {'title': 'Next step',
            'body': 'Await a validated research publication; unresolved data and research requirements remain effective.',
            'sources': []},
    ]
    return _render_cards(subject, sections, title='Research status',
        stamp=f"Mandatory {artifact['scheduled_slot']} brief · Observed: {artifact['generated_at']}",
        footer='No earlier price, DAY order or trading quantity is renewed by this status update.')


def render_failure_brief(artifact: dict) -> tuple[str, str, str]:
    """Expose the failed condition and responsible operational next step."""
    return _render_failure_brief(artifact)


def _render_failure_brief(artifact: dict, *, historical_capital_copy: bool = False) -> tuple[str, str, str]:
    validate_failure_brief_archive(artifact)
    from email_brief import _render_cards
    from equity_naming import subject_prefix
    reason = artifact['failure_reason']
    detail, next_step = {
        'workflow_earnings_events_changed_recompose_required': (
            'Earnings research changed or crossed an evidence or review deadline after the last publication.',
            'Recompose the decision from current evidence and validate the earnings view before the next eligible delivery check.'),
        'capital_decision_inputs_changed_recompose_required': (
            'At least one bound input differs from the published capital decision. This failure code does not identify which input changed.',
            'Compare the current input hashes with those saved in the capital decision. Rebuild the decision and verify the new email text and HTML before delivery.'),
        'workflow_plan_state_changed_recompose_required': (
            'A maintained position plan changed or expired after the last publication.',
            'Recompose the current risk and plan states, and assign the expired holding review to the analyst.'),
        'daily_refresh_not_fully_passed': (
            'The latest refresh has failed or incomplete required stages.',
            'Inspect the named failed stages in the retained refresh receipt, repair the failure, then run and validate the no-send decision chain.'),
    }.get(reason, ('A required publication check did not pass.',
        'Inspect the retained refresh and validation receipts, resolve the named failure, and validate a new publication before resuming recommendations.'))
    if historical_capital_copy and reason == 'capital_decision_inputs_changed_recompose_required':
        detail = 'The current capital decision no longer matches its bound inputs, including the delivery ledger.'
        next_step = 'Reconcile the changed input and regenerate the capital decision and email; verify source bindings before delivery.'
    subject = subject_prefix() + ' ' + artifact['headline'] + ' — ' + artifact['cycle_date']
    sections = [
        {'title': 'Status only — no current trading instruction', 'kind': 'inactive',
            'body': 'Portfolio recommendation unavailable. This is not a reviewed HOLD decision.\n'
                + 'Reason: ' + artifact['status_summary'] + '\n' + artifact['verification_scope'], 'sources': []},
        {'title': 'Failure requiring repair',
            'body': detail + '\nFailure code: ' + reason + '\nOwner: scheduled research service / workspace maintainer.', 'sources': []},
        {'title': 'Next step', 'body': next_step
            + '\nReview expectation: the next configured assessment or delivery check must revalidate the publication. '
            'This message does not establish that a repair ran or succeeded.', 'sources': []},
    ]
    if artifact.get('schema_version') == STATUS_BRIEF_SCHEMA:
        clock = artifact['market_sessions']
        sections[0]['body'] += ('\nRequired market session: ' + (clock['required'] or 'unverified')
            + '. Latest validated source close: ' + (clock['latest_validated'] or 'unavailable') + '.')
    from household_planning import dated_inventory_card, summary_card
    if 'email_holdings_display' in artifact:
        sections.insert(1, dated_inventory_card(artifact['household_planning']))
    household = summary_card(artifact.get('household_planning'), status_only=True)
    if household:
        sections.insert(2 if 'email_holdings_display' in artifact else 1, household)
    return _render_cards(subject, sections, title='Research status',
        stamp=f"Mandatory {artifact['scheduled_slot']} brief · Observed: {artifact['generated_at']}",
        footer='No earlier price, DAY order or trading quantity is renewed by this status update.')


DELTA_FIELDS = {'changed_priority_tickers', 'changed_risk_tickers', 'changed_task_ids',
                'portfolio_changed', 'prior_text_sha256'}


def delivery_envelope(decision: dict, eligibility: dict, *, canonical_decision_sha256: str,
                       mode: str | None = None) -> dict:
    require(eligibility.get('eligible') is True and eligibility.get('mode') == 'intraday_alert', 'alert_envelope_not_eligible')
    require(mode in {None, 'intraday_alert'} and HEX.fullmatch(canonical_decision_sha256), 'alert_canonical_archive_reference_invalid')
    result = {k: deepcopy(eligibility[k]) for k in ('mode', 'purpose_key', 'meaning_key', 'action_changed',
        'priority_changed', 'changed_action_tickers', 'removed_action_tickers')}
    result.update(schema_version='equity_intraday_delivery_envelope_v1',
        canonical_decision_sha256=canonical_decision_sha256,
        canonical_content_sha256=canonical_sha256({k: v for k, v in decision.items() if k != 'delivery_assessment'}))
    if 'decision_summary' in decision:
        result.update({key: deepcopy(eligibility[key]) for key in DELTA_FIELDS})
        result['schema_version'] = 'equity_intraday_delivery_envelope_v2'
    result['envelope_sha256'] = canonical_sha256(result)
    return result


def validate_envelope(decision: dict) -> dict:
    envelope = decision['delivery_assessment']
    allowed = {'schema_version', 'canonical_decision_sha256', 'canonical_content_sha256', 'envelope_sha256',
        'mode', 'purpose_key', 'meaning_key', 'action_changed', 'priority_changed',
        'changed_action_tickers', 'removed_action_tickers'}
    version = 'equity_intraday_delivery_envelope_v1'
    additional = False
    if 'decision_summary' in decision:
        version = 'equity_intraday_delivery_envelope_v2'
        allowed |= DELTA_FIELDS
        signals = decision['decision_summary']['signals']
        for field, name in (('changed_priority_tickers', 'priority'), ('changed_risk_tickers', 'risk'),
                            ('changed_task_ids', 'tasks')):
            values = envelope.get(field)
            require(isinstance(values, list) and sorted(set(values)) == values and set(values) <= signals[name].keys(),
                    'alert_delta_scope_invalid')
        require(type(envelope.get('portfolio_changed')) is bool
                and envelope.get('priority_changed') == bool(envelope['changed_priority_tickers'])
                and HEX.fullmatch(str(envelope.get('prior_text_sha256', ''))), 'alert_delta_invalid')
        additional = bool(envelope['changed_risk_tickers'] or envelope['changed_task_ids'] or envelope['portfolio_changed'])
    require(envelope.get('schema_version') == version
        and set(envelope) == allowed
        and envelope.get('mode') == 'intraday_alert'
        and HEX.fullmatch(str(envelope.get('canonical_decision_sha256', '')))
        and re.fullmatch(r'alert:\d{4}-\d{2}-\d{2}:[a-f0-9]{64}:[a-f0-9]{64}', str(envelope.get('purpose_key', '')))
        and re.fullmatch(MEANING_MARKER + r'[a-f0-9]{64}', str(envelope.get('meaning_key', '')))
        and envelope.get('envelope_sha256') == canonical_sha256({k: v for k, v in envelope.items() if k != 'envelope_sha256'})
        and envelope.get('canonical_content_sha256') == canonical_sha256({k: v for k, v in decision.items() if k != 'delivery_assessment'})
        and envelope.get('meaning_key') == advice_meaning_key(decision), 'alert_envelope_invalid')
    positives = {row['ticker'] for row in _actions(decision)}
    for key in ('changed_action_tickers', 'removed_action_tickers'):
        tickers = envelope.get(key)
        require(isinstance(tickers, list) and len(tickers) == len(set(tickers))
            and all(TICKER.fullmatch(str(ticker)) for ticker in tickers), 'alert_envelope_tickers_invalid')
    changed, removed = set(envelope['changed_action_tickers']), set(envelope['removed_action_tickers'])
    require(changed <= positives and not (removed & positives) and not (changed & removed)
        and type(envelope.get('action_changed')) is bool and type(envelope.get('priority_changed')) is bool
        and envelope['action_changed'] == bool(changed or removed)
        and (envelope['action_changed'] or envelope['priority_changed'] or additional), 'alert_envelope_scope_invalid')
    if envelope['priority_changed']:
        require(decision.get('analyst_priority_review', {}).get('status') == 'current'
            and bool(decision['analyst_priority_review'].get('entries')), 'alert_envelope_priority_invalid')
    return envelope


def render_intraday_alert(decision: dict, eligibility: dict | None = None) -> tuple[str, str, str]:
    envelope = eligibility if eligibility is not None else validate_envelope(decision)
    if 'decision_summary' in decision:
        from decision_summary import render_summary
        return render_summary(decision, envelope)
    from held_position_risk import cards as held_risk_cards
    # This is context in an already-authorized action/priority alert. It does
    # not enter eligibility or the delivery-purpose comparison, and absent
    # fields preserve the exact immutable historical alert rendering.
    risk_sections = held_risk_cards(decision)
    if decision.get('email_brief_version') == 'equity_direct_action_email_v5':
        from attention_email import direct_action, section
        from email_brief import _render_cards, email_support_location
        sections = []
        changed = set(envelope.get('changed_action_tickers', []))
        for row in decision.get('capital_decision', {}).get('decisions', []):
            if row.get('ticker') in changed and row.get('order_draft'):
                title, exact_lines = direct_action(decision, row)
                sections.append(section(title, exact_lines, group='action',
                    kind='sell' if row['order_draft']['side'] == 'sell' else 'buy'))
        for ticker in envelope.get('removed_action_tickers', []):
            sections.append(section(ticker + ' — previous eligible instruction withdrawn; do not resubmit its earlier quantity.',
                ['Reconcile actual holdings and orders before considering a replacement.'], group='action', kind='inactive'))
        if not sections:
            sections.append(section('No new or repeated trading instruction',
                ['Existing quantities are not reissued.'], group='action', kind='inactive'))
        if risk_sections:
            if not envelope.get('action_changed'):
                sections[0]['body'] += '\nResearch alert with dated holding-risk context; no fresh order is created or renewed.'
            sections.extend(risk_sections)
        if envelope.get('priority_changed'):
            entries = decision.get('analyst_priority_review', {}).get('entries', [])
            # A priority receipt acknowledges the exact authored reason and next
            # step for each entry. Preserve them; do not acknowledge a hidden
            # case or invent a new summary authority to meet an email budget.
            for entry in entries:
                sections.append(section('Research priority — ' + entry['ticker'],
                    ['Research update: ' + entry['reason'], 'Next step: ' + entry['next_step']]))
        from delivery_followthrough import continuation_lines, continuation_requires_reconciliation
        continuity = decision.get('delivery_followthrough', {})
        if continuation_requires_reconciliation(continuity):
            sections.append(section('Earlier order — reconcile before replacing', continuation_lines(continuity),
                group='action', kind='inactive'))
        subject = '[Equity] ' + sections[0]['title']
        from market_evidence_clock import close_stamp
        stamp = (close_stamp(decision) if 'observed_market_session' in decision.get('market_gate', {}) else
                 'Source close: ' + str(decision.get('capital_decision', {}).get('market_data_timestamp', 'unverified')) + ' (not live).')
        return _render_cards(subject, sections, title=sections[0]['title'], stamp=stamp,
            footer=f"Human execution only. No order or fill is assumed. Detailed conditions, research and sources: {email_support_location(decision, 'dashboard/local report')}.",
            action_first=True)
    subject = '[Equity] Action update' if envelope.get('action_changed') else '[Equity] Research priority update'
    lines = [subject, 'Generated: ' + str(decision.get('generated_at', '')) + ' · dated reference data, not live.']
    if 'observed_market_session' in decision.get('market_gate', {}):
        from market_evidence_clock import close_stamp
        lines.append(close_stamp(decision))
    else:
        lines.append('Reference market session: ' + str(decision.get('capital_decision', {}).get('market_data_timestamp', 'unverified')))
    changed = set(envelope.get('changed_action_tickers', []))
    for row in decision.get('capital_decision', {}).get('decisions', []):
        draft = row.get('order_draft')
        if row.get('ticker') not in changed or not draft:
            continue
        from capital_presentation import action_lines
        label = {'ACTIONABLE_BUY': 'BUY', 'ACTIONABLE_ADD': 'ADD',
            'REDUCE_REVIEW': 'REDUCE REVIEW', 'EXIT_REVIEW': 'EXIT REVIEW'}[row['decision']]
        lines += ['', label + ' — ' + row['ticker'], *action_lines(row)]
    for ticker in envelope.get('removed_action_tickers', []):
        lines += ['', ticker + ' — previous eligible instruction withdrawn; do not resubmit its earlier quantity.']
    if risk_sections:
        lines += ['', 'Dated holding-risk context; this observation creates or renews no order.']
        for risk_section in risk_sections:
            lines += ['', risk_section['title'], risk_section['body']]
    if envelope.get('priority_changed'):
        lines += ['', 'Research priorities — no trade eligibility is implied.']
        for rank, entry in enumerate(decision.get('analyst_priority_review', {}).get('entries', []), 1):
            lines += [f"{rank}. {entry['ticker']}: {entry['reason']}", 'Next research step: ' + entry['next_step']]
            for url in dict.fromkeys(source.get('source_url', '') for source in entry.get('sources', [])):
                if isinstance(url, str) and url.startswith('https://'):
                    lines.append('Evidence: ' + url)
    if not envelope.get('action_changed'):
        lines += ['', 'No new or repeated trading instruction. Existing quantities are not reissued.']
    lines += ['', 'Human execution only. Verify executable quotes, available shares/funds and unrecorded changes; no order or fill is assumed.']
    link = decision.get('dashboard_link', {}) if decision.get('email_support_surface') != 'local_report' else {}
    url = link.get('url', '') if isinstance(link, dict) else ''
    if isinstance(url, str) and re.fullmatch(r'https://[a-z0-9][a-z0-9.-]*\.ts\.net/\?publication=[a-f0-9]{64}', url):
        lines += ['', 'Private dashboard: ' + url]
    plain = '\n'.join(lines) + '\n'
    if decision.get('email_brief_version') in {'equity_attention_email_v4', 'equity_direct_action_email_v5'}:
        # New presentation only. Historical v3 delivery envelopes retain their
        # exact plain HTML for immutable archive/follow-through verification.
        from email_brief import _render_cards
        return _render_cards(subject, [{'title': subject.removeprefix('[Equity] '),
            'body': '\n'.join(lines[1:]), 'sources': [], 'group': 'action'}],
            title=subject.removeprefix('[Equity] '),
            stamp='Dated research update · ' + str(decision.get('generated_at', '')),
            footer='Human execution only. This system has submitted no order or trade.')
    body = '<html><body>' + ''.join('<p>' + html.escape(line) + '</p>' for line in lines if line) + '</body></html>'
    return subject, plain, body


def main():
    import argparse
    from daily_common import ROOT, now_et
    parser = argparse.ArgumentParser(description='Validate or append an explicit source-bound research priority review; no email or trade.')
    parser.add_argument('--root', type=Path, default=ROOT)
    parser.add_argument('--input', type=Path, required=True)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    result = apply_priority_review(args.root, read_json(args.input), current=now_et(), apply=args.apply)
    print('priority_review=' + result['status'] + ' canonical_effect=false email_sent=false')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
