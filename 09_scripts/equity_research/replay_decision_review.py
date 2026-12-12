"""No-send measurement on exact retained email inputs. No mutable account or quote substitutes."""
from __future__ import annotations

import argparse
from collections import Counter
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
import re
from time import monotonic

from active_config import allocation_review
from daily_common import canonical_sha256, read_csv
from decision_summary import build_summary, material_changes, render_summary
from delivery_assessments import _actions, _archived_receipt_baseline
from household_planning import allocation_gaps
from portfolio_comparison import replay
from portfolio_construction import remaining_core_floor_cost
from run_full_universe_market_data import APPROVED_CANDIDATE_TICKERS
from workflow_evaluation import aware

LEDGER = '07_automation/email_delivery/daily_delivery_ledger.csv'
ARCHIVE = '07_automation/email_delivery/sent_decisions.local'


def archived(root, digest, extension):
    if not re.fullmatch('[a-f0-9]{64}', digest):
        raise ValueError('archive_digest_missing')
    path = root / ARCHIVE / (digest + extension)
    if path.is_symlink():
        raise ValueError('unexpected_archive_alias')
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != digest:
        raise ValueError('archive_hash_changed')
    return raw


def policy_effect(d, floor, cap):
    """Old funding arithmetic only. Household observations and marked inventory stay separate."""
    result = dict(floor_pct=floor, stock_cap_pct=cap)
    household = d.get('household_planning') or {}
    if household.get('status') == 'observed':
        total = Decimal(household['household_total_usd'])
        core = Decimal(household['core_value_usd'])
        stocks = Decimal(household['individual_stock_value_usd'])
        gap, room = allocation_gaps(total, core, stocks, Decimal(str(floor)), Decimal(str(cap)))
        result.update(observation_at=household['observed_at'],
                      observed_core_gap_usd=gap, observed_stock_room_usd=room,
                      ledger_matches=household.get('chase_ledger_matches'))
    marked = d['capital_decision'].get('household_allocation') or {}
    if household and marked.get('status') != 'marked':
        result['funding_blocker'] = marked.get('reason', 'household_marks_missing')
        return result
    if not d.get('market_gate', {}).get('passed'):
        result['funding_blocker'] = 'price_gate_not_passed'
        return result
    names = set(d['allocation_policy']['core_tickers'])
    held = d.get('held_positions', [])
    quotes = {r['ticker']: float(r['current_price']) for r in d.get('watch_candidates', []) + held
              if r['ticker'] in names and r.get('current_price')}
    if set(quotes) != names:
        result['funding_blocker'] = 'both_core_prices_not_retained'
        return result
    total = float(marked.get('planning_total_usd', d['account']['account_total_value']))
    core = float(marked['core_before_usd']) if marked else sum(
        quotes[r['ticker']]*float(r['current_shares']) for r in held if r['ticker'] in names)
    result['whole_share_floor_cost_usd'] = round(remaining_core_floor_cost(account_total=total,
        current_core_value=core, core_minimum_pct=floor, core_unit_prices=list(quotes.values())), 2)
    return result


def structure(d):
    """Recompute analytical projection only. Keep the historic funding decision untouched."""
    cap = d['capital_decision']
    policy = d['allocation_policy']
    comparison = replay(d)
    research = d.get('research_opportunities') or {}
    held = {r['ticker'] for r in d.get('held_positions', [])}
    outside = {r['ticker']: dict(state=r.get('state'), blockers=r.get('blockers', []))
               for r in research.get('decision_candidates', []) if r['ticker'] not in held | APPROVED_CANDIDATE_TICKERS}
    bindings = cap.get('source_bindings', {})
    evidence = {k: bindings.get(k) for k in (
        '00_project_control/active_production_config.json', '05_risk_and_positions/current_account_state.local.json',
        '05_risk_and_positions/current_positions.local.csv', '05_risk_and_positions/current_open_orders.local.json',
        '03_source_data/equity_research/market_data_snapshot.csv', '05_risk_and_positions/investment_plans.local.json',
        '04_data/equity_research/company_valuation_admissions.local.json',
        '04_research/company_research/thesis_dossiers.local.json')}
    proposal = allocation_review()
    return dict(generated_at=d['generated_at'], market_session=cap.get('market_data_timestamp'),
        account_version=d.get('account_input_version'), bound_versions=evidence,
        missing_version_ids=[p for p, digest in evidence.items() if not digest],
        original_policy=policy, original_funding=policy_effect(d, policy['core_minimum_pct'], policy['stock_maximum_pct']),
        proposed_funding=policy_effect(d, proposal['requested']['core_minimum_pct'],
                                       proposal['separate_cap_proposal']['active_stock_hard_cap_pct']),
        accepted_drafts=len(_actions(d)), covered_candidates=len(d.get('watch_candidates', [])),
        outside_seed=outside, comparisons=comparison['completed_comparisons'],
        preference=comparison['portfolio_preference'], proposed_pairs=len(comparison['proposals']),
        blockers=comparison['blockers'], case_blockers={k: v['blockers'] for k, v in comparison['investment_cases'].items()})


