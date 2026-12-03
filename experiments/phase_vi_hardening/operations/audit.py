"""Read-only audit of the installed research services and protected local evidence."""

from collections import Counter
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import plistlib
import re
import shlex
import sqlite3
import subprocess
import sys
from zoneinfo import ZoneInfo

from experiments.phase_vi.evidence import baseline
from ..calendar.settlement_review import DECISION_BY, REVIEW_DATE
from experiments.phase_vi.shadow import health, install
from experiments.phase_vi.shadow.common import HOME, ROOT, stamp

REPO = ROOT.parents[1]
SUPPORT = HOME.parent
OWNER = Path.home()
NY = ZoneInfo("America/New_York")
UTC = timezone.utc
BASE = "0b63379f3a26bc18a57a78ac2b30334ec5d53364"
CODE = "59e5a4e0b06e70e0c2683b95a0db1d4f13e86b40"
HOMES = {
    "nasdaq": SUPPORT / "EquityNasdaqShadow",
    "witness": SUPPORT / "EquityNasdaqShadowWitness",
    "account": SUPPORT / "EquityAccountResearch",
    "decisions": SUPPORT / "EquityDecisionResearch",
    "portfolios": HOME,
}
ROLES = {
    "nasdaq": "org.equity.research.nasdaq-shadow-v1",
    "account": baseline.ACCOUNT_JOB,
    "decisions": "local.equity.research.decision-evaluation-v1",
    "portfolios": install.LABELS["collector"],
    "health": install.LABELS["health"],
}


def call(*args):
    return subprocess.run(
        args, cwd=REPO, text=True, errors="replace", capture_output=True, check=True
    ).stdout


def object_json(path):
    return json.loads(path.read_bytes())


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def observed_age(at, now):
    return round((now - stamp(at)).total_seconds(), 2)


def role_for(cmd):
    forms = {
        "witness": (
            "EquityNasdaqShadowWitness/",
            "phase_iv/forward/witness.py",
            "experiments.phase_iv.forward.witness",
        ),
        "nasdaq": (
            "EquityNasdaqShadow/",
            "phase_iii/forward/shadow.py",
            "experiments.phase_iii.forward.shadow",
        ),
        "decisions": (
            "EquityDecisionResearch/",
            "phase_v/registry/run.py",
            "experiments.phase_v.registry.run",
        ),
        "account": (
            "EquityAccountResearch/",
            "phase_iv/account/capture.py",
            "experiments.phase_iv.account.capture",
        ),
    }
    for role, names in forms.items():
        if not any(n in cmd for n in names):
            continue
        if role == "account":
            reader = any(x in cmd for x in ("--report-only", "--from-vintage"))
            return (
                role
                if not reader and ("capture.py" in cmd or names[-1] in cmd)
                else None
            )
        command = "scheduled" if role == "witness" else "collect"
        return role if re.search(r"\b" + command + r"\b", cmd) else None
    for token, role in (("health", "health"), ("collector", "portfolios")):
        bundled = (
            "EquityMultiHorizonResearch/" in cmd
            or "experiments.phase_vi.shadow.install" in cmd
        ) and "_run " + token in cmd
        if (
            bundled
            or "experiments.phase_vi.shadow." + token in cmd
            or "phase_vi/shadow/" + token + ".py" in cmd
        ):
            return role
    return None


def loaded_arguments(show):
    items = re.findall(r"^\s*arguments = \{\n(.*?)^\s*\}", show, re.M | re.S)
    if len(items) != 1:
        raise ValueError("missing or ambiguous loaded argument block")
    return [x.strip() for x in items[0].splitlines() if x.strip()]


def calendar_descriptor(show):
    blocks = re.findall(r"^\s*descriptor = \{\n(.*?)^\s*\}", show, re.M | re.S)
    return [
        [line.strip() for line in block.splitlines() if line.strip()]
        for block in blocks
    ]


