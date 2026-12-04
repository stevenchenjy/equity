"""Stage committed research reporting code and manage its one dedicated macOS user job."""

import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import plistlib
import re
import subprocess
import sys
import tempfile
from zoneinfo import TZPATH

HOME = Path.home() / "Library/Application Support/EquityOperationalReports"
AGENTS = Path.home() / "Library/LaunchAgents"
LABEL = "org.equity.research.integration-reports-v1"
PYTHON = "/Library/Frameworks/Python.framework/Versions/3.13/bin/python3.13"
ENTRY = "experiments/operational_integration/operations/deploy.py"
REPO = Path(__file__).resolve().parents[3]
DOMAIN = f"gui/{os.getuid()}"
SPECIAL_CLOCKS = ((12, 46), (15, 46))
# Calendar wakes reset launchd's interval. An explicit next half hour prevents
# a 12:46 same-slot check from delaying the first 13:00 decision until 13:16.
WALL_CLOCKS = tuple(
    sorted((*SPECIAL_CLOCKS, *(divmod(m, 60) for m in range(570, 961, 30))))
)
# Exact pre-alignment deploy.py blobs shipped with the two supplemental clocks.
TWO_CLOCK_RELEASES = frozenset(
    {
        "8c66531af3ec2e1c734483e66790813607fe65167c1f91f9cbfdd3cdeb1b4b13",
        "8cb5d9a7d128ada886cf71649caaaf667944f01913cee3705db3566ff19354d6",
        "62e32201093aa70cf1b7408ce7bc7a6310d197145378fbebd22f89626ccaf863",
        "95fa2c9588f18dc39fc3af5194513f7770710d2dc16791eac66b57b09cd3bba1",
        "c5e2238ce14e1c89f468fa5f9f9747101b02e952e84bc4424a4ad00a3b75c6a9",
        "e00d4aa29e791a28b6a8d352bf627b3545537e7c678a158fb65ba630a4306a77",
    }
)
INITIAL_DEPLOY_SHA = "2b5169d770a80d110a439f8a0784665ab89cc40458ae8f412d1137d3482f0922"


def eastern_host(localtime=Path("/etc/localtime")):
    """launchd calendar intervals follow the system zone, regardless of task environment."""
    return any(
        (zone := Path(folder) / "America/New_York").is_file()
        and localtime.is_file()
        and zone.samefile(localtime)
        for folder in TZPATH
    ) or localtime.resolve().parts[-2:] == ("America", "New_York")


def loaded_clocks(output):
    result = []
    for block in re.findall(
        r"stream = com\.apple\.launchd\.calendarinterval[^}]*descriptor = \{([^}]+)\}",
        output,
    ):
        fields = dict(re.findall(r'"(\w+)" => (\d+)', block))
        if set(fields) != {"Hour", "Minute"}:
            raise ValueError("unexpected publisher calendar trigger fields")
        result.append((int(fields["Hour"]), int(fields["Minute"])))
    return tuple(sorted(result))


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def binary(obj):
    return (json.dumps(obj, sort_keys=True, separators=(",", ":")) + "\n").encode()


def git(*args):
    return subprocess.check_output(["/usr/bin/git", "-C", str(REPO), *args])


