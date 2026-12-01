"""Integration tests of the release pin against real, isolated Git repositories."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from _support import SCRIPT_DIR  # noqa: F401
from test_runtime_git_sync import LocalRepositoryFixture, _git
import run_runtime_scheduler as scheduler


class ReleaseAcceptanceTests(unittest.TestCase):
    def test_candidate_without_acceptance_cannot_replace_checkout(self):
        with tempfile.TemporaryDirectory() as directory:
            fixture = LocalRepositoryFixture(Path(directory))
            before = fixture.initial_head
            candidate = fixture.push_author_change("release candidate\n")
            self.assertNotEqual(before, candidate)
            with self.assertRaisesRegex(scheduler.RuntimeSyncError, "release_acceptance"):
                scheduler.sync_runtime_repository(fixture.runtime, expected_remote_url=str(fixture.remote))
            self.assertEqual(_git(fixture.runtime, "rev-parse", "HEAD"), before)

    def test_selected_revision_survives_unaccepted_upstream_then_promotes_and_rolls_back(self):
        from contextlib import ExitStack
        from functools import partial
        from unittest.mock import patch
        import json
        import release_acceptance as releases

        with tempfile.TemporaryDirectory() as directory, ExitStack() as patches:
            base = Path(directory).resolve()
            fixture = LocalRepositoryFixture(base)
            library = base / "installed"
            library.mkdir()
            files = {name: library / path.name for name, path in releases.installed_paths().items()}
            patches.enter_context(patch.object(releases, "installed_paths", return_value=files))
            for relative in [releases.CONFIG, releases.REGISTRY, releases.WORKFLOW, *files]:
                path = fixture.author / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(relative + "\n")
                if relative in files:
                    installed = files[relative]
                    installed.write_bytes(path.read_bytes())
                    installed.chmod(0o700 if installed.suffix == ".py" else 0o600)
            ignored = str(scheduler.VERIFIED_DEPLOYMENT_RELATIVE_PATH)
            with (fixture.author / ".gitignore").open("a") as stream:
                stream.write(ignored + "\n")
            _git(fixture.author, "add", ".")
            _git(fixture.author, "commit", "-m", "seed reviewed release assets")
            _git(fixture.author, "push", "origin", "main")
            _git(fixture.runtime, "pull", "--ff-only")
            first = fixture.initial_head
            store = releases.store_for(fixture.runtime)
            releases.check_store(store, create=True)

            def record(revision):
                manifest = {"schema": releases.SCHEMA, "remote": releases.REMOTE, "revision": revision,
                            "platform": "Darwin", "bindings": releases.source_bindings(fixture.author, revision),
                            "ci": {"revision": revision, "workflow": releases.WORKFLOW, "run_id": 1,
                                   "jobs": {job: {"conclusion": "success"} for job in releases.JOBS}},
                            "native_checks": {name: {"exit_code": 0, "sha256": "e"*64, "tests": 2} for name in
                                              ("suite", "install_refresh", "install_decision", "admission", "publication")},
                            "admission": {"ready": True, "adapters": {
                                name: {"errors": [], "strategy_id": name, "version": 1} for name in releases.ADAPTERS}},
                            "publication": dict.fromkeys(("generation", "decision", "text", "html"), "a"*64)}
                for name, evidence in manifest["native_checks"].items():
                    data = (releases.encoded(manifest[name]) if name in ("publication", "admission") else
                            b"Ran 2 tests in 0.002s\n\nOK\n")
                    evidence["sha256"] = releases.digest(data)
                    releases.write_owned(store / f"{evidence['sha256']}.log", data, immutable=True)
                data = releases.encoded(manifest)
                checksum = releases.digest(data)
                path = store / f"{revision}-{checksum}.json"
                releases.write_owned(path, data, immutable=True)
                return checksum, path

            patches.enter_context(patch.object(scheduler, "RUNTIME_LOCK_PATH", base / "shared.lock"))
            for func in ("inspect_runtime_repository", "sync_runtime_for_job"):
                patches.enter_context(patch.object(scheduler, func, partial(getattr(scheduler, func),
                                                                           expected_remote_url=str(fixture.remote))))
            # Exercise the real store, switch, runtime preflight, Git operations,
            # rollback, offline bytes and rejection of a tampered receipt.
            first_receipt, first_path = record(first)
            patches.enter_context(patch.object(releases, "require_legacy_jobs_unloaded"))
            ci = patches.enter_context(patch.object(releases, "github_success",
                side_effect=lambda revision: {"revision": revision, "run_id": 1}))
            releases.select_release(fixture.runtime, revision=first, receipt=first_receipt,
                                    expected_head=first, bootstrap=True)
            private = fixture.runtime / "runtime-state" / "protected"
            private.parent.mkdir()
            private.write_bytes(b"protected private evidence")
            second = fixture.push_author_change("second\n")
            retained = scheduler.sync_runtime_for_job(fixture.runtime, job="dailyrefresh")
            self.assertEqual((retained.action, retained.commit), ("retained_accepted_release", first))
            second_receipt, _ = record(second)
            with self.assertRaisesRegex(releases.ReleaseError, "rollback_requires_previous"):
                releases.select_release(fixture.runtime, revision=second, receipt=second_receipt,
                                        expected_head=first, rollback=True)
            ci.side_effect = releases.ReleaseError("latest CI failed")
            with self.assertRaisesRegex(releases.ReleaseError, "latest CI failed"):
                releases.select_release(fixture.runtime, revision=second, receipt=second_receipt,
                                        expected_head=first)
            self.assertEqual(_git(fixture.runtime, "rev-parse", "HEAD"), first)
            self.assertEqual(releases.selected(fixture.runtime)["revision"], first)
            ci.side_effect = lambda revision: {"revision": revision, "run_id": 1}
            promoted = releases.select_release(fixture.runtime, revision=second, receipt=second_receipt,
                                               expected_head=first)
            self.assertEqual(promoted["sync_action"], "fast_forward")
            self.assertEqual(releases.selected(fixture.runtime)["revision"], second)
            rolled = releases.select_release(fixture.runtime, revision=first, receipt=first_receipt,
                                             expected_head=second, rollback=True)
            self.assertEqual((rolled["revision"], rolled["sync_action"]), (first, "rollback_to_accepted_release"))
            self.assertEqual(scheduler.sync_runtime_for_job(fixture.runtime, job="dailyrefresh").commit, first)
            self.assertEqual(private.read_bytes(), b"protected private evidence")
            launcher = next(iter(files.values()))
            original_launcher = launcher.read_bytes()
            launcher.write_bytes(b"unreviewed bytes")
            with self.assertRaisesRegex(scheduler.RuntimeSyncError, "release_acceptance"):
                scheduler.sync_runtime_for_job(fixture.runtime, job="dailyrefresh")
            launcher.write_bytes(original_launcher)
            record_data = json.loads(first_path.read_bytes())
            record_data["ci"]["jobs"]["Portable suite"]["conclusion"] = "failure"
            first_path.write_bytes(releases.encoded(record_data))
            with self.assertRaisesRegex(scheduler.RuntimeSyncError, "release_acceptance"):
                scheduler.sync_runtime_for_job(fixture.runtime, job="dailyrefresh")
            self.assertEqual(_git(fixture.runtime, "rev-parse", "HEAD"), first)

    def test_failed_latest_ci_job_or_wrong_sha_cannot_qualify(self):
        import json
        from subprocess import CompletedProcess
        from unittest.mock import patch
        import release_acceptance as releases

        revision = "f"*40
        run = {"id": 123, "head_sha": revision, "path": releases.WORKFLOW, "head_branch": "release-candidate/test",
               "head_repository": {"full_name": releases.REPO}, "event": "push", "status": "completed",
               "conclusion": "success", "run_attempt": 3, "html_url": "https://example.invalid"}
        def response(value):
            return CompletedProcess([], 0, stdout=json.dumps(value).encode())
        for changed in ({"conclusion": "failure"}, {"head_sha": "b"*40}, {"status": "in_progress"}):
            with self.subTest(changed=changed), patch.object(releases.subprocess, "run",
                    return_value=response({"workflow_runs": [{**run, **changed}]})), self.assertRaises(releases.ReleaseError):
                releases.github_success(revision)
        jobs = [{"name": job, "head_sha": revision, "id": idx, "status": "completed", "conclusion": "success"}
                for idx, job in enumerate(sorted(releases.JOBS), 1)]
        jobs[0]["conclusion"] = "skipped"
        with patch.object(releases.subprocess, "run", side_effect=[
                response({"workflow_runs": [run]}), response({"jobs": jobs})]), self.assertRaises(releases.ReleaseError):
            releases.github_success(revision)

if __name__ == "__main__":
    unittest.main()
