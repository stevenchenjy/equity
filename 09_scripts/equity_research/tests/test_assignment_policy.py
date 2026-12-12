"""Exercise the CLI with isolated policy files and a simulated release selection."""
from contextlib import ExitStack, redirect_stderr, redirect_stdout
from datetime import datetime
from io import StringIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from _support import prior_allocation_config
import assignment_policy as policy
from effective_policy import propose
from production_strategies import ADAPTERS
from test_allocation_policy_migration import recorded_account


class AssignmentPolicyTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        self.logs = self.root / policy.RECEIPTS
        self.config = propose(prior_allocation_config())
        self.config["notifications"].pop("regular_synthesis_window", None)
        self.config["notifications"].pop("regular_synthesis_from", None)
        self.account = dict(recorded_account(), core_minimum_pct=15, core_allocation_target_pct=15,
                            active_stock_target_pct=85, cash_target_pct=0,
                            **self.config["account"]["research_risk_limits"])
        self.write(policy.ACCOUNT, self.account)
        config_digest = self.write(policy.CONFIG, self.config)
        strategies = [dict(strategy_id=name, adapter=name, state="VERSIONED_PRODUCTION_STRATEGY",
                           version=1, authority="fixture", origin="existing_approved_policy",
                           policy_bindings={policy.CONFIG: config_digest}) for name in sorted(ADAPTERS)]
        registry_digest = self.write(policy.REGISTRY, dict(schema_version="equity_production_strategies_v1",
                                                           strategies=strategies))
        self.bindings = {policy.CONFIG: config_digest, policy.REGISTRY: registry_digest}
        self.manifest = dict(bindings=self.bindings, admission=policy.readiness(self.root))
        self.selection = dict(revision="a"*40, receipt="b"*64)
        for key in ("PRODUCTION_RUNTIME_ROOT", "ROOT"):
            stack.enter_context(patch.object(policy, key, self.root))
        self.selected = stack.enter_context(patch.object(policy.release, "selected", return_value=self.selection))
        self.receipt = stack.enter_context(patch.object(policy.release, "read_manifest", return_value=self.manifest))
        self.git = stack.enter_context(patch.object(policy.release, "git",
            side_effect=lambda root, *args: b"a"*40 if args[0] == "rev-parse" else b""))

    def write(self, rel, data):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data))
        return policy.sha256_file(path)

    def blocked(self, reason):
        with self.assertRaisesRegex(ValueError, reason):
            policy.record(self.root, "automation")
        self.assertFalse(self.logs.exists())

    def test_all_assignments_and_separate_rollout_checks_have_unique_private_receipts(self):
        paths = set()
        for name in policy.ASSIGNMENTS:
            for check in (True, False, False):
                out = StringIO()
                with redirect_stdout(out):
                    self.assertEqual(policy.main(["--assignment", name] + (["--rollout-check"] if check else [])), 0)
                row = json.loads(out.getvalue())
                path = Path(row["receipt_path"])
                self.assertEqual(path.parent, self.logs)
                self.assertNotIn(path, paths)
                paths.add(path)
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)
                self.assertEqual(policy.read_json(path), row)
                self.assertEqual(row["assignment"], name)
                self.assertEqual(row["revision"], self.selection["revision"])
                self.assertEqual(row["qualification_sha256"], self.selection["receipt"])
                self.assertEqual(row["config_sha256"], self.bindings[policy.CONFIG])
                self.assertEqual(row["registry_sha256"], self.bindings[policy.REGISTRY])
                self.assertEqual(row["kind"], "rollout_check" if check else "assignment_start")
                self.assertIs(row["rollout_check"], check)
                self.assertIsNotNone(datetime.fromisoformat(row["observed_at"]).tzinfo)
                self.assertEqual(row["policy"], policy.allocation(self.config))
                self.assertEqual(row["policy"]["core_minimum_pct"], 15)
                self.assertEqual(row["policy"]["stock_maximum_pct"], 85)
                self.assertEqual(row["cadence"]["synthesis_windows_et"],
                                 self.config["notifications"]["delivery_windows_et"])
                self.assertNotIn("cash_available", out.getvalue())
        self.assertEqual(len(paths), 12)
        self.receipt.assert_called_with(self.root, policy.release.store_for(self.root), "a"*40, "b"*64)

    def test_no_assignment_or_runtime_override(self):
        for args in ([], ["--assignment", "other"], ["--assignment", "automation", "--root", "."]):
            with redirect_stderr(StringIO()), self.assertRaises(SystemExit) as raised:
                policy.main(args)
            self.assertNotEqual(raised.exception.code, 0)
        with patch.object(policy, "PRODUCTION_RUNTIME_ROOT", self.root.parent):
            self.blocked("requires_installed_runtime")
        self.selected.assert_not_called()

    def test_release_selection_required_even_for_rollout_check(self):
        self.selected.side_effect = policy.release.ReleaseError("release_receipt_digest_mismatch")
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            self.assertEqual(policy.main(["--assignment", "automation", "--rollout-check"]), 1)
        self.assertEqual(out.getvalue(), "")
        self.assertIn("release_receipt_digest_mismatch", err.getvalue())
        self.assertFalse(self.logs.exists())

    def test_wrong_revision_dirty_source_and_selection_change_block(self):
        self.git.side_effect = [b"x"*40, b"a"*40, b"modified", b"a"*40, b"", b"a"*40, b""]
        self.blocked("revision_not_installed")
        self.blocked("installed_sources_changed")
        self.selected.side_effect = [self.selection, dict(self.selection, receipt="c"*64)]
        self.blocked("inputs_changed")

    def test_both_bindings_and_live_strategy_admission_are_required(self):
        for path in self.bindings:
            with patch.dict(self.bindings, {path: "c"*64}):
                self.blocked("release_binding_mismatch")
        self.manifest["admission"]["adapters"]["core_tranche"]["version"] += 1
        self.blocked("strategy_admission_mismatch")
        self.manifest["admission"] = policy.readiness(self.root)
        path = self.root / policy.CONFIG
        path.write_text(json.dumps(self.config, indent=2))
        self.bindings[policy.CONFIG] = policy.sha256_file(path)
        self.assertFalse(policy.readiness(self.root)["ready"])
        self.blocked("strategy_admission_mismatch")

    def test_private_policy_must_match_without_any_overlay(self):
        for updates in ({"core_minimum_pct": 10}, {"active_stock_hard_cap_pct": 80,
                         "active_stock_target_pct": 80, "core_allocation_target_pct": 20},
                        {"single_stock_default_cap_pct": 5, "single_stock_hard_cap_pct": 10}):
            with self.subTest(updates=updates):
                self.write(policy.ACCOUNT, self.account | updates)
                self.blocked("private_policy_mismatch")
        self.write(policy.ACCOUNT, {k: v for k, v in self.account.items() if k != "core_minimum_pct"})
        self.blocked("private_policy_mismatch:core_minimum_pct")

    def test_mid_check_private_state_change_invalidates_the_record(self):
        def changed(root):
            self.write(policy.ACCOUNT, self.account | {"cash_available": 2000})
            return self.manifest["admission"]

        with patch.object(policy, "readiness", side_effect=changed):
            self.blocked("inputs_changed")

    def test_no_receipt_written_through_a_symlink(self):
        target = self.root / "external"
        target.mkdir()
        self.logs.parent.mkdir(parents=True, exist_ok=True)
        self.logs.symlink_to(target)
        with self.assertRaisesRegex(ValueError, "receipt_directory_invalid"):
            policy.record(self.root, "automation")
        self.assertEqual(list(target.iterdir()), [])

    def test_invalid_configuration_cannot_be_approved_by_digest(self):
        self.config["account"]["research_risk_limits"]["active_stock_hard_cap_pct"] = 70
        self.bindings[policy.CONFIG] = self.write(policy.CONFIG, self.config)
        self.blocked("active_stock_hard_cap_pct")
