"""Install the isolated cash pilot, verify its exact release and run its minute callback."""

import argparse
from datetime import UTC, datetime
import fcntl
import json
import os
from pathlib import Path
import plistlib
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from experiments.operational_integration.operations import deploy
from experiments.phase_vi.shadow.common import written
from experiments.phase_vi_hardening.reporting import custody
from experiments.pilot import execution

LABEL = "org.equity.pilot.cash-monitor-v1"
ENTRY = "experiments/pilot/service.py"


def arguments(release, action):
    return [deploy.PYTHON, "-I", "-B", str(release / ENTRY), action]


def config(home, release):
    return dict(
        Label=LABEL,
        ProgramArguments=arguments(release, "callback"),
        WorkingDirectory=str(release),
        RunAtLoad=True,
        StartInterval=60,
        Umask=0o077,
        ProcessType="Background",
        StandardOutPath=str(home / "monitor.log"),
        StandardErrorPath=str(home / "monitor.err"),
    )


def receipt_path(home, release):
    return home / "tests" / (release.name + ".json")


def verify_tests(home, release):
    manifest = deploy.verify(release)
    receipt = json.loads(custody.read(receipt_path(home, release), private=True))
    return (
        receipt["source_commit"] == manifest["source_commit"]
        and receipt["release"] == release.name
        and receipt["success"] is True
        and receipt["tests"] > 0
        and set(receipt["modules"]) == set(test_modules(release))
    )


def test_modules(release):
    return [
        "experiments.pilot." + p.stem
        for p in sorted((release / "experiments/pilot").glob("test_*.py"))
    ]


def install(home=execution.HOME):
    home = execution.root_dir(home)
    files = [
        p.relative_to(ROOT).as_posix()
        for p in (ROOT / "experiments/pilot").iterdir()
        if p.suffix in (".py", ".json")
    ]
    release = deploy.stage(home, extra_files=files)
    sub = subprocess.run(
        arguments(release, "selftest"), check=True, capture_output=True, text=True
    )
    evidence = json.loads(sub.stdout)
    for name in (
        "test_execution",
        "test_readiness",
        "test_broker",
        "test_operations",
        "test_native_forward",
        "test_accelerated",
        "test_experimental_mandate",
        "test_simulation",
    ):
        if "experiments.pilot." + name not in evidence["modules"]:
            raise ValueError("missing installed regression module " + name)
    dest = receipt_path(home, release)
    custody.private_directory(home, dest.parent, create=True)
    if not custody.regular(dest, private=True, missing=True):
        custody.publish(dest, deploy.binary(evidence), private=True)
    if not verify_tests(home, release):
        raise ValueError("release tests could not be verified")
    path = deploy.AGENTS / (LABEL + ".plist")
    job = config(home, release)
    old = plistlib.loads(path.read_bytes()) if path.exists() else None
    if (
        path.is_symlink()
        or old
        and (
            old["Label"] != LABEL
            or old["ProgramArguments"][-2:]
            != [str(Path(old["WorkingDirectory"]) / ENTRY), "callback"]
            or Path(old["WorkingDirectory"]).parent != home / "releases"
        )
    ):
        raise ValueError("unexpected pilot job ownership")
    for directory in (
        deploy.AGENTS,
        Path("/Library/LaunchAgents"),
        Path("/Library/LaunchDaemons"),
    ):
        for item in directory.glob("*.plist"):
            if item != path:
                another = plistlib.loads(item.read_bytes())
                if another.get("Label") == LABEL or ENTRY in " ".join(
                    another.get("ProgramArguments") or []
                ):
                    raise ValueError("duplicate pilot job")
    cron = subprocess.run(["crontab", "-l"], capture_output=True, text=True)
    if any(
        ENTRY in line
        for line in cron.stdout.splitlines()
        if not line.lstrip().startswith("#")
    ):
        raise ValueError("duplicate pilot cron job")
    target = deploy.DOMAIN + "/" + LABEL
    loaded = deploy.ctl("print", target)
    if old != job:
        if not loaded.returncode:
            deploy.check_ctl("bootout", target)
        written(path, plistlib.dumps(job))
    if deploy.ctl("print", target).returncode:
        deploy.check_ctl("bootstrap", deploy.DOMAIN, str(path))
    verify = deploy.ctl("print", target)
    if (
        verify.returncode
        or str(release / ENTRY) not in verify.stdout
        or "run interval = 60 seconds" not in verify.stdout
    ):
        raise ValueError("pilot scheduler not verified")
    return dict(
        label=LABEL,
        source_commit=evidence["source_commit"],
        release=release.name,
        tests=evidence["tests"],
    )


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action", choices=("install", "selftest", "callback", "stop", "status")
    )
    action = parser.parse_args().action
    home = execution.HOME
    if action == "install":
        home = execution.root_dir(home)
        with (home / "install.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            out = install(home)
    elif action == "stop":
        out = {"stop_file": str(execution.stop(home))}
    elif action == "status":
        out = json.loads(custody.read(home / "current.json", private=True))
    else:
        manifest = deploy.verify(ROOT)
        if action == "selftest":
            modules = test_modules(ROOT)
            tests = unittest.defaultTestLoader.loadTestsFromNames(modules)
            result = unittest.TextTestRunner().run(tests)
            if not result.wasSuccessful() or result.skipped:
                raise SystemExit(1)
            out = dict(
                source_commit=manifest["source_commit"],
                release=ROOT.name,
                success=True,
                tests=result.testsRun,
                modules=modules,
            )
        else:
            from experiments.pilot.broker import Broker
            from experiments.pilot.operations import scheduled

            out = {
                "status": scheduled(
                    home, Broker(home), verify_tests(home, ROOT), ROOT.name
                ),
                "finished_at": datetime.now(UTC).isoformat(),
            }
    print(json.dumps(out, sort_keys=True))


if __name__ == "__main__":
    main()
