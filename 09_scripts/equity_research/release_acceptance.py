#!/usr/bin/env python3
"""Qualify exact revisions and explicitly select the revision scheduled jobs may use."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import stat
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

GIT = "/usr/bin/git"
REPO = "stevenchenjy/equity"
REMOTE = f"https://github.com/{REPO}.git"
WORKFLOW = ".github/workflows/release.yml"
SCRIPTS = "09_scripts/equity_research"
CONFIG = "00_project_control/active_production_config.json"
REGISTRY = "01_policies/production_strategies.json"
ADAPTERS = {"core_tranche", "reviewed_company", "reviewed_tactical", "maintained_exit"}
JOBS = {"Portable suite", "Native macOS"}
SCHEMA = "equity_release_acceptance_v1"


class ReleaseError(ValueError):
    pass


def require(condition, reason):
    if not condition:
        raise ReleaseError(reason)


def revision_id(revision):
    require(isinstance(revision, str) and re.fullmatch("[0-9a-f]{40}", revision), "invalid_release_revision")
    return revision


def digest(data):
    return hashlib.sha256(data).hexdigest()


def git(root, *args):
    environment = {k: os.environ[k] for k in ("PATH", "HOME", "TMPDIR", "LANG") if k in os.environ}
    environment["GIT_TERMINAL_PROMPT"] = "0"
    result = subprocess.run([GIT, *args], cwd=root, env=environment, capture_output=True, timeout=120, check=False)
    require(result.returncode == 0, "release_git_command_failed")
    return result.stdout


def installed_paths():
    library = Path.home() / "Library"
    scheduler = "07_automation/scheduler/"
    launcher = "dailyrefresh_launcher.py"
    files = {scheduler + launcher + ".template": library / "Application Support/EquityResearch/bin" / launcher}
    for job in ("dailyrefresh", "dailydecision"):
        plist = f"com.steven.equity_research.{job}.plist"
        files[scheduler + plist + ".template"] = library / "LaunchAgents" / plist
    return files


def source_bindings(root, revision):
    revision_id(revision)
    return {path: digest(git(root, "show", f"{revision}:{path}"))
            for path in (CONFIG, REGISTRY, WORKFLOW, *installed_paths())}


def verify_installed(bindings):
    for template, path in installed_paths().items():
        metadata = path.lstat()
        required_mode = 0o700 if path.suffix == ".py" else 0o600
        require(path.resolve() == path.absolute() and stat.S_ISREG(metadata.st_mode)
                and metadata.st_uid == os.getuid() and metadata.st_nlink == 1
                and stat.S_IMODE(metadata.st_mode) == required_mode
                and digest(path.read_bytes()) == bindings[template], "release_installed_control_mismatch")


def store_for(root):
    return root.resolve().parent / ".equity-release-acceptance"


def check_store(store, *, create=False):
    if create:
        store.mkdir(mode=0o700, exist_ok=True)
    info = store.lstat()
    require(store.resolve() == store.absolute() and stat.S_ISDIR(info.st_mode)
            and stat.S_IMODE(info.st_mode) == 0o700 and info.st_uid == os.getuid(),
            "unsafe_release_store")


def read_owned(path):
    info = path.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_uid == os.getuid()
            and stat.S_IMODE(info.st_mode) == 0o600, "unsafe_release_record")
    return path.read_bytes()


def write_owned(path, data, *, immutable=False):
    check_store(path.parent)
    if immutable and path.exists():
        require(read_owned(path) == data, "release_record_already_exists")
        return
    fd, name = tempfile.mkstemp(prefix=".pending-", dir=path.parent)
    temp = Path(name)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        # Immutable destinations embed the content digest. Concurrent producers
        # of the same name can only install the same complete bytes.
        os.replace(temp, path)
        fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    finally:
        temp.unlink(missing_ok=True)


def encoded(value):
    return (json.dumps(value, indent=2, sort_keys=True) + "\n").encode()


def validate_manifest(manifest, revision):
    require(manifest["schema"] == SCHEMA and manifest["revision"] == revision and
            manifest["remote"] == REMOTE, "release_identity_mismatch")
    ci = manifest["ci"]
    require(ci["revision"] == revision and ci["workflow"] == WORKFLOW and
            set(ci["jobs"]) == JOBS and all(j["conclusion"] == "success" for j in ci["jobs"].values())
            and ci["run_id"] > 0, "release_ci_unverified")
    require(manifest["platform"] == "Darwin", "release_native_platform_required")
    native = manifest["native_checks"]
    require(set(native) == {"suite", "install_refresh", "install_decision", "publication", "admission"}
            and all(row["exit_code"] == 0 and re.fullmatch("[0-9a-f]{64}", row["sha256"]) for row in native.values())
            and all(native[name]["tests"] > 0 for name in ("suite", "install_refresh", "install_decision")),
            "release_checks_incomplete")
    adapters = manifest["admission"]["adapters"]
    require(manifest["admission"]["ready"] is True and set(adapters) == ADAPTERS
            and all(row["strategy_id"] and row["version"] and row["errors"] == [] for row in adapters.values()),
            "release_admission_incomplete")
    publication = manifest["publication"]
    require(set(publication) == {"generation", "decision", "text", "html"} and all(
        isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value) for value in publication.values()),
        "release_publication_incomplete")


def read_manifest(root, store, revision, identity, *, check_source=True):
    require(re.fullmatch("[0-9a-f]{64}", identity), "invalid_release_receipt_identity")
    data = read_owned(store / f"{revision_id(revision)}-{identity}.json")
    require(digest(data) == identity, "release_receipt_digest_mismatch")
    manifest = json.loads(data)
    validate_manifest(manifest, revision)
    if check_source:
        for name, evidence in manifest["native_checks"].items():
            checksum = evidence["sha256"]
            log = read_owned(store / f"{checksum}.log")
            require(digest(log) == checksum, f"release_check_evidence_changed:{name}")
            if name in ("publication", "admission"):
                require(json.loads(log) == manifest[name], f"release_check_result_changed:{name}")
        require(manifest["bindings"] == source_bindings(root, revision), "release_source_binding_mismatch")
    verify_installed(manifest["bindings"])
    return manifest


def selected(root):
    """This record is written only by the operator, outside every Git checkout."""
    store = store_for(root)
    check_store(store)
    selection = json.loads(read_owned(store / "selected.json"))
    revision_id(selection["from"])
    require(selection["mode"] in ("rollback", "promote"), "invalid_release_selection")
    # Git commit identity binds the tree; the explicit operator selection already
    # compared every registered blob. Recheck the external installation on each wake.
    read_manifest(root, store, selection["revision"], selection["receipt"], check_source=False)
    return selection


def github_success(revision):
    """Fetch evidence from the workflow service, never from candidate-provided JSON."""
    def api(path):
        result = subprocess.run(["gh", "api", f"repos/{REPO}/{path}"],
                                capture_output=True, check=False, timeout=90)
        require(result.returncode == 0, "release_ci_service_unavailable")
        return json.loads(result.stdout)

    response = api(f"actions/runs?head_sha={revision}&event=push&per_page=100")
    runs = [r for r in response["workflow_runs"] if r["head_sha"] == revision
            and r["head_repository"]["full_name"] == REPO and r["event"] == "push"
            and r["path"] == WORKFLOW and (r["head_branch"] == "main" or
            r["head_branch"].startswith("release-candidate/"))]
    require(runs, "release_ci_run_missing")
    run = max(runs, key=lambda row: row["id"])
    require(run["status"] == "completed" and run["conclusion"] == "success", "release_ci_run_not_passing")
    jobs = api(f"actions/runs/{run['id']}/attempts/{run['run_attempt']}/jobs?per_page=100")["jobs"]
    records = {j["name"]: {"id": j["id"], "conclusion": j["conclusion"]} for j in jobs
               if j["status"] == "completed" and j["head_sha"] == revision}
    require(set(records) == JOBS and all(j["conclusion"] == "success" for j in records.values()),
            "release_ci_jobs_incomplete")
    return {"run_id": run["id"], "attempt": run["run_attempt"], "revision": revision,
            "url": run["html_url"], "workflow": WORKFLOW, "jobs": records}


def run_native(root, store):
    tests = f"{SCRIPTS}/tests"
    commands = {
        "suite": ["-m", "unittest", "discover", "-s", tests],
        "install_refresh": ["-m", "unittest", "discover", "-s", tests, "-p", "test_dailyrefresh_scheduler_install.py"],
        "install_decision": ["-m", "unittest", "discover", "-s", tests, "-p", "test_dailydecision_scheduler_install.py"],
        "publication": [f"{tests}/release_publication_probe.py"],
        "admission": [f"{SCRIPTS}/production_strategies.py", "--root", str(root), "--json"],
    }
    receipts, payloads = {}, {}
    for name, args in commands.items():
        command = [sys.executable, *args]
        environment = {k: os.environ[k] for k in ("PATH", "HOME", "TMPDIR", "LANG") if k in os.environ}
        result = subprocess.run(command, cwd=root, env=environment, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, check=False, timeout=3600)
        checksum = digest(result.stdout)
        write_owned(store / f"{checksum}.log", result.stdout, immutable=True)
        require(result.returncode == 0, f"release_check_failed:{name}:{checksum}")
        receipts[name] = {"argv": command, "sha256": checksum, "exit_code": result.returncode}
        if name in ("suite", "install_refresh", "install_decision"):
            match = re.search(rb"^Ran (\d+) tests? in [^\n]+", result.stdout, re.M)
            require(match and int(match[1]) > 0 and not re.search(rb"^FAILED\b", result.stdout, re.M),
                    f"release_empty_test_run:{name}")
            if name.startswith("install"):
                require(b"skipped=" not in result.stdout, "release_native_tests_skipped")
            receipts[name]["tests"] = int(match[1])
        else:
            payloads[name] = json.loads(result.stdout)
    return receipts, payloads


def qualify(source, runtime, revision):
    """Require a clean, reviewed clean-room checkout and independent CI for the same SHA."""
    revision_id(revision)
    require(platform.system() == "Darwin", "release_native_platform_required")
    require(source.resolve() != runtime.resolve(), "release_qualification_needs_isolated_checkout")
    require(git(source, "remote", "get-url", "origin").decode().strip() == REMOTE, "release_wrong_origin")
    def check_source():
        require(git(source, "rev-parse", "HEAD").decode().strip() == revision and
                not git(source, "status", "--porcelain", "--untracked-files=all"),
                "release_qualification_tree_changed")
    check_source()
    ci = github_success(revision)
    store = store_for(runtime)
    check_store(store, create=True)
    bindings = source_bindings(source, revision)
    verify_installed(bindings)
    checks, payloads = run_native(source, store)
    check_source()
    manifest = {"schema": SCHEMA, "revision": revision, "remote": REMOTE,
                "qualified_at": datetime.now(timezone.utc).isoformat(), "platform": platform.system(),
                "python": sys.version, "bindings": bindings, "ci": ci, "native_checks": checks, **payloads}
    validate_manifest(manifest, revision)
    data = encoded(manifest)
    identity = digest(data)
    write_owned(store / f"{revision}-{identity}.json", data, immutable=True)
    return {"revision": revision, "receipt": identity, "selected": False}


def require_legacy_jobs_unloaded():
    # A pre-gate wrapper can be waiting for the same flock with the old Python
    # implementation already loaded. It must never wake up against a new main.
    for job in ("dailyrefresh", "dailydecision"):
        service = f"gui/{os.getuid()}/com.steven.equity_research.{job}"
        status = subprocess.run(["/bin/launchctl", "print", service], capture_output=True, timeout=10)
        require(status.returncode == 113, f"release_bootstrap_legacy_job_still_loaded:{job}")


def select_release(runtime, *, revision, receipt, expected_head, rollback=False, bootstrap=False):
    import run_runtime_scheduler as scheduler
    from daily_common import ExclusiveFileLock
    require(not (rollback and bootstrap), "invalid_release_activation_mode")
    revision_id(expected_head)
    store = store_for(runtime)
    check_store(store)
    with ExclusiveFileLock(scheduler.RUNTIME_LOCK_PATH, wait_timeout_seconds=60):
        state = scheduler.inspect_runtime_repository(runtime)
        require(state.head == expected_head and not state.runtime_evidence_changes, "release_checkout_changed")
        path = store / "selected.json"
        previous_bytes = None
        previous = None
        if path.exists():
            require(not bootstrap, "release_already_bootstrapped")
            previous_bytes = read_owned(path)
            previous = json.loads(previous_bytes)
            require(previous["revision"] == state.head, "release_selection_out_of_sync")
        else:
            require(bootstrap, "initial_release_requires_bootstrap")
            require_legacy_jobs_unloaded()
        if rollback:
            require(previous and previous.get("previous") and previous["previous"] == {
                "revision": revision, "receipt": receipt}, "release_rollback_requires_previous_acceptance")
        # The publisher may have advanced main since the last scheduled fetch.
        # Verify the target object from the configured upstream before reading
        # its source bindings. Replacing the selected pin never imports code.
        scheduler._git(runtime, ["fetch", "--no-tags", "origin",
                                "+refs/heads/main:refs/remotes/origin/main"],
                       error_code="git_fetch_failed", timeout=scheduler.FETCH_TIMEOUT_SECONDS)
        manifest = read_manifest(runtime, store, revision, receipt)
        ci = manifest["ci"] if rollback else github_success(revision)
        require(revision != state.head or bootstrap, "release_already_selected")
        selection = {"revision": revision, "receipt": receipt, "from": state.head,
                     "mode": "rollback" if rollback else "promote", "selection_ci": ci,
                     "previous": {key: previous[key] for key in ("revision", "receipt")} if previous else None}
        write_owned(path, encoded(selection))
        try:
            result = scheduler.sync_runtime_for_job(runtime, job="dailyrefresh", sync_only=True)
            require(result.commit == revision, "release_selected_head_mismatch")
        except BaseException:
            # If Git did advance, keep its verified selection. On a pre-check
            # failure restore the old pin, so the previous release can still run.
            if git(runtime, "rev-parse", "HEAD").decode().strip() == expected_head:
                if previous_bytes is None:
                    path.unlink()
                else:
                    write_owned(path, previous_bytes)
            raise
        return {"revision": result.commit, "receipt": receipt, "previous": selection["previous"],
                "sync_action": result.action, "production_refresh": "pending"}


def main():
    import run_runtime_scheduler as scheduler
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    validation = commands.add_parser("qualify")
    validation.add_argument("--source", type=Path, required=True)
    validation.add_argument("--revision", required=True)
    activation = commands.add_parser("select")
    activation.add_argument("--revision", required=True)
    activation.add_argument("--receipt", required=True)
    activation.add_argument("--expected-head", required=True)
    modes = activation.add_mutually_exclusive_group()
    modes.add_argument("--bootstrap", action="store_true")
    modes.add_argument("--rollback", action="store_true")
    commands.add_parser("status")
    args = parser.parse_args()
    runtime = scheduler.PRODUCTION_RUNTIME_ROOT
    try:
        if args.action == "qualify":
            source = args.source.resolve()
            require(git(source, "remote", "get-url", "origin").decode().strip() == REMOTE,
                    "release_wrong_origin")
            revision_id(args.revision)
            with tempfile.TemporaryDirectory(prefix="equity-release-validation-") as tmp:
                clean = Path(tmp) / "candidate"
                git(source, "-c", "core.hooksPath=/dev/null", "clone", "--no-checkout", "--", str(source), str(clean))
                git(clean, "-c", "core.hooksPath=/dev/null", "checkout", "--detach", args.revision)
                git(clean, "remote", "set-url", "origin", REMOTE)
                result = qualify(clean, runtime, args.revision)
        elif args.action == "select":
            result = select_release(runtime, revision=args.revision, receipt=args.receipt,
                                    expected_head=args.expected_head, rollback=args.rollback, bootstrap=args.bootstrap)
        else:
            result = selected(runtime)
        print(json.dumps(result, indent=2, sort_keys=True))
        return 0
    except (ValueError, OSError, KeyError, TypeError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f"release_blocked={exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
