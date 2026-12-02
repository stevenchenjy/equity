"""Private file ownership, no-follow paths and portable count-only exports."""

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from . import custody
from .evidence import evidence, health_history, receipt_digest
from .report import save
from experiments.phase_vi.shadow.common import stamp


class Custody(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name).resolve()
        self.base = self.home / "owner-only-reports"
        self.outside = self.home / "elsewhere"
        self.outside.mkdir(mode=0o700)
        source = self.home / "source"
        source.mkdir(mode=0o700)
        self.source = source
        self.clock = stamp("2026-12-02T20:00:00Z")
        patcher = patch.object(custody, "PRIVATE", self.base)
        patcher.start()
        self.addCleanup(patcher.stop)
        source_report = Path(__file__).parent / "examples/empty/report.json"
        self.report = json.loads(source_report.read_bytes())
        self.report["evidence_class"] = "prospective"
        self.receipt = {
            "checked_at": self.clock.isoformat(),
            "status": "fixture_custody",
        }
        self.export = self.outside / "export"

    def test_read_and_publish_require_owner_only_physical_roots(self):
        self.base.symlink_to(self.outside, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "physical"):
            evidence(self.source, self.clock)
        with self.assertRaisesRegex(ValueError, "physical"):
            save(self.report, self.receipt, self.export, True)
        self.assertEqual(list(self.outside.iterdir()), [])
        self.base.unlink()
        self.base.mkdir(mode=0o755)
        self.base.chmod(0o755)
        with self.assertRaisesRegex(ValueError, "owner-only"):
            save(self.report, self.receipt, self.base / "details", False)
        self.base.chmod(0o700)
        with patch.object(os, "getuid", return_value=self.base.stat().st_uid + 1):
            with self.assertRaisesRegex(ValueError, "owner-only"):
                list(health_history(self.source, None, prospective=True))
        with self.assertRaisesRegex(ValueError, "physical"):
            save(self.report, self.receipt, self.export, False)
        dest = self.base / "detail-redirect"
        dest.symlink_to(self.outside, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "owner-only"):
            save(self.report, self.receipt, dest, False)
        self.assertFalse((self.outside / "report.json").exists())

    def test_portable_aggregate_and_private_archive_are_separate(self):
        save(self.report, self.receipt, self.export, True)
        self.assertEqual(
            sorted(p.name for p in self.export.iterdir()),
            ["summary.json", "summary.md"],
        )
        archive = self.base / "health-receipts"
        witness = archive / (receipt_digest(self.receipt) + ".json")
        for p in (self.base, archive, witness):
            st = p.lstat()
            self.assertEqual(st.st_uid, os.getuid())
            self.assertEqual(st.st_mode & 0o077, 0)
        self.assertEqual(
            list(health_history(self.source, None, prospective=True)), [self.receipt]
        )
        witness.chmod(0o644)
        with self.assertRaisesRegex(ValueError, "owner-only"):
            list(health_history(self.source, None, prospective=True))
        with self.assertRaisesRegex(ValueError, "owner-only"):
            save(self.report, self.receipt, self.export, True)
        witness.chmod(0o600)
        archive.chmod(0o755)
        with self.assertRaisesRegex(ValueError, "owner-only"):
            list(health_history(self.source, None, prospective=True))

    def test_report_and_receipt_links_are_refused_even_for_matching_bytes(self):
        save(self.report, self.receipt, self.export, True)
        target = self.export / "summary.json"
        original = self.outside / "original"
        target.rename(original)
        target.symlink_to(original)
        with self.assertRaisesRegex(ValueError, "nonsymlink"):
            save(self.report, self.receipt, self.export, True)
        self.assertTrue(target.is_symlink())
        target.unlink()
        original.rename(target)
        archive = self.base / "health-receipts"
        receipt = next(archive.glob("*.json"))
        supplement = self.base / "saved.json"
        supplement.symlink_to(receipt)
        with self.assertRaisesRegex(ValueError, "nonsymlink"):
            list(health_history(self.source, supplement, prospective=True))
        backup = self.outside / "receipt-copy"
        receipt.rename(backup)
        receipt.symlink_to(backup)
        with self.assertRaisesRegex(ValueError, "nonsymlink"):
            list(health_history(self.source, None, prospective=True))
        with self.assertRaisesRegex(ValueError, "nonsymlink"):
            save(self.report, self.receipt, self.export, True)
        receipt.unlink()
        receipt.symlink_to(self.outside / "missing-target")
        with self.assertRaisesRegex(ValueError, "nonsymlink"):
            save(self.report, self.receipt, self.export, True)
        self.assertFalse((self.outside / "missing-target").exists())