def cadence_ok(role, cfg, loaded_lines):
    if cfg.get("RunAtLoad") is not True or any(
        cfg.get(k)
        for k in (
            "KeepAlive",
            "WatchPaths",
            "QueueDirectories",
            "StartOnMount",
            "Sockets",
        )
    ):
        return False
    if role == "account":
        return (
            cfg.get("StartCalendarInterval") == {"Hour": 21, "Minute": 25}
            and "StartInterval" not in cfg
            and {'"Minute" => 25', '"Hour" => 21'} <= loaded_lines
        )
    expected = 1800 if role == "health" else 900
    return (
        cfg.get("StartInterval") == expected
        and "StartCalendarInterval" not in cfg
        and f"run interval = {expected} seconds" in loaded_lines
    )


def unique_schedule(discovered):
    return discovered == (
        {k: [v] for k, v in ROLES.items()} | {"witness": ["user_cron"]}
    )


def registered_witness(line):
    home = HOMES["witness"]
    digest = sha((REPO / "experiments/phase_iv/forward/witness.py").read_bytes())
    script = home / "releases" / digest / "witness.py"
    args = shlex.split(line, comments=True)
    expected = [
        "2,17,32,47",
        "*",
        "*",
        "*",
        "*",
        str(install.PYTHON.with_name("python3")),
        str(script),
        "scheduled",
        ">>",
        str(home / "cron.log"),
        "2>&1",
    ]
    if args != expected or not line.rstrip().endswith(
        "# equity-research-phase-iv-nasdaq-witness"
    ):
        raise ValueError("unexpected registered witness command or cadence")
    return script


def pending_calendar_reviews(now):
    # Deadlines apply to the installed release pinned by this audit.
    today = now.astimezone(NY).date().isoformat()
    settlement_deadline = datetime.fromisoformat(DECISION_BY).date().isoformat()
    deadlines = {
        "DTC Veterans Day 2028 settlement confirmation": settlement_deadline,
        "NYSE next-year operational calendar extension": "2028-12-29",
    }
    review = {
        name: {"review_before": day, "due": today >= day}
        for name, day in deadlines.items()
    }
    review["DTC Veterans Day 2028 settlement confirmation"]["begin_review_on"] = (
        REVIEW_DATE
    )
    return review