def files():
    from experiments.phase_vi.shadow.install import FILES

    names = set(FILES)
    names.update(
        {
            "experiments/earnings_alpha/forward.py",
            "experiments/earnings_alpha/PROTOCOL.md",
        }
    )
    from experiments.event_aware.runtime import FILES as event_files

    names.update("experiments/event_aware/" + filename for filename in event_files)
    names.update(
        "experiments/market_wide/" + p
        for p in (
            "common.py",
            "runtime.py",
            "depth.py",
            "performance.py",
            "catalysts.py",
            "registry.json",
            "model.json",
        )
    )
    names.update(
        [
            "experiments/phase_iii/forward/specification.json",
            "experiments/operational_integration/strategy/quote_cost_registration.json",
            "experiments/phase_vi_hardening/calendar/settlement_review.py",
            "experiments/phase_vi_hardening/controls/protocol.json",
            "experiments/phase_vi_hardening/controls/source.py",
        ]
    )
    dirs = {
        "experiments/phase_vi_hardening/reporting": "custody evidence lineage measures render",
        "experiments/phase_vi_hardening/broker": "source readiness",
        "experiments/operational_integration/broker": "adapter transport publisher_transport collect marks",
        "experiments/operational_integration/account": "daily lots sync performance records reconcile",
        "experiments/phase_iv/account": "capture measurement sources",
        "experiments/operational_integration/strategy": "prospective",
        "experiments/operational_integration/operations": "sources worker deploy account_cadence close_account",
    }
    for folder, nameset in dirs.items():
        names.update(folder + "/" + x + ".py" for x in nameset.split())
    names.update(
        "09_scripts/equity_research/" + module + ".py"
        for module in (
            "shadow_llm_provider",
            "daily_common",
            "equity_naming",
            "portfolio_archive",
        )
    )
    names.update(
        (
            "00_project_control/shadow_llm_config.json",
            "01_policies/equity_display_names.json",
        )
    )
    names.update(
        (
            "experiments/pilot/reporting.py",
            "experiments/pilot/simulation.py",
            "experiments/pilot/broker_auth.py",
        )
    )
    intelligence = REPO / "experiments/investment_intelligence"
    for folder in ("", "instruments", "portfolio", "research", "resolution"):
        for member in (intelligence / folder).glob("*"):
            if (
                member.is_file()
                and member.suffix in (".py", ".json")
                and not member.name.startswith("test_")
                and member.name not in {"verify.py", "evidence.py", "evidence.json"}
            ):
                names.add(member.relative_to(REPO).as_posix())
    names.update(
        (
            "experiments/operational_integration/strategy/results/risk.json",
            "experiments/phase_vi/risk/results/profile_replay.csv",
            "experiments/phase_ii/data/prices.csv.gz",
            "experiments/phase_ii/equities/data/prices.csv.gz",
        )
    )
    return sorted(names)


def verify(release):
    if release.is_symlink() or not re.fullmatch(r"[a-f0-9]{64}", release.name):
        raise ValueError("unexpected release path")
    m = json.loads((release / "release.json").read_bytes())
    if sha(binary(m)) != release.name or not re.fullmatch(
        "[a-f0-9]{40,64}", m["source_commit"]
    ):
        raise ValueError("release manifest hash mismatch")
    seen = set()
    for p in release.rglob("*"):
        if p.is_symlink():
            raise ValueError("release symlink")
        if p.is_file():
            seen.add(p.relative_to(release).as_posix())
    if set(m["files"]) | {"release.json"} != seen:
        raise ValueError("release file list mismatch")
    for k, h in m["files"].items():
        if sha((release / k).read_bytes()) != h:
            raise ValueError("release file differs: " + k)
    return m


def args(release, command="_run"):
    return [PYTHON, "-I", "-B", str(release / ENTRY), command]


def stage(home, *, extra_files=()):
    from experiments.phase_vi_hardening.reporting import custody

    releases = custody.private_directory(home, home / "releases", create=True)
    commit = git("rev-parse", "--verify", "HEAD^{commit}").decode().strip()
    data = {}
    for name in sorted(set(files()) | set(extra_files)):
        source = REPO / name
        if source.is_symlink() or not source.is_file():
            raise ValueError("missing runtime file: " + name)
        data[name] = git("show", commit + ":" + name)
        if data[name] != source.read_bytes():
            raise ValueError("runtime file differs from commit: " + name)
    manifest = {"source_commit": commit, "files": {k: sha(v) for k, v in data.items()}}
    key = sha(binary(manifest))
    release = releases / key
    if not release.exists():
        with tempfile.TemporaryDirectory(dir=releases) as tmp:
            work = Path(tmp) / key
            for k, raw in data.items():
                p = work / k
                p.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                p.write_bytes(raw)
            (work / "release.json").write_bytes(binary(manifest))
            verify(work)
            work.rename(release)
    verify(release)
    subprocess.run(args(release, "_check"), capture_output=True, check=True)
    return release


