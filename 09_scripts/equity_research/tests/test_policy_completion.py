"""Synthetic release and publication shell, real heartbeat and account checks."""
import json
from datetime import datetime
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from _support import prior_allocation_config
import account_access as accounts
import decision_publication as publication
import effective_policy as policy
import runtime_heartbeat as pulse
from daily_common import sha256_file


class CompletionTests(unittest.TestCase):
    def write(self, rel, data):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data))

    def stub(self, name, value):
        mock = patch(name, return_value=value)
        self.addCleanup(mock.stop)
        return mock.start()

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.rev, receipt, self.gen = "a"*40, "b"*64, "c"*64
        config = policy.propose(prior_allocation_config())
        self.write(policy.CONFIG, config)
        self.write(policy.REGISTRY, {})
        bindings = {p: sha256_file(self.root / p) for p in (policy.CONFIG, policy.REGISTRY)}
        self.stub("release_acceptance.selected", dict(revision=self.rev, receipt=receipt))
        self.stub("release_acceptance.read_manifest", dict(bindings=bindings, admission={"ready": True, "adapters": {}}))
        self.stub("release_acceptance.verify_installed", None)
        self.stub("release_acceptance.git", None).side_effect = lambda root, op, *args: (
            json.dumps(config).encode() if op == "show" else self.rev.encode())
        self.stub("effective_policy.readiness", {"ready": True, "adapters": {}})
        self.stub("daily_common.now_et", datetime.fromisoformat("2026-12-11T20:16:00-05:00"))
        self.write(policy.ACCOUNT, {v: config["account"].get(k, 85) for k, v in policy.ACCOUNT_KEYS.items()})
        version = accounts.capture_version(self.root)
        self.write(accounts.CHECKPOINT, {"account_input_version": version})
        at = "2026-12-11T20:10:00-05:00"
        self.proof = dict(kind="decision", generation=self.gen, provenance=dict(
            generated_at=at, account_input_version=version, release=dict(
                revision=self.rev, supervisor_revision=self.rev, basis="accepted_runtime",
                acceptance_receipt_sha256=receipt)))
        self.stub("decision_publication.verify", self.proof)
        self.decision = dict(generated_at=at, account_input_version=version, account_conflicts=[],
                             automatic_action_allowed=False, market_gate=dict(passed=True, expected_market_session="2026-12-11"),
                             allocation_policy=policy.allocation(config), capital_decision=dict(source_bindings=bindings))
        self.decision["effective_policy"] = policy.decision_view(self.root, self.decision)
        self.valid = self.stub("short_assessment._validated_publication", self.decision)
        times = dict(started_at="2026-12-11T20:00:00-05:00", completed_at="2026-12-11T20:12:00-05:00")
        self.write(pulse.REFRESH, dict(**times, outcome="passed", account_publication_current=True,
                   decision_created=True, hard_failures=[], soft_failures=[], email_attempted=False,
                   expected_market_session="2026-12-11"))
        self.job = dict(schema=pulse.SCHEMA, revision=self.rev, qualification=receipt,
                        observed_at="2026-12-11T20:15:00-05:00", publication_and_account_current=True,
                        worker=dict(**times, status="passed", source_session="2026-12-11", generation=self.gen,
                                    refresh_sha256=sha256_file(self.root / pulse.REFRESH)))

    def check(self, *expected):
        self.write(policy.HEARTBEAT, self.job)
        self.write(publication.STORE / "generations" / self.gen / Path(publication.DECISION).name, self.decision)
        result = policy.receipt(self.root, self.rev)
        self.assertEqual(result["complete"], not expected, result)
        for reason in expected:
            self.assertIn(reason, str(result["unfinished"]))
        if expected:
            self.assertIsNone(result["effective_floor_pct"])
        else:
            self.assertEqual(result["worker_generation"], self.gen)
            self.assertEqual(result["actual_job_revision"], self.rev)
            self.valid.assert_called_once()
        return result

    def test_review_counterexample(self):
        self.job["observed_at"] = "2026-12-01T20:15:00-05:00"
        self.job["worker"]["generation"] = "f"*64
        self.decision["account_conflicts"] = ["account_reconciliation_required"]
        self.check("heartbeat_stale_or_future", "worker_generation_mismatch", "current_account_conflict")

    def test_current(self):
        self.check()

    def test_bad_or_stale_pulse(self):
        for stamp in (None, "bad", "2026-12-11T20:15:00", "2026-12-11T20:17:00-05:00",
                      "2026-12-11T19:45:59-05:00"):
            self.job["observed_at"] = stamp
            self.check("heartbeat_")

    def test_wrong_worker(self):
        self.job["worker"]["generation"] = "d"*64
        self.assertIsNone(self.check("worker_generation_mismatch")["actual_job_revision"])
        self.job["worker"] = None
        self.check("worker_not_passed")

    def test_current_inputs_and_checkpoint(self):
        self.write(accounts.CHECKPOINT, {})
        self.check("account_checkpoint_mismatch")
        self.write(accounts.ACCOUNT_INPUTS[1], ["changed"])
        self.check("account_inputs_changed")

    def test_workflow_and_state(self):
        self.valid.side_effect = ValueError("stale_workflow_inputs")
        self.check("stale_workflow_inputs")
        self.valid.side_effect = None
        self.write(pulse.REFRESH, {})
        self.check("refresh_digest_mismatch")

    def test_current_account_conflict(self):
        self.decision["account_conflicts"] = ["account_reconciliation_required"]
        self.check("current_account_conflict")

    def test_worker_evidence_replaced_during_check(self):
        def replace(*args):
            self.write(policy.HEARTBEAT, {})
            return self.decision
        self.valid.side_effect = replace
        self.check("heartbeat_changed")

    def test_worker_and_supervisor_revisions(self):
        self.proof["provenance"]["release"]["supervisor_revision"] = "d"*40
        self.check("generation_release_mismatch")
