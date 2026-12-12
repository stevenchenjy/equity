"""Synthetic reviewed filings, durable receipts and a mocked transport."""
import json
import unittest
from copy import deepcopy
from datetime import timedelta
from hashlib import sha256

from _support import SCRIPT_DIR  # noqa: F401
from daily_common import atomic_write_json, sha256_file
from decision_summary import build_summary, material_changes
import delivery_assessments as delivery
import send_daily_email as sender
from test_assessment_sender import adopted_sender, at
import test_delivery_assessments as fixtures
from test_owner_review_delivery import save_decision


class MaterialEventTests(unittest.TestCase):
    def test_customer_default(self):
        with adopted_sender() as (root, clock, decision, credentials, smtp):
            for name in delivery.REQUIRED_PRIORITY_INPUTS:
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                if not path.exists():
                    path.write_text('{}' if name.endswith('.json') else 'ticker,shares\nSYN,1\n')
            decision['capital_decision'] = {'decisions': []}
            atomic_write_json(root / delivery.DECISION_REL, decision)

            fixture = fixtures.DeliveryAssessmentTests()
            fixture.root = root

            def compose(accession, reason, raw):
                t = clock['now']
                name = f'02_filings/issuer_filings/SYN/{accession}/primary_document.raw'
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(raw)
                proposal = fixture.priority_proposal(current=t)
                proposal.update(change_basis='new_primary_evidence', review_summary='Review the largest customer exposure.')
                entry = proposal['entries'][0]
                source = entry['sources'][0]
                source.update(path=name, sha256=sha256_file(path))
                entry.update(judgment='risk_review', reason=reason,
                             next_step='Review the effect on collections and liquidity.',
                             material_event=dict(event_id=accession, source_sha256=source['sha256'],
                                                 assumption='customer_credit', materiality='material'))
                self.assertEqual(delivery.apply_priority_review(root, proposal, current=t, apply=True)['status'],
                                 'recorded')
                decision['generated_at'] = t.isoformat()
                decision['analyst_priority_review'] = delivery.priority_review_context(root, t)
                self.assertEqual(decision['analyst_priority_review']['status'], 'current')
                delivery.validate_priority_context(decision, root=root, current=t)
                decision['decision_summary'] = build_summary(decision)
                save_decision(decision)
                return deepcopy(decision)

            before = compose('0000123456-26-000001', 'Customer concentration needs review.',
                             'One buyer accounts for most sales.')
            self.assertEqual(sender.send_once(smtp, delivery_mode='scheduled_brief', scheduled_slot='morning'), 0)
            clock['now'] = at(11)
            raw = 'The largest customer defaulted.'
            after = compose('0000123456-26-000002',
                            'A newly filed statement confirms the largest customer defaulted.', raw)
            self.assertEqual(material_changes(before, after)['changed_priority_tickers'], ['SYN'])
            self.assertEqual(sender.send_once(smtp, delivery_mode='intraday_alert'), 0)
            self.message = smtp.return_value.__enter__.return_value.send_message.call_args.args[0]
            for part in self.message.iter_parts():
                self.assertIn('largest customer defaulted', part.get_content())
                self.assertIn('customer credit', part.get_content())
            credentials.reset_mock()
            for minute, data in [(5, raw), (10, raw), (15, raw + '\n')]:
                clock['now'] = at(11, minute)
                repeated = compose('0000123456-26-000002', 'The largest customer has defaulted.', data)
                self.assertEqual(delivery.advice_meaning_key(after), delivery.advice_meaning_key(repeated))
                self.assertFalse(material_changes(after, repeated)['material'])
                self.assertEqual(sender.send_once(smtp, delivery_mode='intraday_alert'), 0)
                credentials.assert_not_called()
            rows = [r for r in sender.read_csv(sender.DAILY_DELIVERY_LEDGER_PATH) if r['status'] == 'sent']
            self.assertEqual(len(rows), 2)
            for row in rows:
                self.assertEqual(delivery._archived_receipt_baseline(row, root=root)['status'], 'verified')
            archived = json.loads((root / delivery.ARCHIVE_REL / (rows[-1]['decision_sha256'] + '.json')).read_bytes())
            self.envelope = delivery.validate_envelope(archived)
            self.assertEqual(self.envelope['changed_priority_tickers'], ['SYN'])
            self.journal = delivery._priority_store(root, clock['now'])
            self.assertEqual(len(self.journal['records']), 5)
            source = self.journal['records'][-1]['entries'][0]['sources'][0]
            (root / source['path']).write_text('corrupt')
            self.assertEqual(delivery.priority_review_context(root, clock['now'])['status'], 'unverified')

    def test_issuer_identity_and_source_binding(self):
        fixture = fixtures.DeliveryAssessmentTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        t = fixtures.NOW
        proposal = fixture.priority_proposal()
        entry = proposal['entries'][0]
        source = entry['sources'][0]
        source['path'] = '03_source_data/equity_research/official_news_events.local.json'
        url = 'https://example.invalid/press/default'
        identity = sha256(('SYN\n' + url).encode()).hexdigest()
        row = dict(ticker='SYN', event_id=identity, url=url, published_at=source['available_at'],
                   source_type='official_issuer_announcement', review_required=True, title='Buyer default')
        event = entry['material_event'] = dict(event_id=identity, assumption='customer_credit',
                                               materiality='critical')

        def validate(**edits):
            path = fixture.root / source['path']
            atomic_write_json(path, dict(events=[{**row, **edits}], schema_version='phase5r_official_news_events_v1'))
            source['sha256'] = event['source_sha256'] = sha256_file(path)
            return delivery.apply_priority_review(fixture.root, proposal, current=t)

        for edits in [dict(ticker='ABC'), dict(url=url + '2'), dict(source_type='unverified'),
                      dict(published_at=(t + timedelta(hours=1)).isoformat())]:
            with self.subTest(edits=edits), self.assertRaises(ValueError):
                validate(**edits)
        self.assertEqual(validate()['status'], 'validated')
        for edits in [dict(event_id='f' * 64), dict(source_sha256='0' * 64),
                      dict(assumption='new wording'), dict(materiality='unknown')]:
            bad = deepcopy(proposal)
            bad['entries'][0]['material_event'].update(edits)
            with self.subTest(edits=edits), self.assertRaises(ValueError):
                delivery.apply_priority_review(fixture.root, bad, current=t)