def job(home, release, deploy_hash=None):
    clocks = SPECIAL_CLOCKS if deploy_hash in TWO_CLOCK_RELEASES else WALL_CLOCKS
    if (release / "experiments/event_aware/runtime.py").is_file():
        clocks = tuple(
            sorted(set(clocks) | {divmod(m, 60) for m in range(570, 960, 10)})
        )
    if (
        release / "experiments/operational_integration/broker/publisher_transport.py"
    ).is_file():
        clocks = tuple(sorted(set(clocks) | {(8, 30), (9, 15)}))
    spec = dict(
        Label=LABEL,
        ProgramArguments=args(release),
        WorkingDirectory=str(release),
        StartInterval=1800,
        StartCalendarInterval=[dict(Hour=h, Minute=m) for h, m in clocks],
        RunAtLoad=True,
        Umask=0o077,
        ProcessType="Background",
        StandardOutPath=str(home / "logs/publisher.log"),
        StandardErrorPath=str(home / "logs/errors.log"),
    )
    if deploy_hash == INITIAL_DEPLOY_SHA:
        spec.pop("StartCalendarInterval")
    return spec


def ctl(*a):
    return subprocess.run(["/bin/launchctl", *a], capture_output=True, text=True)


def check_ctl(*a):
    r = ctl(*a)
    if r.returncode:
        raise RuntimeError(f"launchctl {a[0]} failed: " + r.stderr.strip())


def inspect(home, agents):
    plist = agents / (LABEL + ".plist")
    loaded = ctl("print", DOMAIN + "/" + LABEL)
    rel = None
    if plist.is_symlink():
        raise ValueError("unsafe agent plist")
    if plist.is_file():
        actual = plistlib.loads(plist.read_bytes())
        rel = Path(actual["WorkingDirectory"])
        if rel.parent != home / "releases":
            raise ValueError("unexpected registered release root")
        manifest = verify(rel)
        expected = job(home, rel, manifest["files"][ENTRY])
        if actual != expected:
            raise ValueError("unsafe agent ownership")
    if loaded.returncode == 0 and (
        not rel
        or f"path = {plist}" not in loaded.stdout
        or "run interval = 1800 seconds" not in loaded.stdout
    ):
        raise ValueError("unexpected loaded service")
    if loaded.returncode == 0:
        registered_clocks = tuple(
            (i["Hour"], i["Minute"]) for i in actual.get("StartCalendarInterval", [])
        )
        if loaded_clocks(loaded.stdout) != registered_clocks:
            raise ValueError("loaded calendar triggers differ from the registered job")
        argblock = re.search(
            r"^\s*arguments = \{\n(.*?)^\s*\}", loaded.stdout, re.M | re.S
        )
        if not argblock or [
            v.strip() for v in argblock[1].splitlines() if v.strip()
        ] != args(rel):
            raise ValueError("loaded arguments differ from the pinned release")
    return plist, rel, loaded


def deploy(home, agents, release, replace=False):
    from experiments.phase_vi.shadow.common import written
    from experiments.phase_vi_hardening.reporting import custody

    dest, old, loaded = inspect(home, agents)
    if not eastern_host():
        raise ValueError(
            "New York system timezone required for scheduled intraday observation clocks"
        )
    from itertools import chain

    for p in chain.from_iterable(
        x.glob("*.plist")
        for x in (agents, Path("/Library/LaunchAgents"), Path("/Library/LaunchDaemons"))
    ):
        if p == dest:
            continue
        try:
            parsed = plistlib.loads(p.read_bytes())
        except (OSError, ValueError, plistlib.InvalidFileException):
            continue
        line = " ".join(parsed.get("ProgramArguments") or [])
        if (
            ENTRY in line
            or "experiments.operational_integration.operations.worker" in line
            or parsed.get("Label") == LABEL
        ):
            raise ValueError("duplicate reporting scheduler definition: " + p.name)
    cron = subprocess.run(["/usr/bin/crontab", "-l"], text=True, capture_output=True)
    if any(
        (ENTRY in ln or "experiments.operational_integration.operations.worker" in ln)
        for ln in cron.stdout.splitlines()
        if not ln.lstrip().startswith("#")
    ):
        raise ValueError("duplicate reporting cron schedule")
    if old != release and old and not replace:
        raise ValueError("different registered report release; use activate --replace")
    if old and old != release and loaded.returncode == 0:
        check_ctl("bootout", DOMAIN + "/" + LABEL)
        loaded = ctl("print", DOMAIN + "/" + LABEL)
    logs = custody.private_directory(home, home / "logs", create=True)
    for name in ("publisher.log", "errors.log"):
        path = logs / name
        if not custody.regular(path, private=True, missing=True):
            fd = os.open(
                path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600
            )
            os.close(fd)
    if not old or old != release:
        written(dest, plistlib.dumps(job(home, release)))
    if loaded.returncode:
        check_ctl("bootstrap", DOMAIN, str(dest))
    _, actual, observed = inspect(home, agents)
    if actual != release or observed.returncode:
        raise ValueError("job failed activation")


