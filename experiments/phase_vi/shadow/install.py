"""Stage a Git-backed, content-addressed Phase VI release and manage its two user jobs."""

import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import plistlib
import re
import runpy
import subprocess
import sys
import tempfile

HOME = Path.home() / "Library/Application Support/EquityMultiHorizonResearch"
AGENTS = Path.home() / "Library/LaunchAgents"
PYTHON = Path("/Library/Frameworks/Python.framework/Versions/3.13/bin/python3.13")
ROLES = {"collector": 900, "health": 1800}
LABELS = {role: f"org.equity.research.phase-vi-{role}-v1" for role in ROLES}
ENTRY = "experiments/phase_vi/shadow/install.py"
GROUPS = {
    "experiments/multi_strategy/options_model": "model.py",
    "experiments/phase_iv/execution": "ledger.py",
    "experiments/phase_v/registry": "engine.py evaluate.py sectors.json sector_baskets.json",
    "experiments/phase_vi/configs": "shadow.json",
    "experiments/phase_vi/engines": "active.py daily.py review.py schema.py source_adapter.py protocol.json opportunity.schema.json",
    "experiments/phase_vi/execution": "simulator.py calendar_clock.py comparison.py config.json",
    "experiments/phase_vi/risk": "allocation.py analytics.py protocol.json",
    "experiments/phase_vi/shadow": "attribution.py books.py collector.py common.py health.py install.py journal.py market.py outcomes.py",
}
FILES = sorted(
    f"{folder}/{name}" for folder, names in GROUPS.items() for name in names.split()
)


def json_bytes(obj):
    return (
        json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n"
    ).encode()


def sha(data):
    return hashlib.sha256(data).hexdigest()


def read_json(path):
    return json.loads(path.read_bytes())


def atomic(path, raw):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
        temp = Path(handle.name)
        try:
            handle.write(raw)
            handle.flush()
            os.fsync(handle.fileno())
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)


def git(repo, *args):
    return subprocess.run(
        ["/usr/bin/git", "-C", str(repo), *args], check=True, capture_output=True
    ).stdout


def committed_files(repo):
    commit = git(repo, "rev-parse", "--verify", "HEAD^{commit}").decode().strip()
    data = {}
    for name in FILES:
        src = repo / name
        if not src.is_file() or src.is_symlink():
            raise ValueError(f"missing or nonregular release source: {name}")
        try:
            blob = git(repo, "show", f"{commit}:{name}")
        except subprocess.CalledProcessError as exc:
            raise ValueError(
                f"runtime file missing from commit {commit}: {name}"
            ) from exc
        if src.read_bytes() != blob:
            raise ValueError(f"uncommitted runtime dependency: {name}")
        data[name] = blob
    return commit, data


def verify_release(release):
    if release.is_symlink() or not re.fullmatch(r"[0-9a-f]{64}", release.name):
        raise ValueError("invalid release location")
    manifest = read_json(release / "release.json")
    digests = manifest["files"]
    if (
        set(digests) != set(FILES)
        or sha(json_bytes(digests)) != release.name
        or manifest["release_id"] != release.name
        or not re.fullmatch(r"[0-9a-f]{40,64}", manifest["source_commit"])
    ):
        raise ValueError("release manifest mismatch")
    present = set()
    for item in release.rglob("*"):
        if item.is_symlink():
            raise ValueError("release contains a symlink")
        if item.is_file():
            present.add(item.relative_to(release).as_posix())
    if present != set(FILES) | {"release.json"}:
        raise ValueError("release file set mismatch")
    for name, expected in digests.items():
        if sha((release / name).read_bytes()) != expected:
            raise ValueError(f"release file mismatch: {name}")
    return manifest


def materialize(home, commit, data):
    hashes = {name: sha(raw) for name, raw in data.items()}
    identity = sha(json_bytes(hashes))
    releases = home / "releases"
    releases.mkdir(mode=0o700, parents=True, exist_ok=True)
    dest = releases / identity
    if not dest.exists():
        with tempfile.TemporaryDirectory(dir=releases) as scratch:
            stage = Path(scratch) / identity
            for name, raw in data.items():
                (stage / name).parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                (stage / name).write_bytes(raw)
            (stage / "release.json").write_bytes(
                json_bytes(
                    dict(release_id=identity, source_commit=commit, files=hashes)
                )
            )
            verify_release(stage)
            stage.rename(dest)
    verify_release(dest)
    return dest


def arguments(release, operation):
    return [str(PYTHON), "-I", "-B", str(release / ENTRY), "_run", operation]


def plist(home, release, role):
    return dict(
        Label=LABELS[role],
        ProgramArguments=arguments(release, role),
        WorkingDirectory=str(release),
        RunAtLoad=True,
        StartInterval=ROLES[role],
        StandardOutPath=str(home / f"{role}.log"),
        StandardErrorPath=str(home / f"{role}.err.log"),
        ProcessType="Background",
        Umask=0o077,
    )


def stage(repo, home):
    if not PYTHON.is_file():
        raise ValueError(f"required Python unavailable: {PYTHON}")
    commit, data = committed_files(repo)
    release = materialize(home, commit, data)
    subprocess.run(arguments(release, "preflight"), check=True, capture_output=True)
    return release


def owned(path, home, role):
    if path.is_symlink():
        raise ValueError(f"refusing a symlink LaunchAgent: {path}")
    old = plistlib.loads(path.read_bytes())
    release = Path(old["WorkingDirectory"])
    if (
        release.parent != home / "releases"
        or not re.fullmatch(r"[0-9a-f]{64}", release.name)
        or old != plist(home, release, role)
    ):
        raise ValueError(f"unrecognized LaunchAgent ownership: {path.name}")
    return release


