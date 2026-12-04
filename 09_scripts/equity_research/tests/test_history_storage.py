"""Storage changes must preserve ordinary readers, exact receipts and publication."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from _support import SCRIPT_DIR
import daily_common as common


class HistoryStorageTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="equity-history-storage-")
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name).resolve()
        self.root_patch = patch.object(common, "ROOT", self.root)
        self.root_patch.start()
        self.addCleanup(self.root_patch.stop)
        warnings_patch = patch.object(common, "_HISTORY_STORAGE_WARNED", set())
        warnings_patch.start()
        self.addCleanup(warnings_patch.stop)
        self.path = self.root / "04_research/company_research/opportunities.local/run_history/test.json"
        self.text = '{"history": "' + 'retained source evidence ' * 60000 + '"}\n'

    def assert_no_temporary_files(self):
        self.assertFalse([p for p in self.root.rglob('*') if p.name.startswith('.')])

    def test_current_inputs_wrong_namespaces_and_non_json_never_compress(self):
        paths = (
            "04_research/company_research/opportunities.local/store.json",
            "04_research/company_research/opportunities.local/inputs/receipt.json",
            "04_research/company_research/other.local/history/receipt.json",
            "05_risk_and_positions/current_account_state.local.json",
            "04_research/company_research/opportunities.local/run_history/receipt.csv",
        )
        with patch.object(common.sys, 'platform', 'darwin'), patch.object(common.subprocess, 'run') as run:
            for relative in paths:
                target = self.root / relative
                common.atomic_write_text(target, self.text)
                self.assertEqual(target.read_bytes(), self.text.encode())
            run.assert_not_called()
        self.assert_no_temporary_files()

    def test_small_history_and_non_darwin_keep_normal_exact_bytes(self):
        with patch.object(common.sys, 'platform', 'darwin'), patch.object(common.subprocess, 'run') as run:
            common.atomic_write_text(self.path, 'small\r\nUnicode: é\n')
            run.assert_not_called()
        self.assertEqual(self.path.read_bytes(), 'small\r\nUnicode: é\n'.encode())
        with patch.object(common.sys, 'platform', 'linux'), patch.object(common.subprocess, 'run') as run:
            common.atomic_write_text(self.path, self.text)
            run.assert_not_called()
        self.assertEqual(self.path.read_bytes(), self.text.encode())
        self.assert_no_temporary_files()

    def test_missing_failed_and_timed_out_native_tool_keep_valid_publication(self):
        failures = (FileNotFoundError('ditto'), subprocess.CalledProcessError(1, ['ditto']),
                    subprocess.TimeoutExpired(['ditto'], 30))
        for error in failures:
            with self.subTest(error=type(error).__name__):
                with patch.object(common.sys, 'platform', 'darwin'), patch.object(common.subprocess, 'run', side_effect=error):
                    common.atomic_write_text(self.path, self.text)
                self.assertEqual(self.path.read_bytes(), self.text.encode())
                self.assert_no_temporary_files()

    def test_native_decline_keeps_valid_bytes_and_cleans_stage(self):
        def ordinary_copy(command, **kwargs):
            shutil.copy2(command[-2], command[-1])
        with patch.object(common.sys, 'platform', 'darwin'), patch.object(common.subprocess, 'run', side_effect=ordinary_copy):
            common.atomic_write_text(self.path, self.text)
        self.assertEqual(self.path.read_bytes(), self.text.encode())
        self.assert_no_temporary_files()

    def test_eligible_native_fallback_has_one_content_free_warning_per_reason(self):
        with self.assertLogs('daily_common', level='WARNING') as captured:
            with patch.object(common.sys, 'platform', 'darwin'), patch.object(common.subprocess, 'run', side_effect=FileNotFoundError('native tool')):
                common.atomic_write_text(self.path, self.text)
                common.atomic_write_text(self.path, self.text)
        self.assertEqual(len(captured.records), 1)
        self.assertIn('reason=native_compression_failed', captured.output[0])
        self.assertNotIn(str(self.path), captured.output[0])
        self.assertNotIn('retained source evidence', captured.output[0])
        self.assertEqual(self.path.read_bytes(), self.text.encode())

    def test_exclusive_history_never_overwrites_existing_or_racing_creator(self):
        retained = self.root / "08_reviews/analyst_followthrough.local/short_assessments/inputs/receipt.json"
        common.write_retained_history_exclusive(retained, b'original', root=self.root)
        with self.assertRaises(FileExistsError):
            common.write_retained_history_exclusive(retained, b'replacement', root=self.root)
        self.assertEqual(retained.read_bytes(), b'original')
        raced = retained.with_name('race.json')
        def race(source, destination, **kwargs):
            Path(destination).write_bytes(b'concurrent winner')
            raise FileExistsError(destination)
        with patch.object(common.os, 'link', side_effect=race):
            with self.assertRaises(FileExistsError):
                common.write_retained_history_exclusive(raced, b'loser', root=self.root)
        self.assertEqual(raced.read_bytes(), b'concurrent winner')
        self.assert_no_temporary_files()

    def test_exclusive_helper_rejects_current_inputs(self):
        current = self.root / '04_research/company_research/opportunities.local/store.json'
        with self.assertRaisesRegex(ValueError, 'retained_history_path_required'):
            common.write_retained_history_exclusive(current, b'not admitted', root=self.root)
        self.assertFalse(current.exists())

    @unittest.skipUnless(sys.platform == 'darwin', 'native APFS integration')
    def test_native_atomic_writer_keeps_exact_readable_json_with_smaller_allocation(self):
        current = self.root / '04_research/company_research/opportunities.local/store.json'
        current.parent.mkdir(parents=True)
        current.write_bytes(b'current source input remains untouched')
        guard = (current.read_bytes(), current.stat().st_ino, current.stat().st_mtime_ns)
        common.atomic_write_text(self.path, self.text)
        self.assertEqual(self.path.read_bytes(), self.text.encode())
        self.assertTrue(self.path.stat().st_flags & stat.UF_COMPRESSED)
        self.assertLess(self.path.stat().st_blocks * 512, len(self.text.encode()) // 2)
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        self.assertEqual((current.read_bytes(), current.stat().st_ino, current.stat().st_mtime_ns), guard)
        self.assert_no_temporary_files()

    @unittest.skipUnless(sys.platform == 'darwin', 'native APFS integration')
    def test_native_document_tracking_addition_is_allowed_but_other_flags_fall_back(self):
        real_run = subprocess.run
        for extra, should_compress in ((stat.UF_TRACKED, True), (stat.UF_NODUMP, False)):
            with self.subTest(extra=extra):
                def add_flag(command, **kwargs):
                    result = real_run(command, **kwargs)
                    candidate = Path(command[-1])
                    os.chflags(candidate, candidate.stat().st_flags | extra)
                    return result
                with patch.object(common.subprocess, 'run', side_effect=add_flag):
                    common.atomic_write_text(self.path, self.text)
                self.assertEqual(self.path.read_bytes(), self.text.encode())
                self.assertEqual(bool(self.path.stat().st_flags & stat.UF_COMPRESSED), should_compress)
                self.assert_no_temporary_files()

    @unittest.skipUnless(sys.platform == 'darwin', 'native APFS integration')
    def test_native_exclusive_raw_receipt_is_compressed_and_single_linked(self):
        receipt = self.root / '08_reviews/analyst_followthrough.local/short_assessments/inputs/receipt.json'
        raw = self.text.encode()
        common.write_retained_history_exclusive(receipt, raw, root=self.root)
        self.assertEqual(hashlib.sha256(receipt.read_bytes()).digest(), hashlib.sha256(raw).digest())
        self.assertTrue(receipt.stat().st_flags & stat.UF_COMPRESSED)
        self.assertEqual(receipt.stat().st_nlink, 1)
        self.assert_no_temporary_files()

    @unittest.skipUnless(sys.platform == 'darwin', 'native APFS integration')
    def test_native_corrupt_compressed_candidate_is_rejected(self):
        real_run = subprocess.run
        def wrong_compressed_bytes(command, **kwargs):
            source, destination = Path(command[-2]), Path(command[-1])
            wrong = destination.parent / 'wrong.json'
            wrong.write_bytes(b'x' * source.stat().st_size)
            shutil.copystat(source, wrong)
            substituted = [*command[:-2], str(wrong), str(destination)]
            return real_run(substituted, **kwargs)
        with patch.object(common.subprocess, 'run', side_effect=wrong_compressed_bytes):
            common.atomic_write_text(self.path, self.text)
        self.assertEqual(self.path.read_bytes(), self.text.encode())
        self.assertFalse(self.path.stat().st_flags & stat.UF_COMPRESSED)
        self.assert_no_temporary_files()

if __name__ == '__main__':
    unittest.main()