def status(home, agents):
    _, release, loaded = inspect(home, agents)
    result = dict(
        label=LABEL,
        loaded=loaded.returncode == 0,
        release=release.name if release else None,
    )
    if release:
        result.update(source_commit=verify(release)["source_commit"])
    for k in ("runs", "last exit code", "state"):
        m = re.search(r"^\s*" + k + r" = (.+)$", loaded.stdout, re.M)
        if m:
            result[k.replace(" ", "_")] = m[1].strip()
    if (home / "last_attempt.json").is_file():
        result["last_attempt"] = json.loads((home / "last_attempt.json").read_bytes())
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "action",
        choices=[
            "stage",
            "activate",
            "status",
            "stop",
            "audit",
            "_check",
            "_run",
            "_audit",
        ],
    )
    p.add_argument("--replace", action="store_true")
    o = p.parse_args()
    os.umask(0o077)
    if o.action in ("_check", "_run", "_audit"):
        if sys.version_info[:2] != (3, 13):
            raise ValueError("registered interpreter is Python 3.13")
        verify(REPO)
        sys.path.insert(0, str(REPO))
        from experiments.operational_integration.operations.worker import run, audit

        if o.action == "_check":
            from experiments.operational_integration.broker.collect import (
                main as broker_main,
            )

            from experiments.operational_integration.account.reconcile import reconcile
            from experiments.operational_integration.broker.marks import (
                main as mark_main,
            )
            from experiments.operational_integration.strategy.prospective import (
                scheduled_status,
            )

            from experiments.investment_intelligence.publisher import deps
            from experiments.investment_intelligence.journal import protocol

            from experiments.investment_intelligence.resolution import cases, versions
            from datetime import datetime, UTC

            from experiments.market_wide.runtime import setup as register_wide
            import sqlite3
            from contextlib import closing

            with closing(sqlite3.connect(":memory:")) as probe:
                register_wide(probe)
            from experiments.event_aware.runtime import setup as register_events

            with closing(sqlite3.connect(":memory:")) as probe:
                register_events(probe)
            from experiments.earnings_alpha.forward import setup as register_earnings

            with closing(sqlite3.connect(":memory:")) as probe:
                register_earnings(probe)
            deps()
            protocol()
            versions.eligible(datetime.now(UTC))
            if not callable(cases.resolve) or not callable(cases.discovery):
                raise ValueError("missing opportunity resolution entry point")
            if not all(
                map(
                    callable, [broker_main, run, scheduled_status, reconcile, mark_main]
                )
            ):
                raise ValueError("missing installed worker entry point")
        if o.action == "_run":
            os.environ["EQUITY_PUBLISHER_MOOMOO"] = "dedicated"
            print(json.dumps(run(), sort_keys=True))
        if o.action == "_audit":
            print(json.dumps(audit(), sort_keys=True))
        return
    from experiments.phase_vi_hardening.reporting import custody

    if o.action == "audit":
        _, release, _ = inspect(HOME, AGENTS)
        if not release:
            raise ValueError("reporting service not installed")
        subprocess.run(args(release, "_audit"), check=True)
        return
    if o.action == "status":
        print(json.dumps(status(HOME, AGENTS), indent=2))
        return
    custody.private_directory(HOME, create=True)
    with (HOME / "deployment.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if o.action == "stop":
            path, rel, loaded = inspect(HOME, AGENTS)
            if not loaded.returncode:
                check_ctl("bootout", DOMAIN + "/" + LABEL)
            if rel:
                path.unlink()
        else:
            release = stage(HOME)
            if o.action == "activate":
                deploy(HOME, AGENTS, release, o.replace)
            print(
                json.dumps(
                    dict(
                        release=release.name,
                        source_commit=verify(release)["source_commit"],
                    )
                )
            )


if __name__ == "__main__":
    main()
