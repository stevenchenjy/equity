from __future__ import annotations

import copy
from datetime import datetime, timedelta
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from _support import SCRIPT_DIR, visible_html_text  # noqa: F401
from daily_common import ET, atomic_write_json, canonical_sha256, sha256_file
from opportunity_contract import AUTHORITY
import delivery_assessments as delivery

NOW = datetime(2026, 10, 22, 11, tzinfo=ET)


def action_row(ticker='SYN', quantity=1):
    return {'ticker': ticker, 'decision': 'ACTIONABLE_BUY', 'shares': quantity,
        'estimated_notional': 100.0 * quantity, 'thesis_summary': 'Synthetic accepted company case.',
        'strategy_source': {'strategy_id': 'synthetic-reviewed', 'version': 1},
        'blockers': [], 'order_draft': {'side': 'buy', 'entry_order_type': 'LIMIT',
            'entry_limit': 100.0, 'entry_window': {'session': '2026-10-22',
                'starts_at': '2026-10-22T09:45:00-04:00', 'ends_at': '2026-10-22T15:30:00-04:00'},
            'time_in_force': 'DAY', 'trigger_rule': 'Synthetic source-bound entry condition.',
            'portfolio_weight_before': 0.0, 'portfolio_weight_after': 2.5,
            'cash_before': 1200.0, 'estimated_cash_after': 1100.0,
            'planned_total_loss': 10.0, 'planned_account_risk_pct': 0.25,
            'risk_model': 'observed_price_invalidation', 'invalidation_price': 90.0,
            'initial_reassessment_price': 120.0, 'invalidation_rule': 'Synthetic primary evidence fails.',
            'reassessment_rule': 'Review by the retained deadline.',
            'cancel_conditions': ['Skip if the current quote exceeds the limit.'],
            'cost_assumption': 'Synthetic no-cost fixture; not an execution observation.'}}


class DeliveryAssessmentTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.config = {'notifications': {'mandatory_daily_briefs': True, 'intraday_alerts_enabled': True,
            'delivery_assessment_effective_from': '2026-10-22', 'delivery_windows_et': [
                {'id': 'morning', 'start': '09:30', 'end': '10:30', 'refresh_not_before': '08:00'},
                {'id': 'afternoon', 'start': '14:30', 'end': '15:05', 'refresh_not_before': '13:30'}]}}
        atomic_write_json(self.root / delivery.CONFIG_REL, self.config)
        for relative in delivery.REQUIRED_PRIORITY_INPUTS:
            path = self.root / relative; path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('{}' if relative.endswith('.json') else 'ticker,shares\nSYN,1\n')
        self.decision = {'generated_at': NOW.isoformat(), 'cycle_date': NOW.date().isoformat(),
            'assessment_delivery_policy': delivery.delivery_policy_context(self.root),
            'analyst_priority_review': delivery.priority_review_context(self.root, NOW),
            'capital_decision': {'decisions': [], 'market_data_timestamp': '2026-10-21'},
            'boundaries': {'broker_connected': False, 'broker_account_read': False,
                'order_code_created': False, 'trade_placed': False}}
        atomic_write_json(self.root / delivery.DECISION_REL, self.decision)

    def eligible(self, decision=None, rows=None, current=NOW, mode='intraday_alert', slot=None):
        with patch.object(delivery, 'validate_current_publication'):
            return delivery.delivery_eligibility(decision or self.decision, root=self.root,
                current=current, rows=rows or [], mode=mode, scheduled_slot=slot)

    def archive(self, decision=None, status='sent', stamp=None, reason=''):
        d = decision or self.decision
        from capital_presentation import action_lines
        if d.get('schema_version') in {'equity_mandatory_status_brief_v1', 'equity_mandatory_status_brief_v2'}:
            _, text, document = delivery.render_failure_brief(d)
        elif 'delivery_assessment' in d:
            _, text, document = delivery.render_intraday_alert(d)
        else:
            lines = ['Synthetic delivered report']
            labels = {'ACTIONABLE_BUY': 'BUY', 'ACTIONABLE_ADD': 'ADD', 'REDUCE_REVIEW': 'REDUCE REVIEW', 'EXIT_REVIEW': 'EXIT REVIEW'}
            for row in d.get('capital_decision', {}).get('decisions', []):
                if row.get('order_draft'):
                    lines += [labels[row['decision']] + ' — ' + row['ticker'], *action_lines(row)]
            for entry in d.get('analyst_priority_review', {}).get('entries', []):
                lines += [entry['ticker'], entry['reason'], entry['next_step']]
            text = '\n'.join(lines)
            import html
            document = '<body>' + ''.join('<p>' + html.escape(line) + '</p>' for line in lines) + '</body>'
        contents = [('decision_sha256', '.json', json.dumps(d, sort_keys=True).encode()),
            ('brief_text_sha256', '.txt', text.encode()), ('brief_html_sha256', '.html', document.encode())]
        result = {'timestamp': (stamp or NOW - timedelta(hours=1)).isoformat(),
            'cycle_date': NOW.date().isoformat(), 'status': status, 'reason': reason}
        for key, suffix, raw in contents:
            digest = hashlib.sha256(raw).hexdigest(); path = self.root / delivery.ARCHIVE_REL / (digest + suffix)
            path.parent.mkdir(parents=True, exist_ok=True); path.write_bytes(raw); result[key] = digest
        return result

    def priority_proposal(self, tickers=('SYN',), current=NOW):
        source = self.root / '08_reviews/synthetic-primary.json'
        source.parent.mkdir(parents=True, exist_ok=True); source.write_text('{"synthetic_fact":1}')
        receipt = {'path': str(source.relative_to(self.root)), 'sha256': sha256_file(source),
            'available_at': (current - timedelta(minutes=1)).isoformat(), 'source_url': 'https://www.sec.gov/Archives/synthetic'}
        return {'schema_version': 'equity_research_priority_review_v1', 'reviewed_at': current.isoformat(),
            'next_review_at': (current + timedelta(hours=3)).isoformat(), 'reviewer': 'Synthetic analyst',
            'change_basis': 'completed_analysis', 'review_summary': 'Prioritize a sourced unresolved earnings gap.',
            'basis_decision_sha256': sha256_file(self.root / delivery.DECISION_REL),
            'entries': [{'ticker': ticker, 'reason': ticker + ' has a decision-relevant source-bound gap.',
                'next_step': 'Complete the company-specific downside case.', 'sources': [receipt]} for ticker in tickers], **AUTHORITY}

    def test_mandatory_briefs_each_window_even_unchanged_and_owner_alert_do_not_replace_checkpoint(self):
        morning = datetime(2026, 10, 22, 9, 45, tzinfo=ET)
        owner = self.archive(status='owner_review_sent', stamp=morning - timedelta(hours=1))
        result = self.eligible(rows=[owner], current=morning, mode='scheduled_brief', slot='morning')
        self.assertTrue(result['eligible']); self.assertFalse(result['purpose_completed'])
        sent = self.archive(stamp=morning, reason=delivery.PURPOSE_MARKER + result['purpose_key'] + ';scheduled_slot=morning')
        again = self.eligible(rows=[owner, sent], current=morning + timedelta(minutes=1), mode='scheduled_brief', slot='morning')
        self.assertFalse(again['eligible']); self.assertTrue(again['purpose_completed'])
        afternoon = self.eligible(rows=[owner, sent], current=NOW.replace(hour=14, minute=45), mode='scheduled_brief', slot='afternoon')
        self.assertTrue(afternoon['eligible'])

    def test_quiet_initial_and_identical_repeat_quote_score_clock_and_queue_changes(self):
        self.assertEqual(self.eligible()['reason'], 'initial_alert_baseline_quiet')
        row = self.archive()
        newer = copy.deepcopy(self.decision)
        newer.update(generated_at=(NOW + timedelta(minutes=1)).isoformat(),
            independent_market_discovery={'top_stocks': [{'ticker': 'RAW', 'score': 999}]},
            research_backlog={'priority_queue': [{'ticker': 'RAW'}]}, account={'marked_total': 9000})
        self.assertFalse(self.eligible(newer, [row])['eligible'])

    def test_new_action_alert_and_latest_only_a_b_a(self):
        a = self.archive()
        b = copy.deepcopy(self.decision); b['capital_decision']['decisions'] = [action_row()]
        first = self.eligible(b, [a]); self.assertTrue(first['eligible'])
        bsent = self.archive(b, stamp=NOW - timedelta(minutes=20))
        changed_back = copy.deepcopy(self.decision)
        changed_back['capital_decision']['decisions'] = [{'ticker': 'SYN', 'decision': 'NO_ACTION',
            'shares': 0, 'order_draft': None, 'blockers': ['primary_thesis_invalidated']}]
        reverse = self.eligible(changed_back, [a, bsent])
        self.assertTrue(reverse['eligible']); self.assertEqual(reverse['removed_action_tickers'], ['SYN'])
        self.assertNotEqual(first['purpose_key'], reverse['purpose_key'])
        self.assertFalse(self.eligible(b, [a, bsent])['eligible'])

    def test_expiry_alone_does_not_send_withdrawal(self):
        before = copy.deepcopy(self.decision); before['capital_decision']['decisions'] = [action_row()]
        sent = self.archive(before)
        after = copy.deepcopy(self.decision); after['capital_decision']['decisions'] = [
            {'ticker': 'SYN', 'decision': 'BLOCKED', 'shares': 0, 'order_draft': None, 'blockers': ['review_due']}]
        self.assertFalse(self.eligible(after, [sent])['eligible'])

    def test_unknown_claim_missing_or_corrupt_any_archive_body_blocks_extra(self):
        for status in ('send_claimed', 'delivery_unknown', 'owner_review_delivery_unknown'):
            with self.subTest(status=status):
                row = self.archive(status=status)
                self.assertFalse(self.eligible(rows=[row])['eligible'])
                self.assertIn('existing_', self.eligible(rows=[row])['reason'])
        row = self.archive()
        path = self.root / delivery.ARCHIVE_REL / (row['brief_html_sha256'] + '.html')
        path.write_text('corrupt')
        self.assertEqual(self.eligible(rows=[row])['reason'], 'latest_delivery_archive_unverified')

    def test_matching_sent_resolves_claim_but_other_purpose_does_not(self):
        claimed = self.archive(status='send_claimed', reason='scheduled_slot=morning')
        sent = {**claimed, 'timestamp': (NOW - timedelta(minutes=59)).isoformat(), 'status': 'sent'}
        self.assertEqual(self.eligible(rows=[claimed, sent])['reason'], 'unchanged_action_and_priority')
        wrong = {**sent, 'reason': 'scheduled_slot=afternoon'}
        self.assertEqual(self.eligible(rows=[claimed, wrong])['reason'], 'existing_send_claimed')

    def test_market_holiday_weekend_and_early_close(self):
        row = self.archive()
        for current in [NOW.replace(hour=9, minute=29), NOW.replace(hour=16),
                datetime(2026, 10, 24, 11, tzinfo=ET), datetime(2026, 11, 26, 11, tzinfo=ET),
                datetime(2026, 11, 27, 13, tzinfo=ET)]:
            with self.subTest(current=current):
                self.assertFalse(self.eligible(rows=[row], current=current)['eligible'])
        self.assertTrue(delivery.market_session_open(datetime(2026, 11, 27, 12, 59, tzinfo=ET)))

    def test_priority_writer_source_history_recompose_and_substantive_alert_without_trade(self):
        baseline = self.archive()
        proposal = self.priority_proposal()
        self.assertEqual(delivery.apply_priority_review(self.root, proposal, current=NOW)['status'], 'validated')
        self.assertFalse((self.root / delivery.STORE_REL).exists())
        result = delivery.apply_priority_review(self.root, proposal, current=NOW, apply=True)
        self.assertEqual(result['status'], 'recorded')
        context = delivery.priority_review_context(self.root, NOW)
        self.assertEqual(context['status'], 'current')
        new = copy.deepcopy(self.decision); new['analyst_priority_review'] = context
        eligibility = self.eligible(new, [baseline])
        self.assertTrue(eligibility['eligible']); self.assertTrue(eligibility['priority_changed'])
        self.assertFalse(eligibility['action_changed'])
        atomic_write_json(self.root / delivery.DECISION_REL, new)
        self.assertEqual(delivery.priority_review_context(self.root, NOW)['status'], 'current')
        self.assertEqual(delivery.apply_priority_review(self.root, proposal, current=NOW, apply=True)['status'], 'already_recorded')
        sent = self.archive(new, stamp=NOW)
        self.assertFalse(self.eligible(new, [baseline, sent], current=NOW + timedelta(minutes=1))['eligible'])
        retained = self.root / context['entries'][0]['sources'][0]['path']
        retained.write_text('corrupt primary bytes')
        self.assertEqual(delivery.priority_review_context(self.root, NOW)['status'], 'unverified')

    def test_issuer_names_survive_priority_and_held_review_in_both_email_alternatives(self):
        from decision_summary import build_summary, summary_markdown
        from email_brief import render_email

        proposal = self.priority_proposal()
        note = "Compare CoreWeave and CrowdStrike with ServiceNow and NextEra Energy."
        step = "Check BlackRock and DoorDash disclosures in the 10-K. The FCF example is $1.25."
        proposal["review_summary"] = note
        proposal["entries"][0].update(reason=note, next_step=step,
            held_research=dict(valuation_input=step, falsifier=note, recorded_shares=1))
        delivery.apply_priority_review(self.root, proposal, current=NOW, apply=True)
        decision = dict(self.decision, analyst_priority_review=delivery.priority_review_context(self.root, NOW))
        self.assertEqual(decision["analyst_priority_review"]["entries"][0]["held_research"]["valuation_input"], step)
        decision["decision_summary"] = build_summary(decision)
        self.assertFalse(decision["decision_summary"]["presentation_issues"])
        _, text, html = render_email(decision)
        for body in (text, visible_html_text(html), summary_markdown(decision)):
            self.assertIn(note, body)
            self.assertIn(step, body)

    def test_priority_prose_checked_before_writing_and_without_rewriting_units(self):
        proposal = self.priority_proposal()
        entry = proposal["entries"][0]
        note = "The FY27 base sensitivity in the 10-K assumes FCF of $1.25 per share."
        entry.update(reason=note, held_research=dict(valuation_input=note, recorded_shares=1,
                                                     falsifier="Claims exceed the modeled amount."))
        for field, key, bad in ((entry, "reason", "ExistingOctober-quarter research FCF43.777B less2.088BSBC"),
                                (entry, "reason", "ExistingOctober-quarter research"),
                                (entry, "reason", "New verifiedDecember11sales of0.4and0.3shares leave0.3"),
                                (entry, "next_step", "Before17:15review, reconcile any actual cancellation or fill readback"),
                                (entry, "next_step", "Check CrowdStrike unfilled5-share125DAY"),
                                (entry["held_research"], "valuation_input", "remaining1sharebuy320.80and"),
                                (entry, "next_step", "**Unrendered markdown**"),
                                (entry["held_research"], "falsifier", "Verify assetfunding and recoveryeconomics."),
                                (entry["held_research"], "valuation_input", "The base requires forward90.52.")):
            original = field[key]
            field[key] = bad
            with self.assertRaisesRegex(ValueError, "joined_tokens|bare_markdown"):
                delivery.apply_priority_review(self.root, proposal, current=NOW, apply=True)
            self.assertFalse((self.root / delivery.STORE_REL).exists())
            field[key] = original
        delivery.apply_priority_review(self.root, proposal, current=NOW, apply=True)
        self.assertEqual(delivery.priority_review_context(self.root, NOW)["entries"][0]["reason"], note)

    def test_order_review_survives_only_proved_policy_migration_not_new_investment_advice(self):
        import migrate_allocation_policy as migration
        from test_allocation_policy_migration import DurablePolicyMigrationTests
        from decision_summary import build_summary
        DurablePolicyMigrationTests().fixture(self.root, matching_snapshot=True)
        order = dict(order_id="test-order", status="open", side="buy", ticker="SYN", remaining_quantity=2)
        atomic_write_json(self.root / migration.ORDERS, {"orders": [order]})
        proposal = self.priority_proposal()
        proposal["entries"][0]["order_tasks"] = [dict(order_id="other", kind="review_cancellation")]
        with self.assertRaisesRegex(ValueError, "priority_order_task_identity_invalid"):
            delivery.apply_priority_review(self.root, proposal, current=NOW)
        proposal["entries"][0]["order_tasks"][0]["order_id"] = order["order_id"]
        delivery.apply_priority_review(self.root, proposal, current=NOW, apply=True)
        proof = migration.migrate(self.root, apply=True, request_reference="Synthetic migration fixture")
        decision = dict(self.decision, tactical_review={"open_orders": {"orders": [order]}})
        def task():
            decision["analyst_priority_review"] = delivery.priority_review_context(self.root, NOW)
            self.assertEqual(decision["analyst_priority_review"]["status"], "inputs_changed")
            summary = build_summary(decision, root=self.root)
            self.assertEqual(summary["signals"]["priority"], {})
            return summary["user_tasks"][0]["kind"]
        self.assertEqual(task(), "review_cancellation")
        Path(proof["receipt_path"]).write_text("{}")
        self.assertEqual(task(), "verify_order_status")

    def test_priority_top_three_authority_clocks_and_changed_account(self):
        proposal = self.priority_proposal(('ONE', 'TWO', 'THREE'))
        for mutate in [lambda p: p.update(capital_authority=True),
                lambda p: p.update(reviewed_at=(NOW + timedelta(minutes=1)).isoformat()),
                lambda p: p['entries'].append(copy.deepcopy(p['entries'][0])),
                lambda p: p['entries'][0]['sources'][0].update(sha256='0' * 64)]:
            bad = copy.deepcopy(proposal); mutate(bad)
            with self.assertRaises((ValueError, KeyError)):
                delivery.apply_priority_review(self.root, bad, current=NOW)
        delivery.apply_priority_review(self.root, proposal, current=NOW, apply=True)
        account = self.root / '05_risk_and_positions/current_account_state.local.json'
        account.write_text('{"cash_available":99}')
        self.assertEqual(delivery.priority_review_context(self.root, NOW)['status'], 'inputs_changed')

    def test_failure_briefs_truthful_missing_pending_failed_and_no_stale_trade_context(self):
        morning = NOW.replace(hour=9, minute=45)
        cases = [None, {'cycle_date': '2026-10-21', 'started_at': '2026-10-21T08:00:00-04:00', 'outcome': 'failed'},
            {'cycle_date': '2026-10-22', 'started_at': '2026-10-22T08:00:00-04:00'},
            {'cycle_date': '2026-10-22', 'started_at': '2026-10-22T08:00:00-04:00',
                'completed_at': '2026-10-22T09:00:00-04:00', 'outcome': 'failed'}]
        expected = ['missing_current_window_handoff', 'missing_current_window_handoff', 'current_refresh_pending', 'current_refresh_failed']
        for state, status in zip(cases, expected):
            with self.subTest(status=status):
                path = self.root / delivery.REFRESH_REL
                if state is not None: atomic_write_json(path, state)
                artifact = delivery.build_failure_brief(self.root, morning, 'morning', 'refresh_not_ready')
                self.assertEqual(artifact['status'], status)
                self.assertNotIn('capital_decision', artifact); self.assertNotIn('held_positions', artifact)
                self.assertEqual(delivery.validate_failure_brief(artifact, root=self.root, current=morning), artifact)
                self.assertTrue(self.eligible(artifact, current=morning, mode='scheduled_brief', slot='morning')['eligible'])
                bad = copy.deepcopy(artifact); bad['order_draft'] = {'quantity': 1}
                with self.assertRaises(ValueError):delivery.validate_failure_brief(bad, root=self.root, current=morning)
        artifact = delivery.build_failure_brief(self.root, morning, 'morning', 'refresh_not_ready')
        atomic_write_json(self.root / delivery.REFRESH_REL, {'new_current_fact': True})
        with self.assertRaises(ValueError):delivery.validate_failure_brief(artifact, root=self.root, current=morning)

    def test_status_brief_uses_current_brand_shell_without_changing_typed_scope(self):
        artifact = delivery.build_failure_brief(self.root, NOW.replace(hour=9, minute=45),
            'morning', 'capital_decision_inputs_changed_recompose_required')
        original = copy.deepcopy(artifact)
        subject, text, document = delivery.render_failure_brief(artifact)
        visible = visible_html_text(document)
        self.assertIn('max-width:600px', document)
        self.assertIn('<meta name="viewport"', document)
        self.assertIn('<h1', document)
        self.assertIn('Research status', visible)
        self.assertIn('Mandatory morning brief', visible)
        for message in [artifact['status_summary'], artifact['verification_scope'],
                'Status only — no current trading instruction',
                'No earlier price, DAY order or trading quantity is renewed by this status update.']:
            self.assertIn(message, text)
            self.assertIn(message, visible)
        for body in (text, visible):
            self.assertIn('Required market session: ' + artifact['market_sessions']['required'], body)
            self.assertIn('Latest validated source close: unavailable', body)
        bad = copy.deepcopy(artifact)
        bad['market_sessions']['latest_validated'] = '2099-12-31'
        bad['decision_fingerprint'] = delivery.canonical_sha256({k:v for k,v in bad.items()
            if k not in {'generated_at', 'decision_fingerprint'}})
        with self.assertRaises(ValueError):
            delivery.validate_failure_brief_archive(bad)
        self.assertEqual(artifact, original)
        self.assertIn('This is not a reviewed HOLD decision.', text)
        self.assertIn('Failure code: capital_decision_inputs_changed_recompose_required', visible)
        for body in (text, visible):
            self.assertIn('This failure code does not identify which input changed.', body)
            self.assertIn('Compare the current input hashes with those saved in the capital decision.', body)
            self.assertNotIn('including the delivery ledger', body)
        self.assertIn('Owner: scheduled research service / workspace maintainer.', visible)
        self.assertEqual(subject, delivery._render_legacy_failure_brief(artifact)[0])
        self.assertNotIn('capital_decision', artifact)
        self.assertNotIn('held_positions', artifact)
        self.assertNotIn('BUY —', visible)
        self.assertNotIn('SELL —', visible)
        self.assertNotIn('HOLD —', visible)
        self.assertEqual(hashlib.sha256(text.encode()).hexdigest(),
            hashlib.sha256(delivery.render_failure_brief(artifact)[1].encode()).hexdigest())
        self.assertEqual(hashlib.sha256(document.encode()).hexdigest(),
            hashlib.sha256(delivery.render_failure_brief(artifact)[2].encode()).hexdigest())

    def legacy_status(self, *args):
        artifact = delivery.build_failure_brief(self.root, *args)
        artifact['schema_version'] = 'equity_mandatory_status_brief_v1'
        artifact.pop('market_sessions')
        artifact['decision_fingerprint'] = delivery.canonical_sha256({k:v for k,v in artifact.items()
            if k not in {'generated_at', 'decision_fingerprint'}})
        return artifact

    def test_exact_legacy_status_bodies_remain_verified_but_rehashed_tampering_does_not(self):
        import html
        artifact = self.legacy_status(NOW - timedelta(hours=1),
            'morning', 'refresh_not_ready')
        lines = [artifact['headline'], 'Observed: ' + artifact['generated_at'], artifact['status_summary'],
            artifact['verification_scope'], 'No earlier price, DAY order or trading quantity is renewed by this status update.',
            'Next: await a validated research publication; unresolved data and research requirements remain effective.']
        legacy_text = '\n\n'.join(lines) + '\n'
        legacy_html = ('<!doctype html><html lang="en"><head><meta charset="utf-8"></head><body>'
            + ''.join('<p>' + html.escape(line) + '</p>' for line in lines) + '</body></html>\n')
        row = self.archive(artifact)
        for key, suffix, body in [('brief_text_sha256', '.txt', legacy_text),
                ('brief_html_sha256', '.html', legacy_html)]:
            digest = hashlib.sha256(body.encode()).hexdigest()
            (self.root / delivery.ARCHIVE_REL / (digest + suffix)).write_text(body)
            row[key] = digest
        self.assertEqual(delivery._archived_receipt_baseline(row, root=self.root)['status'], 'status_only')
        self.assertNotEqual(row['brief_html_sha256'],
            hashlib.sha256(delivery.render_failure_brief(artifact)[2].encode()).hexdigest())
        # A new filename/ledger hash cannot make altered trading text a typed
        # status archive. Keep exact historical format verification effective.
        forged = legacy_html.replace('</body>', '<p>BUY — SYN, 1 share</p></body>')
        digest = hashlib.sha256(forged.encode()).hexdigest()
        (self.root / delivery.ARCHIVE_REL / (digest + '.html')).write_text(forged)
        row['brief_html_sha256'] = digest
        self.assertEqual(delivery._archived_receipt_baseline(row, root=self.root)['status'], 'unverified')

    def test_prior_failure_cards_keep_their_exact_historical_delivery_proof(self):
        artifact = self.legacy_status(NOW - timedelta(hours=1),
            'morning', 'workflow_earnings_events_changed_recompose_required')
        row = self.archive(artifact)
        _, text, document = delivery._render_prior_failure_cards(artifact)
        for key, suffix, body in [('brief_text_sha256', '.txt', text),
                ('brief_html_sha256', '.html', document)]:
            digest = hashlib.sha256(body.encode()).hexdigest()
            (self.root / delivery.ARCHIVE_REL / (digest + suffix)).write_text(body)
            row[key] = digest
        self.assertEqual(delivery._archived_receipt_baseline(row, root=self.root)['status'], 'status_only')

    def test_previous_capital_failure_copy_keeps_exact_archive_proof(self):
        artifact = self.legacy_status(NOW.replace(hour=9, minute=45),
            'morning', 'capital_decision_inputs_changed_recompose_required')
        row = self.archive(artifact)
        self.assertEqual(delivery._archived_receipt_baseline(row, root=self.root)['status'], 'status_only')
        _, text, document = delivery.render_failure_brief(artifact)
        old_detail = 'The current capital decision no longer matches its bound inputs, including the delivery ledger.'
        new_detail = 'At least one bound input differs from the published capital decision. This failure code does not identify which input changed.'
        old_step = 'Reconcile the changed input and regenerate the capital decision and email; verify source bindings before delivery.'
        new_step = 'Compare the current input hashes with those saved in the capital decision. Rebuild the decision and verify the new email text and HTML before delivery.'
        for key, suffix, body in [('brief_text_sha256', '.txt', text),
                ('brief_html_sha256', '.html', document)]:
            old_body = body.replace(new_detail, old_detail).replace(new_step, old_step)
            self.assertNotEqual(old_body, body)
            digest = hashlib.sha256(old_body.encode()).hexdigest()
            (self.root / delivery.ARCHIVE_REL / (digest + suffix)).write_text(old_body)
            row[key] = digest
            expected = 'unverified' if suffix == '.txt' else 'status_only'
            self.assertEqual(delivery._archived_receipt_baseline(row, root=self.root)['status'], expected)

    def test_alert_envelope_exact_action_render_scope_and_original_archive(self):
        baseline = self.archive()
        current = copy.deepcopy(self.decision); current['capital_decision']['decisions'] = [action_row()]
        original = self.archive(current, stamp=NOW - timedelta(minutes=10))
        eligibility = self.eligible(current, [baseline])
        envelope = delivery.delivery_envelope(current, eligibility, canonical_decision_sha256=original['decision_sha256'])
        enriched = {**current, 'delivery_assessment': envelope}
        self.assertEqual(delivery.validate_envelope(enriched), envelope)
        subject, text, document = delivery.render_intraday_alert(enriched)
        from capital_presentation import action_lines
        self.assertIn('BUY — SYN', text)
        for line in action_lines(action_row()):
            self.assertIn(line, text); self.assertIn(line, visible_html_text(document))
        sent = self.archive(enriched, stamp=NOW)
        self.assertEqual(delivery.latest_receipt_baseline([sent], root=self.root, current=NOW)['status'], 'verified')
        for changes in [{'changed_action_tickers': ['OTHER']}, {'removed_action_tickers': ['SYN']}, {'arbitrary': True}]:
            bad = copy.deepcopy(enriched); bad['delivery_assessment'].update(changes)
            bad['delivery_assessment']['envelope_sha256'] = canonical_sha256({k: v for k, v in bad['delivery_assessment'].items() if k != 'envelope_sha256'})
            with self.assertRaises(ValueError):delivery.validate_envelope(bad)

    def test_intraday_priority_includes_risk_context_without_changing_alert_authority(self):
        from test_held_position_risk import HeldPositionRiskTests
        import held_position_risk as risk
        fixture = HeldPositionRiskTests(); fixture.setUp(); self.addCleanup(fixture.doCleanups)
        fixture.plans['plans'][0]['status'] = 'expired_pending_verification'
        fixture.write_csv(risk.MARKET, fixture.quotes[:1])
        fixture.decision['market_gate'] = {'passed': False, 'failures': ['BBB:market_row_missing']}
        for version in ('equity_direct_action_email_v5', 'equity_attention_email_v4', 'equity_attention_email_v3'):
            with self.subTest(version=version):
                current = copy.deepcopy(self.decision)
                current['email_brief_version'] = version
                current['analyst_priority_review'] = {'status': 'current', 'entries': [
                    {'ticker': 'SYN', 'reason': 'New source-backed research judgment.',
                     'next_step': 'Complete the stated company scope.'}]}
                before = delivery.advice_projection(current)
                current['held_position_risk'] = fixture.build()
                self.assertEqual(delivery.advice_projection(current), before)
                eligibility = {'eligible': True, 'mode': 'intraday_alert',
                    'purpose_key': 'alert:2026-10-22:' + 'a' * 64 + ':' + 'b' * 64,
                    'meaning_key': delivery.advice_meaning_key(current), 'action_changed': False,
                    'priority_changed': True, 'changed_action_tickers': [], 'removed_action_tickers': []}
                current['delivery_assessment'] = delivery.delivery_envelope(current, eligibility,
                    canonical_decision_sha256='c' * 64)
                _, text, document = delivery.render_intraday_alert(current)
                visible = visible_html_text(document)
                for expected in ('AAA — PLAN EXPIRED', 'BBB — UNVERIFIED', '-30.00%',
                                 'New source-backed research judgment.', 'No new or repeated trading instruction'):
                    self.assertIn(expected, text)
                    self.assertIn(expected, visible)
                self.assertNotIn('BUY —', text)
                self.assertNotIn('SELL —', text)

    def test_verified_contiguous_status_briefs_do_not_acknowledge_or_retract_advice(self):
        action = copy.deepcopy(self.decision); action['capital_decision']['decisions'] = [action_row()]
        sent = self.archive(action, stamp=NOW - timedelta(hours=2))
        artifact = delivery.build_failure_brief(self.root, NOW - timedelta(hours=1), 'morning', 'refresh_not_ready')
        status_sent = self.archive(artifact, stamp=NOW - timedelta(minutes=59),
            reason='scheduled_slot=morning')
        status_claim = {**status_sent, 'status': 'send_claimed',
            'timestamp': (NOW - timedelta(hours=1)).isoformat()}
        # Historical proof uses retained typed fields, not today's changed refresh state.
        atomic_write_json(self.root / delivery.REFRESH_REL, {'new_current_refresh': True})
        again = self.eligible(action, [sent, status_claim, status_sent])
        self.assertEqual(again['reason'], 'unchanged_action_and_priority')
        changed = copy.deepcopy(action); changed['capital_decision']['decisions'] = [action_row(quantity=2)]
        self.assertTrue(self.eligible(changed, [sent, status_claim, status_sent])['eligible'])
        baseline = delivery.latest_receipt_baseline([sent, status_claim, status_sent], root=self.root, current=NOW)
        self.assertEqual(baseline['receipt_sha256'], canonical_sha256(status_sent))
        self.assertEqual(baseline['advice_receipt_sha256'], canonical_sha256(sent))
        # A typed checkpoint is not enough to seed advice; every skipped archive is verified.
        self.assertEqual(self.eligible(action, [status_sent])['reason'], 'initial_alert_baseline_quiet')
        (self.root / delivery.ARCHIVE_REL / (status_sent['brief_html_sha256'] + '.html')).write_text('corrupt')
        self.assertEqual(self.eligible(action, [sent, status_sent])['reason'], 'latest_delivery_archive_unverified')

    def test_priority_survives_real_calendar_repoll_and_generated_valuation_but_not_real_changes(self):
        from earnings_events import POLICY_REL, EVENTS_REL, refresh_events
        from daily_common import ROOT
        from test_earnings_events import feed, row
        policy_path = self.root / POLICY_REL
        policy_path.parent.mkdir(parents=True, exist_ok=True)
        policy_path.write_bytes((ROOT / POLICY_REL).read_bytes())
        model = self.root / '04_data/equity_research/valuation_research_inputs.local.json'
        atomic_write_json(model, {'models': [{'ticker': 'SYN', 'fair_value': 125}]})
        def refresh(current, session='time-after-hours'):
            return refresh_events(self.root, current=current, clock=lambda: current,
                fetcher=lambda day, _: feed(day, [row('SYN', session)] if day == NOW.date() else []))
        refresh(NOW - timedelta(minutes=2))
        proposal = self.priority_proposal()
        delivery.apply_priority_review(self.root, proposal, current=NOW, apply=True)
        store_bytes = (self.root / delivery.STORE_REL).read_bytes()
        # The actual append-only store holds references; another valid scan must
        # preserve logical meaning while original receipt clocks remain immutable.
        index = json.loads((self.root / EVENTS_REL).read_text())
        self.assertTrue(index['scans'][0].get('path')); self.assertNotIn('dates', index['scans'][0])
        refresh(NOW + timedelta(minutes=1))
        atomic_write_json(self.root / '04_data/equity_research/valuation_inputs.local.json',
            {'prepared_at_utc': (NOW + timedelta(minutes=1)).isoformat(), 'bundle_sha256': 'new generated projection'})
        self.assertEqual(delivery.priority_review_context(self.root, NOW + timedelta(minutes=1))['status'], 'current')
        self.assertEqual((self.root / delivery.STORE_REL).read_bytes(), store_bytes)
        refresh(NOW + timedelta(minutes=2), session='time-pre-market')
        self.assertEqual(delivery.priority_review_context(self.root, NOW + timedelta(minutes=2))['status'], 'inputs_changed')
        # Source integrity is independently effective even if a summary were unchanged.
        index = json.loads((self.root / EVENTS_REL).read_text())
        scan = json.loads((self.root / index['scans'][0]['path']).read_text())
        actual = next(day['source']['path'] for day in scan['dates'] if day['events'])
        (self.root / actual).write_text('corrupt source bytes')
        self.assertEqual(delivery.priority_review_context(self.root, NOW + timedelta(minutes=2))['status'], 'unverified')

    def test_durable_valuation_assumption_change_invalidates_priority(self):
        model = self.root / '04_data/equity_research/valuation_research_inputs.local.json'
        atomic_write_json(model, {'fair_value': 125})
        delivery.apply_priority_review(self.root, self.priority_proposal(), current=NOW, apply=True)
        atomic_write_json(model, {'fair_value': 130})
        self.assertEqual(delivery.priority_review_context(self.root, NOW)['status'], 'inputs_changed')

    def test_calendar_row_reordering_is_not_a_priority_change_but_market_context_is(self):
        from earnings_events import POLICY_REL, refresh_events
        from daily_common import ROOT
        from test_earnings_events import feed, row
        policy = self.root / POLICY_REL
        policy.parent.mkdir(parents=True, exist_ok=True)
        policy.write_bytes((ROOT / POLICY_REL).read_bytes())
        rows = [{**row('SYN'), 'marketCap': '$7,922,781,200'}, row('OTHER')]
        def refresh(current, values):
            return refresh_events(self.root, current=current, clock=lambda: current,
                fetcher=lambda day, _: feed(day, values if day == NOW.date() else []))
        refresh(NOW - timedelta(minutes=1), rows)
        delivery.apply_priority_review(self.root, self.priority_proposal(), current=NOW, apply=True)
        refresh(NOW + timedelta(minutes=1), list(reversed(rows)))
        # The calendar's original bytes and parsed rows are still validated.
        # Provider sorting alone changes row_index, not the company evidence.
        self.assertEqual(delivery.priority_review_context(self.root, NOW + timedelta(minutes=1))['status'], 'current')
        # These are the actual types of newly observed changes from October22;
        # neither can be dismissed as a collector clock or journal append.
        for key, value in [('marketCap', '$7,692,570,600'), ('noOfEsts', '6'),
                           ('epsForecast', '$1.10'), ('time', 'time-pre-market')]:
            with self.subTest(key=key):
                changed = copy.deepcopy(rows); changed[0][key] = value
                refresh(NOW + timedelta(minutes=2), changed)
                self.assertEqual(delivery.priority_review_context(self.root, NOW + timedelta(minutes=2))['status'], 'inputs_changed')
                refresh(NOW + timedelta(minutes=2), rows)

    def test_priority_survives_rss_channel_clock_but_changed_news_and_corruption_are_effective(self):
        from official_news import MANIFEST_PATH, load_manifest, refresh_news
        from test_official_news import SOURCE, feed
        manifest = load_manifest(MANIFEST_PATH); manifest['sources'] = [SOURCE]
        manifest_path = self.root / '01_policies/synthetic_official_news.json'
        atomic_write_json(manifest_path, manifest)
        status_path = self.root / '03_source_data/equity_research/official_news_status.local.json'
        events_path = self.root / '03_source_data/equity_research/official_news_events.local.json'
        def refresh(current, channel_clock, title='Results'):
            payload = feed(title=title, date='Thu, 22 Oct 2026 12:00:00 GMT').replace(b'<channel>',
                ('<channel><lastBuildDate>' + channel_clock + '</lastBuildDate>').encode())
            return refresh_news(now=current, manifest_path=manifest_path, status_path=status_path,
                events_path=events_path, fetcher=lambda *_: payload)
        refresh(NOW - timedelta(minutes=1), 'one')
        delivery.apply_priority_review(self.root, self.priority_proposal(), current=NOW, apply=True)
        old_response = json.loads(status_path.read_text())['sources'][0]['response_sha256']
        refresh(NOW + timedelta(minutes=1), 'two')
        self.assertNotEqual(json.loads(status_path.read_text())['sources'][0]['response_sha256'], old_response)
        self.assertEqual(delivery.priority_review_context(self.root, NOW + timedelta(minutes=1))['status'], 'current')
        refresh(NOW + timedelta(minutes=2), 'three', title='Material new outlook')
        self.assertEqual(delivery.priority_review_context(self.root, NOW + timedelta(minutes=2))['status'], 'inputs_changed')
        current_events = json.loads(events_path.read_text()); current_events['events'][0]['title'] = 'tampered'
        atomic_write_json(events_path, current_events)
        self.assertEqual(delivery.priority_review_context(self.root, NOW + timedelta(minutes=2))['status'], 'unverified')


if __name__ == '__main__':
    unittest.main()