def schedule_scan(verified_additional_labels=()):
    roots = [
        OWNER / "Library/LaunchAgents",
        Path("/Library/LaunchAgents"),
        Path("/Library/LaunchDaemons"),
    ]
    discovered = {k: [] for k in [*ROLES, "witness"]}
    configs = {}
    production = {}
    unreadable = 0
    domain = f"gui/{os.getuid()}"
    for root in roots:
        for path in sorted(root.glob("*.plist")):
            try:
                cfg = plistlib.loads(path.read_bytes())
            except (OSError, plistlib.InvalidFileException):
                unreadable += 1
                continue
            label = cfg.get("Label", "")
            args = cfg.get("ProgramArguments") or [cfg.get("Program", "")]
            role = role_for(" ".join(args))
            if label.startswith("com.steven.equity_research."):
                production[label] = (
                    subprocess.run(
                        ["launchctl", "print", domain + "/" + label],
                        capture_output=True,
                    ).returncode
                    == 0
                )
            if role:
                discovered[role].append(label)
                if label == ROLES.get(role):
                    show = call("/bin/launchctl", "print", domain + "/" + label)
                    # Match complete argument lines from launchd's loaded property list.
                    lines = {s.strip() for s in show.splitlines()}
                    if loaded_arguments(show) != args:
                        raise ValueError("loaded job arguments differ: " + role)
                    interval = cfg.get("StartInterval")
                    daily = cfg.get("StartCalendarInterval")
                    descriptors = calendar_descriptor(show)
                    expected_descriptors = (
                        [['"Hour" => 21', '"Minute" => 25']]
                        if role == "account"
                        else []
                    )
                    if [sorted(row) for row in descriptors] != expected_descriptors:
                        raise ValueError(
                            "loaded calendar has unregistered constraints: " + role
                        )
                    if not cadence_ok(role, cfg, lines):
                        raise ValueError("loaded interval differs: " + role)

                    def field(name):
                        m = re.search(r"^\s*" + name + r" = (.+)$", show, re.M)
                        return m[1].strip() if m else None

                    configs[role] = (
                        cfg,
                        dict(
                            label=label,
                            interval_seconds=interval,
                            daily_local=daily,
                            state=field("state"),
                            runs=field("runs"),
                            last_exit=field("last exit code"),
                            plist_sha256=sha(path.read_bytes()),
                        ),
                    )
    cron = call("/usr/bin/crontab", "-l")
    witness_script = None
    for line in cron.splitlines():
        if line.lstrip().startswith("#"):
            continue
        role = role_for(line)
        if role:
            discovered[role].append("user_cron")
            if role == "witness":
                witness_script = registered_witness(line)
    pids = Counter()
    for line in call("/bin/ps", "-axo", "comm=,command=").splitlines():
        # ps comm may contain spaces. Python command lines identify actual workers;
        # shell/cron parents and idle launchd labels are distinct from executing workers.
        m = re.search(r"(?:^|/)python(?:3(?:\.\d+)?)?\s+", line, re.I)
        if m and " -c " not in line:
            role = role_for(line[m.end() :])
            if role:
                pids[role] += 1
    if (
        not unique_schedule(discovered)
        or set(configs) != set(ROLES)
        or not witness_script
    ):
        raise ValueError(
            "research schedule membership differs from registered roles: "
            + str({k: len(v) for k, v in discovered.items()})
        )
    # An unloaded duplicate label can still be an unwanted schedule at the next login.
    labels = set(ROLES.values()) | set(verified_additional_labels)
    unknown = [
        s.split()[-1]
        for s in call("/bin/launchctl", "list").splitlines()
        if s.split()
        and s.split()[-1].startswith(("local.equity.research.", "org.equity.research."))
        and s.split()[-1] not in labels
    ]
    if unreadable:
        raise ValueError("unreadable scheduler definitions prevent complete inventory")
    if unknown or any(n > 1 for n in pids.values()):
        raise ValueError(
            "duplicate running research worker or unrecognized loaded research label"
        )
    return (
        configs,
        witness_script,
        dict(
            plist_scan_unreadable=unreadable,
            schedules_by_role=discovered,
            active_python_worker_counts={k: pids[k] for k in discovered},
            production_neighbor_loaded=production,
            extra_loaded_research_labels=unknown,
        ),
    )


def identified(mappings, release):
    rels = [r for _, r in mappings]
    rev = call("/usr/bin/git", "log", "-1", "--format=%H", BASE, "--", *rels).strip()
    for actual, rel in mappings:
        with actual.open("rb") as f:
            raw = f.read()
        for ref in [rev, BASE]:
            proc = subprocess.run(
                ["/usr/bin/git", "show", ref + ":" + rel],
                cwd=REPO,
                capture_output=True,
                check=True,
            )
            if sha(raw) != sha(proc.stdout):
                raise ValueError(
                    "installed dependency differs from committed bytes: " + rel
                )
    return dict(
        release_id=release,
        files_verified=len(mappings),
        matching_source_revision=rev,
        provenance="matching commit for release members; legacy packaging identifies installed bytes by content hash",
    )


