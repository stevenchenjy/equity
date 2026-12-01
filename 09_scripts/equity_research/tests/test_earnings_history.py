import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from _support import SCRIPT_DIR


class EarningsHistoryTests(unittest.TestCase):
    def command(self, root, *flags):
        return subprocess.run([sys.executable, str(SCRIPT_DIR / 'run_earnings_survival.py'),
                               '--root', str(root), '--verify-history', *flags],
                              text=True, capture_output=True, timeout=45)

    def test_missing_ledger_fails_closed_without_creating_study(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            result = self.command(root)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(json.loads(result.stdout)['status'], 'unverified')
            self.assertEqual(list(root.iterdir()), [])

    def test_history_cannot_capture_or_apply(self):
        with tempfile.TemporaryDirectory() as tmp:
            for flags in [('--capture',), ('--apply',), ('--confirm-release', 'unused')]:
                with self.subTest(flags=flags):
                    result = self.command(tmp, *flags)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_registered_reader_replays_original_inputs_and_keeps_live_capture_gated(self):
        from earnings_survival_history import _extract_reader, SCRIPTS, IMPLEMENTATION
        from earnings_survival import OUTPUT, POLICY
        with tempfile.TemporaryDirectory() as tmp:
            scratch = Path(tmp)
            snapshot, root = scratch / 'reader', scratch / 'data'
            _extract_reader(snapshot)
            shutil.copytree(snapshot / '01_policies', root / '01_policies')
            # Create a public one-row fixture with the unchanged archived registration command.
            initialize = '''
import sys
from datetime import datetime
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import earnings_survival as study
rows = []
root = Path(sys.argv[2])
study._register(root, rows, datetime.now(study.ET))
study._append(root, b'', rows)
'''
            subprocess.run([sys.executable, '-I', '-B', '-c', initialize, str(snapshot / SCRIPTS), str(root)],
                           check=True, capture_output=True, text=True)
            ledger = root / OUTPUT / 'ledger.jsonl'
            before = ledger.read_bytes()
            live = subprocess.run([sys.executable, str(SCRIPT_DIR / 'run_earnings_survival.py'), '--root',
                                   str(root), '--capture'], check=True, capture_output=True, text=True)
            reasons = [item['code'] for item in json.loads(live.stdout)['dependencies']]
            self.assertIn('survival_frozen_version_identity_changed', reasons)
            self.assertEqual(before, ledger.read_bytes())
            (root / POLICY).write_text('{}')  # The archived policy is independent of later rules.
            verified = self.command(root)
            self.assertEqual(verified.returncode, 0, verified.stdout)
            receipt = json.loads(verified.stdout)
            self.assertEqual((receipt['records'], receipt['retained_inputs']), (1, 1))
            self.assertEqual(receipt['implementation_sha256'], IMPLEMENTATION)
            self.assertEqual(receipt['ledger_sha256'], hashlib.sha256(before).hexdigest())
            self.assertIs(receipt['capital_authority'], False)
            self.assertEqual(before, ledger.read_bytes())
            original_input = next((root / OUTPUT / 'inputs').iterdir())
            original_input.write_bytes(b'changed')
            failed = self.command(root)
            self.assertEqual(failed.returncode, 1)
            self.assertEqual(json.loads(failed.stdout)['reason'], 'survival_retained_input_changed')
            row = json.loads(before)
            row['implementation_dependencies'] = {}
            ledger.write_text(json.dumps(row) + '\n')
            failed = self.command(root)
            self.assertEqual(failed.returncode, 1)
            self.assertEqual(json.loads(failed.stdout)['reason'], 'survival_historical_registration_mismatch')
