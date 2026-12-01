from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from _support import SCRIPT_DIR  # noqa: F401
from create_daily_decision_and_brief import publish_decision_artifacts
from daily_common import (ROOT, DAILY_DECISION_JSON_PATH, DAILY_DECISION_REPORT_PATH,
                          DAILY_BRIEF_TEXT_PATH, DAILY_BRIEF_HTML_PATH, DAILY_DECISION_STATE_PATH)

PATHS = [path.relative_to(ROOT) for path in (DAILY_DECISION_JSON_PATH, DAILY_DECISION_REPORT_PATH,
            DAILY_BRIEF_TEXT_PATH, DAILY_BRIEF_HTML_PATH, DAILY_DECISION_STATE_PATH)]


class PublicationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()

    def write(self, generation):
        data = {"generation": generation}
        return publish_decision_artifacts(self.root, data, generation, generation, generation, data)

    def contents(self):
        return [json.loads((self.root / path).read_bytes())["generation"] if path.suffix == ".json"
                else (self.root / path).read_text() for path in PATHS]

    def test_interruption_cannot_expose_mixed_output(self):
        self.write("first")
        replace = os.replace

        def interrupt(src, dst):
            if Path(dst).name in {"current", "daily_email_brief.html"}:
                raise OSError("simulated stopped publisher")
            return replace(src, dst)

        with patch("os.replace", side_effect=interrupt), self.assertRaises(OSError):
            self.write("second")
        self.assertEqual(self.contents(), ["first"] * 5)
        self.write("second")
        self.assertEqual(self.contents(), ["second"] * 5)

    def test_readers_remain_pinned_across_switch_and_manifest_verifies_aliases(self):
        from decision_publication import MEMBERS, snapshot_paths
        from account_feedback_store import read
        from short_assessment import _inside
        from post_delivery_publication import _source_path
        import send_daily_email as sender
        self.write("old")
        pinned = snapshot_paths(self.root, MEMBERS)
        self.write("new")
        for name, old_path in pinned.items():
            if Path(name) in PATHS:
                raw = old_path.read_text()
                if Path(name).suffix == ".json":
                    raw = json.loads(raw)["generation"]
                self.assertEqual(raw, "old")
            current = (self.root / name).read_bytes()
            self.assertEqual(read(self.root, name), current)
            self.assertEqual(_inside(self.root, name).read_bytes(), current)
            self.assertEqual(_source_path(self.root, name).read_bytes(), current)
        with patch.object(sender, "ROOT", self.root), patch.object(sender, "DAILY_DECISION_JSON_PATH", self.root / PATHS[0]), \
                patch.object(sender, "DAILY_BRIEF_TEXT_PATH", self.root / PATHS[2]), \
                patch.object(sender, "DAILY_BRIEF_HTML_PATH", self.root / PATHS[3]):
            captured = sender._publication_files()
            self.write("third")
            self.assertTrue(all(path.parent == captured[0].parent for path in captured))
            self.assertEqual(captured[1].read_text(), "new")
        alias = self.root / PATHS[0]
        alias.unlink()
        alias.symlink_to(pinned[str(PATHS[0])])
        with self.assertRaisesRegex(ValueError, "alias_invalid"):
            snapshot_paths(self.root, MEMBERS)

    def test_stopped_initial_migration_preserves_all_legacy_bytes_and_retries(self):
        for path in PATHS:
            target = self.root / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(json.dumps({"generation": "legacy"}) if path.suffix == ".json" else "legacy")
        replace = os.replace
        def interrupt(src, dst):
            if Path(dst) == self.root / PATHS[2]:
                raise OSError("stopped while migrating existing public paths")
            return replace(src, dst)
        with patch("os.replace", side_effect=interrupt), self.assertRaises(OSError):
            self.write("candidate")
        self.assertEqual(self.contents(), ["legacy"] * 5)
        self.write("candidate")
        self.assertEqual(self.contents(), ["candidate"] * 5)

    def test_account_pending_generation_invalidates_all_prior_action_surfaces_together(self):
        from decision_publication import DECISION, TEXT, HTML, REPORT, STATE, STORE, publish_account_update
        self.write("accepted")
        replace = os.replace
        def interrupt(src, dst):
            if Path(dst) == self.root / STORE / "current":
                raise OSError("stopped account publisher")
            return replace(src, dst)
        with patch("os.replace", side_effect=interrupt), self.assertRaises(OSError):
            publish_account_update(self.root, b"await research", b"<p>await research</p>")
        self.assertEqual(self.contents(), ["accepted"] * 5)
        generation = publish_account_update(self.root, b"await research", b"<p>await research</p>")
        self.assertEqual(publish_account_update(self.root, b"await research", b"<p>await research</p>"), generation)
        self.assertEqual((self.root / REPORT).read_bytes(), (self.root / TEXT).read_bytes())
        self.assertEqual((self.root / HTML).read_text(), "<p>await research</p>")
        decision = json.loads((self.root / DECISION).read_bytes())
        self.assertFalse(decision["send_recommended"])
        self.assertFalse(decision["automatic_action_allowed"])
        self.assertEqual(decision["publication_status"], "awaiting_recomposition")
        state = json.loads((self.root / STATE).read_bytes())
        self.assertEqual(state["generation"], "accepted")
        self.assertEqual(state["publication_status"], decision["publication_status"])

    def test_pre_generation_rollback_keeps_identical_files_and_allows_readoption(self):
        from decision_publication import STORE, MEMBERS, verify, materialize_for_rollback
        self.write("accepted")
        proof = verify(self.root)
        with self.assertRaisesRegex(ValueError, "rollback_identity_mismatch"):
            materialize_for_rollback(self.root, "0" * 64)
        materialize_for_rollback(self.root, proof["generation"])
        self.assertTrue(all(not (self.root / member).is_symlink() for member in MEMBERS))
        self.assertEqual(self.contents(), ["accepted"] * 5)
        self.assertTrue((self.root / STORE / "generations" / proof["generation"] / "manifest.json").is_file())
        self.write("next")
        self.assertEqual(self.contents(), ["next"] * 5)

    def test_account_writer_waits_for_generation_switch_and_then_invalidates_it(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event
        import account_access as account
        import decision_publication as pub
        self.write("original")
        at_pointer, release, waiting = Event(), Event(), Event()
        replace = pub._replace_link
        def switch(path, target):
            if path.name == "current":
                at_pointer.set()
                if not release.wait(3):
                    raise RuntimeError("generation test timeout")
            return replace(path, target)
        def composer():
            with account.publication_guard(self.root, account.capture_version(self.root)):
                return self.write("computed")
        def record_account():
            waiting.set()
            with account.account_lock(self.root):
                observed = pub.verify(self.root)
                pub.publish_account_update(self.root, b"pending", b"<p>pending</p>")
                return observed
        with patch.object(pub, "_replace_link", side_effect=switch), ThreadPoolExecutor(max_workers=2) as pool:
            composing = pool.submit(composer)
            self.assertTrue(at_pointer.wait(2))
            updating = pool.submit(record_account)
            self.assertTrue(waiting.wait(2))
            self.assertFalse(updating.done())
            self.assertEqual(self.contents(), ["original"] * 5)
            release.set()
            committed = composing.result(timeout=3)
            consumed = updating.result(timeout=3)
        self.assertEqual(consumed["generation"], committed)
        self.assertEqual(pub.verify(self.root)["kind"], "account_update_pending")

    def test_manifest_binds_release_inputs_and_component_validity(self):
        import decision_publication as publication
        import subprocess
        version = '4' * 64
        source = 'b' * 64
        expiry = '2026-11-30T15:03:00-05:00'
        decision = {'generated_at': '2026-11-30T15:00:00-05:00', 'account_input_version': version,
                    'workflow_integrity': {'input_hashes': {'file.csv': source, 'absent.csv': None}},
                    'intraday_portfolio_risk': {'expires_at': expiry},
                    'plan_continuity': {'plans': [{'plan_id': 'plan', 'version': 2, 'valid_until': expiry}]},
                    'capital_decision': {}}
        publish_decision_artifacts(self.root, decision, 'report', 'text', 'html', {})
        proof = publication.verify(self.root)['provenance']
        revision = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=SCRIPT_DIR, text=True).strip()
        self.assertEqual(proof['release'], {'revision': revision, 'basis': 'source_checkout', 'supervisor_revision': None, 'acceptance_receipt_sha256': None})
        self.assertEqual(proof['account_input_version'], version)
        self.assertEqual(proof['source_bindings']['workflow'], {'file.csv': source, 'absent.csv': None})
        self.assertIsNone(proof['validity']['publication_expires_at'])
        self.assertEqual(proof['validity']['intraday_risk_expires_at'], expiry)
        self.assertEqual(proof['validity']['plan_expiries'], [{'plan_id': 'plan', 'version': 2, 'valid_until': expiry}])

    def test_production_requires_current_selection_supervisor_and_clean_release_sources(self):
        import decision_publication as publication
        import release_acceptance
        import run_runtime_scheduler as supervisor
        revision = '1' * 40
        selected = {'revision': revision, 'receipt': 'a' * 64}
        (self.root / '.git').mkdir()
        with (patch.object(supervisor, 'PRODUCTION_RUNTIME_ROOT', self.root),
              patch.object(publication, 'ROOT', self.root),
              patch.object(release_acceptance, 'git', side_effect=lambda root, command, *args:
                           revision.encode() if command == 'rev-parse' else b'') as git,
              patch.object(release_acceptance, 'selected', return_value=selected),
              patch.dict(os.environ, {'PHASE5R_RUNTIME_COMMIT': revision})):
            with self.assertRaisesRegex(ValueError, 'provenance_incomplete'):
                self.write('missing account and sources')
            data = {'account_input_version': '2' * 64, 'generated_at': '2026-11-30T14:00:00-05:00',
                    'workflow_integrity': {'input_hashes': {'test.csv': '3' * 64}}}
            publish_decision_artifacts(self.root, data, 'report', 'plain', 'html', {})
            original = publication.verify(self.root)
            self.assertEqual(original['provenance']['release'], {'revision': revision, 'basis': 'accepted_runtime',
                                                                  'supervisor_revision': revision, 'acceptance_receipt_sha256': 'a' * 64})
            with patch.dict(os.environ, {'PHASE5R_RUNTIME_COMMIT': 'd' * 40}), self.assertRaisesRegex(ValueError, 'release_identity'):
                self.write('wrong supervisor')
            with patch.dict(selected, revision='c' * 40), self.assertRaisesRegex(ValueError, 'release_identity'):
                self.write('wrong selection')
            git.side_effect = lambda root, command, *args: revision.encode() if command == 'rev-parse' else b'changed.py'
            with self.assertRaisesRegex(ValueError, 'release_identity'):
                self.write('changed executable source')
            self.assertEqual(publication.verify(self.root), original)
            git.side_effect = lambda root, command, *args: revision.encode() if command == 'rev-parse' else b''
            # The lock-owning parent can invoke the installed feedback-refresh without a supervisor commit.
            with patch.dict(os.environ, {'PHASE5R_RUNTIME_JOB': 'dailyrefresh'}):
                os.environ.pop('PHASE5R_RUNTIME_COMMIT')
                publish_decision_artifacts(self.root, data, 'report', 'plain', 'html', {})
                release = publication.verify(self.root)['provenance']['release']
                self.assertEqual(release, {'revision': revision, 'basis': 'accepted_runtime',
                                           'supervisor_revision': None, 'acceptance_receipt_sha256': 'a' * 64})

    def test_v1_without_provenance_remains_readable_and_rollback_materializes(self):
        import shutil
        import decision_publication as publication
        from daily_common import canonical_sha256
        self.write('historical')
        store = self.root / publication.STORE
        current = (store / 'current').resolve()
        manifest = json.loads((current / 'manifest.json').read_bytes())
        del manifest['provenance']
        historical = current.parent / canonical_sha256(manifest)
        shutil.copytree(current, historical)
        path = historical / 'manifest.json'
        path.unlink()
        path.write_bytes(publication.encode(manifest))
        publication._replace_link(store / 'current', str(historical.relative_to(store)))
        proof = publication.verify(self.root)
        self.assertNotIn('provenance', proof)
        self.assertEqual(proof['generation'], historical.name)
        publication.materialize_for_rollback(self.root, historical.name)
        self.assertEqual(self.contents(), ['historical'] * 5)
        self.write('new')
        self.assertIn('provenance', publication.verify(self.root))