def account_proof(home, now, schedule):
    path = home / "performance.sqlite3"
    refdir = home / "vintages"
    vintages = sorted(refdir.glob("*.sqlite3"))
    if not vintages:
        raise ValueError("no account checkpoint")
    vintage = vintages[-1]
    if sha(vintage.read_bytes()) != vintage.with_suffix(".sha256").read_text().strip():
        raise ValueError("private account checkpoint digest mismatch")
    db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
    covered = []
    try:
        db.execute("ATTACH DATABASE ? AS prior", (vintage.as_uri() + "?mode=ro",))
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        if db.execute("pragma quick_check").fetchone() != ("ok",) or list(
            db.execute("pragma foreign_key_check")
        ):
            raise ValueError("account SQLite integrity failed")
        for h, raw in db.execute("select hash,body from blobs"):
            if h != sha(raw):
                raise ValueError("account source digest mismatch")
        for table in (
            "blobs",
            "baseline",
            "sources",
            "facts",
            "parsed",
            "snapshot_supplements",
            "runs",
        ):
            if db.execute(
                f"select 1 from (select * from prior.{table} except select * from main.{table}) limit 1"
            ).fetchone():
                raise ValueError("account archived prefix differs: " + table)
            covered.append(table)
        last = db.execute("select max(checked_utc) from runs").fetchone()[0]
    finally:
        db.close()
    local = now.astimezone(NY)
    due = local.replace(
        hour=schedule["Hour"], minute=schedule["Minute"], second=0, microsecond=0
    )
    if now < due + timedelta(minutes=30):
        due -= timedelta(days=1)
    return dict(
        last_capture_utc=last,
        latest_due=due.isoformat(),
        fresh=due <= stamp(last) <= now,
        private_checkpoint_rows_preserved=True,
        checked_prefix_tables=covered,
        raw_blobs_verified=True,
        account_source_coverage="capture heartbeat measures local records received; continuous brokerage coverage is external",
    )