def ctl(*args):
    return subprocess.run(["/bin/launchctl", *args], capture_output=True, text=True)


def checked(*args):
    result = ctl(*args)
    if result.returncode:
        raise RuntimeError(
            f"launchctl {args[0]} failed ({result.returncode}): {result.stderr.strip()}"
        )


def inventory(home, agents):
    domain = f"gui/{os.getuid()}"
    items = {}
    for role, label in LABELS.items():
        path = agents / f"{label}.plist"
        existing = (
            owned(path, home, role) if path.exists() or path.is_symlink() else None
        )
        show = ctl("print", f"{domain}/{label}")
        active = show.returncode == 0
        if active:
            match = re.search(r"^\s*path = (.+)$", show.stdout, re.MULTILINE)
            if existing is None or not match or match[1].strip() != str(path):
                raise ValueError(
                    f"loaded label belongs to an unrecognized path: {label}"
                )
        items[role] = dict(
            label=label,
            path=str(path),
            loaded=active,
            release=str(existing) if existing else None,
        )
        if active:
            for key in ("state", "runs", "last exit code"):
                found = re.search(rf"^\s*{key} = (.+)$", show.stdout, re.MULTILINE)
                if found:
                    items[role][key.replace(" ", "_")] = found[1].strip()
    return domain, items


def activate(home, agents, release):
    domain, items = inventory(home, agents)
    for item in items.values():
        if item["release"] and item["release"] != str(release):
            raise ValueError(
                "a different release is installed; inspect and stop it before switching"
            )
    for role, item in items.items():
        path = Path(item["path"])
        if not item["release"]:
            atomic(path, plistlib.dumps(plist(home, release, role)))
        if not item["loaded"]:
            checked("bootstrap", domain, str(path))
    _, result = inventory(home, agents)
    if not all(
        job["loaded"] and job["release"] == str(release) for job in result.values()
    ):
        raise RuntimeError("both expected jobs must be loaded on the verified release")
    return result


def stop(home, agents):
    domain, items = inventory(home, agents)
    # Stop the writer and then the independent reader. SQLite owns crash rollback.
    for item in items.values():
        if item["loaded"]:
            checked("bootout", f"{domain}/{item['label']}")
        if item["release"]:
            Path(item["path"]).unlink()
    return inventory(home, agents)[1]


def run_installed(operation):
    if sys.version_info[:2] != (3, 13):
        raise RuntimeError("release requires Python 3.13")
    release = Path(__file__).resolve().parents[3]
    manifest = verify_release(release)
    sys.path.insert(0, str(release))
    if operation == "preflight":
        from experiments.phase_vi.shadow import (
            books,
            collector,
            health,
            journal,
            market,
        )
        from experiments.phase_vi.engines import daily

        assert all(
            (books.step, collector.run, health.check, daily.read_registry, market.facts)
        )
        if len(journal.registered_hashes()) != 4 or not journal.sectors():
            raise ValueError("missing registered inputs")
        return dict(release_id=release.name, source_commit=manifest["source_commit"])
    if operation == "audit":
        sys.argv = ["health", "--full"]
        runpy.run_module("experiments.phase_vi.shadow.health", run_name="__main__")
        return None
    if operation not in ROLES:
        raise ValueError("invalid release command")
    sys.argv = [operation]
    runpy.run_module(f"experiments.phase_vi.shadow.{operation}", run_name="__main__")
    return None


def status(home, agents):
    result = {"jobs": inventory(home, agents)[1], "release_integrity": {}}
    for release in {
        item["release"] for item in result["jobs"].values() if item["release"]
    }:
        manifest = verify_release(Path(release))
        result["release_integrity"][manifest["release_id"]] = manifest["source_commit"]
    result["health_report_stale"] = True
    for name in ("last_attempt", "health"):
        path = home / (name + ".json")
        result[name] = read_json(path) if path.is_file() else None
    if result["health"]:
        from datetime import datetime, timezone

        checked_at = datetime.fromisoformat(result["health"]["checked_at"])
        age = (datetime.now(timezone.utc) - checked_at).total_seconds()
        result["health_report_age_seconds"] = round(age)
        result["health_report_stale"] = age < -60 or age > 5400
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action", choices=["stage", "activate", "status", "audit", "stop", "_run"]
    )
    parser.add_argument("operation", nargs="?")
    args = parser.parse_args()
    os.umask(0o077)
    if args.action == "_run":
        result = run_installed(args.operation)
    elif args.action == "status":
        result = status(HOME, AGENTS)
    elif args.action == "audit":
        _, jobs = inventory(HOME, AGENTS)
        release = jobs["health"]["release"]
        if not release:
            raise SystemExit("no installed Phase VI health job")
        verify_release(Path(release))
        return subprocess.run(arguments(Path(release), "audit")).returncode
    else:
        HOME.mkdir(mode=0o700, parents=True, exist_ok=True)
        with (HOME / "install.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            if args.action == "stop":
                result = stop(HOME, AGENTS)
            else:
                release = stage(Path(__file__).resolve().parents[3], HOME)
                result = dict(
                    release=str(release),
                    source_commit=verify_release(release)["source_commit"],
                )
                if args.action == "activate":
                    result["jobs"] = activate(HOME, AGENTS, release)
    if result is not None:
        print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
