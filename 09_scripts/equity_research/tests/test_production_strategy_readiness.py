import shutil
import tempfile
import unittest
from pathlib import Path

from _support import PROJECT_ROOT
import production_strategies as strategies


class ProductionReadinessTests(unittest.TestCase):
    def test_every_production_route_admits_and_an_independent_drift_is_visible(self):
        report = strategies.readiness(PROJECT_ROOT)
        self.assertEqual(set(report['adapters']), {'core_tranche', 'maintained_exit', 'reviewed_company', 'reviewed_tactical'})
        self.assertTrue(report['ready'], report)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            registered = strategies.registry(PROJECT_ROOT)
            files = {strategies.REGISTRY}
            for row in registered['strategies']:
                files.update(row['policy_bindings'])
            for rel in files:
                (root / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(PROJECT_ROOT / rel, root / rel)
            changed = root / '09_scripts/equity_research/market_backup.py'
            with changed.open('a') as f:
                f.write('\n# source drift\n')
            drift = strategies.readiness(root)
            self.assertFalse(drift['ready'])
            for row in drift['adapters'].values():
                self.assertEqual(row['changed_policy_paths'], [str(changed.relative_to(root))])
            for adapter in drift['adapters'].values():
                self.assertIn('production_strategy_policy_changed_review_required', adapter['errors'])

    def test_absent_registry_reports_every_required_route(self):
        with tempfile.TemporaryDirectory() as directory:
            report = strategies.readiness(Path(directory))
        self.assertFalse(report['ready'])
        self.assertTrue(all(item['errors'] for item in report['adapters'].values()))