def audit(verified_additional_labels=None):
    if verified_additional_labels is None:
        verified_additional_labels = []
        # This integration branch can also audit hosts that still run only the original six roles.
        from experiments.operational_integration.operations import deploy

        if (OWNER / "Library/LaunchAgents" / (deploy.LABEL + ".plist")).is_file():
            from experiments.operational_integration.host import report_service

            verified_additional_labels.append(report_service()["label"])
    now = datetime.now(UTC)
    cfg, witness, schedules = schedule_scan(verified_additional_labels)
    inherited = baseline.services()
    past = object_json(ROOT / "evidence/baseline.json")
    baseline.continuity(past["services_before_new_service_activation"], inherited)
    live = install.status(HOME, install.AGENTS)
    manifest = install.verify_release(Path(live["jobs"]["collector"]["release"]))
    if manifest["source_commit"] != CODE or any(
        Path(x["release"]).name != manifest["release_id"] for x in live["jobs"].values()
    ):
        raise ValueError("unexpected Phase VI installed revision")
    for name, h in manifest["files"].items():
        if sha((REPO / name).read_bytes()) != h:
            raise ValueError("commit and Phase VI release diverged: " + name)
    via = health.check(HOME, force=True)
    vi = dict(
        source_commit=CODE,
        release_id=manifest["release_id"],
        files_verified=len(manifest["files"]),
        health=via["status"],
        issues=via["issues"],
        scheduled_health_stale=live["health_report_stale"],
        registered_at=via.get("registered_at"),
        recorded_closes=via.get("recorded_closes"),
        sessions=via.get("sessions"),
        fills=via.get("simulated_fills"),
        missed_sessions=via.get("missed_sessions"),
        replayed_packets=via.get("replay", {}).get("replayed_packets"),
        preserved_inception=via.get("registered_at")
        == object_json(ROOT / "evidence/activation.json")["registration"][
            "registered_at"
        ],
    )
    n = inherited["nasdaq"]
    dest = HOMES["nasdaq"]
    version = past["predecessor_Git_evidence"]["Nasdaq_release_sha256"]
    members = past["predecessor_Git_evidence"]["Nasdaq_bundle_members_sha256"]
    nas = identified(
        [
            (dest / "releases" / version / "experiments" / r, "experiments/" + r)
            for r in members
        ],
        version,
    )
    ns = object_json(dest / "state/status.json")
    latest = object_json(HOMES["witness"] / "last_scheduled.json")
    nas.update(
        registration_commit=n["registered_commit"],
        mirror_matches=n["mirror_identical"],
        sessions=n["primary_ledger"]["sessions_after_anchor"],
        heartbeat_age_seconds=observed_age(ns["as_of"], now),
        next_eligible=ns.get("earliest_collect"),
        past_due=bool(
            ns.get("earliest_collect")
            and now > stamp(ns["earliest_collect"]) + timedelta(minutes=30)
        ),
        fills=sum(n["primary_ledger"]["fills"].values()),
    )
    wit = identified(
        [(witness, "experiments/phase_iv/forward/witness.py")], witness.parent.name
    )
    if (
        sha(witness.read_bytes()) != witness.parent.name
        or not n["current_witness_version_seen_in_scheduled_run"]
    ):
        raise ValueError("wrong scheduled witness release")
    wit.update(
        heartbeat_age_seconds=observed_age(latest["checked_utc"], now),
        shared_primary_lock_on_takeover=True,
        used_takeover_at_last_run=latest["used_frozen_collector"],
    )
    from experiments.operational_integration.registry.compatibility import operate

    dec = operate("verify")
    reg = dict(
        release_id=dec["release_id"],
        files_verified=dec["files_verified"],
        matching_source_revision=dec.get("adapter_commit", dec["baseline_commit"]),
        frozen_source_revision=dec["baseline_commit"],
        input_adapter=dec["input_adapter"],
        capture_sha256=dec["capture_sha256"],
    )
    reg.update(
        decisions=dec["decisions"],
        outcomes=dec["checkpoint_outcomes"],
        verified_rows=dec["verified_rows"],
        receipt_age_seconds=observed_age(dec["last_completed_utc"], now),
        input_errors=dec["source_and_price_errors"],
    )
    acc_program = Path(cfg["account"][0]["ProgramArguments"][1]).parent
    names = ("capture.py", "measurement.py", "sources.py")
    acc = identified(
        [(acc_program / n, "experiments/phase_iv/account/" + n) for n in names],
        acc_program.name,
    )
    if (
        sha(
            b"".join(n.encode() + b"\0" + (acc_program / n).read_bytes() for n in names)
        )
        != acc_program.name
    ):
        raise ValueError("account release hash mismatch")
    acc.update(account_proof(HOMES["account"], now, cfg["account"][1]["daily_local"]))
    issues = []
    if any(v[1]["last_exit"] != "0" for v in cfg.values()):
        issues.append("research job last exit")
    if (
        via["status"] != "ok"
        or vi["scheduled_health_stale"]
        or not vi["preserved_inception"]
    ):
        issues.append("Phase VI health, freshness or inception")
    if not acc["fresh"]:
        issues.append("account capture due")
    if nas["past_due"] or not (
        0 <= nas["heartbeat_age_seconds"] < 2 * cfg["nasdaq"][1]["interval_seconds"]
    ):
        issues.append("Nasdaq close or heartbeat due")
    if not 0 <= wit["heartbeat_age_seconds"] <= 1800:
        issues.append("witness heartbeat due")
    from .storage import inventory

    maintenance = pending_calendar_reviews(now)
    issues.extend(name for name, check in maintenance.items() if check["due"])
    storage = inventory()
    if storage["attention"]:
        issues.append("review log storage")
    return dict(
        as_of_utc=now.isoformat(),
        status="attention" if issues else "ok",
        issues=issues,
        jobs={r: item[1] for r, item in cfg.items()},
        inventory=schedules,
        nasdaq=nas,
        witness=wit,
        account=acc,
        decisions=reg,
        phase_vi=vi,
        calendar_maintenance=maintenance,
        storage=storage,
    )


if __name__ == "__main__":
    result = audit()
    print(json.dumps(result, indent=2, sort_keys=True))
    sys.exit(int(bool(result["issues"])))