def evaluate(root: Path, count: int):
    start = monotonic()
    rows = [r for r in read_csv(root / LEDGER) if r['status'] == 'sent']
    days = sorted({r['cycle_date'] for r in rows})[-count:]
    sessions = {}
    receipts = []
    for day in days:
        prior = None
        for row in sorted((r for r in rows if r['cycle_date'] == day), key=lambda r: aware(r['timestamp'])):
            rec = dict(at=row['timestamp'], sha256=row['decision_sha256'], text=row['brief_text_sha256'],
                       html=row['brief_html_sha256'])
            receipts.append(rec)
            try:
                raw = archived(root, rec['sha256'], '.json')
                text = archived(root, rec['text'], '.txt').decode()
                archived(root, rec['html'], '.html')
                d = json.loads(raw)
                rec.update(bytes_verified=True, words=len(text.split()), schema=d['schema_version'])
                rec['baseline'] = _archived_receipt_baseline(row, root=root)['status']
                if d.get('delivery_assessment'):
                    envelope = d['delivery_assessment']
                    rec['canonical'] = envelope['canonical_decision_sha256']
                    d = json.loads(archived(root, rec['canonical'], '.json'))
                    if canonical_sha256(d) != envelope['canonical_content_sha256']:
                        raise ValueError('canonical_reference_changed')
                if not d.get('capital_decision') or not d.get('allocation_policy'):
                    rec['excluded'] = 'risk_or_status_only_no_capital_snapshot'
                    continue
                if d['cycle_date'] != day or aware(d['generated_at']) > aware(row['timestamp']):
                    raise ValueError('decision_clock_mismatch')
                measurement = structure(d)
                # Only previously bound, hash-checked source attachments may supplement an archived decision.
                d['decision_summary'] = build_summary(d, root=root)
                rec.update(checks=len(d['decision_summary']['user_tasks']),
                           unreadable_entries=len(d['decision_summary']['presentation_issues']),
                           new_summary_words=len(render_summary(d)[1].split()))
                if prior is not None:
                    change = material_changes(prior, d, root=root)
                    rec.update(delta=change, delta_words=len(render_summary(d, change)[1].split()) if change['material'] else 0)
                prior = d
                sessions[day] = {**measurement, 'last_usable_receipt': row['timestamp']}
            except (ValueError, OSError, KeyError, TypeError, ArithmeticError) as error:
                rec['excluded'] = str(error)
    deltas = [r for r in receipts if 'delta' in r]
    return dict(schema='equity_decision_replay_v1', email_attempted=False, authority='retained_projection_only',
        limits=['No replacement of historical observations with current data. Exact archive bytes and version identifiers checked separately.',
                'Source and account hashes identify versions. Full private input trees are not reconstructed for historic decisions.',
                'First intraday baseline per date is excluded from change counts. Risk and status envelopes are separate.',
                'Changes measure distinct facts, not delivery permission, usefulness ratings, fills, trades or investment performance.'],
        totals=dict(delivery_dates=len(days), capital_dates=len(sessions),
                    distinct_market_sessions=len({d['market_session'] for d in sessions.values() if d['market_session']}),
                    receipts=len(receipts), verified_bytes=sum(r.get('bytes_verified',False) for r in receipts),
                    receipt_types=dict(Counter(r.get('baseline','unknown') for r in receipts)),
                    no_capital_snapshot_days=sorted(set(days)-sessions.keys()), comparisons=sum(d['comparisons'] for d in sessions.values()),
                    proposals=sum(d['proposed_pairs'] for d in sessions.values()),
                    original_drafts_last_snapshot=sum(d['accepted_drafts'] for d in sessions.values()),
                    same_day_pairs=len(deltas), distinct_changes=sum(r['delta']['material'] for r in deltas),
                    repeated_facts=sum(not r['delta']['material'] for r in deltas),
                    original_pair_words=sum(r['words'] for r in deltas), changed_only_words=sum(r['delta_words'] for r in deltas),
                    elapsed_seconds=round(monotonic()-start,3)), sessions=sessions, receipts=receipts)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--runtime', type=Path, required=True)
    parser.add_argument('--sessions', type=int, choices=range(10,21), default=18)
    args = parser.parse_args()
    print(json.dumps(evaluate(args.runtime.resolve(), args.sessions), indent=2))
