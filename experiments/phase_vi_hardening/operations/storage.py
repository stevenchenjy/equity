"""Measure local storage and, on request, roll only named diagnostic logs without truncation."""

import argparse
from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path
import shutil
import stat
import uuid

BASE = Path.home() / "Library/Application Support"
FILES = {
    "EquityNasdaqShadow": ("logs/collector.log", "logs/collector.err"),
    "EquityNasdaqShadowWitness": ("cron.log",),
    "EquityAccountResearch": ("logs/capture.out", "logs/capture.err"),
    "EquityDecisionResearch": ("collector.log", "errors.log"),
    "EquityMultiHorizonResearch": (
        "collector.log",
        "collector.err.log",
        "health.log",
        "health.err.log",
    ),
}
ROLLOVER = 16 * 1024**2
FREE_FLOOR = 2 * 1024**3


def sizes(home):
    home = Path(home).resolve()
    by_role = {}
    count = 0
    for key, logs in FILES.items():
        root = home / key
        if not root.is_dir() or root.is_symlink():
            raise ValueError("research storage missing or unexpected symlink: " + key)
        observed = {}
        for rel in logs:
            path = root / rel
            if path.absolute() != path.resolve():
                raise ValueError("log symlink")
            if path.exists():
                info = path.stat()
                if not stat.S_ISREG(info.st_mode):
                    raise ValueError("expected regular log")
                observed[rel] = info.st_size
        raw = 0
        used = 0
        archived = 0
        files = 0
        for dirpath, dirs, names in os.walk(root, followlinks=False):
            for n in names:
                p = Path(dirpath) / n
                try:
                    s = p.lstat()
                except FileNotFoundError:
                    continue
                if stat.S_ISREG(s.st_mode):
                    raw += s.st_size
                    used += s.st_blocks * 512
                    files += 1
                    if p.parent.name == "diagnostic-archives":
                        archived += s.st_size
        by_role[key] = dict(
            logical_bytes=raw,
            allocated_bytes=used,
            regular_files=files,
            diagnostic_log_bytes=observed,
            diagnostic_archive_bytes=archived,
        )
        count += sum(v >= ROLLOVER for v in observed.values())
    return by_role, count


def inventory(home=BASE):
    rows, due = sizes(home)
    free = shutil.disk_usage(home).free
    return dict(
        homes=rows,
        total_logical_bytes=sum(v["logical_bytes"] for v in rows.values()),
        filesystem_free_bytes=free,
        log_roll_threshold_bytes=ROLLOVER,
        low_space_attention_bytes=FREE_FLOOR,
        logs_due_for_roll=due,
        attention=bool(due or free < FREE_FLOOR),
        retention="Research ledgers, source receipts, private account records and witnesses retained. No automatic deletion. Diagnostic rollover is on demand.",
    )


def rollover(home=BASE, threshold=ROLLOVER):
    home = Path(home).resolve()
    changes = []
    for key, rels in FILES.items():
        root = home / key
        for rel in rels:
            p = root / rel
            if p.resolve() != p.absolute():
                raise ValueError("unexpected symlink")
            if not p.exists() or p.stat().st_size < threshold:
                continue
            folder = root / "diagnostic-archives"
            if folder.is_symlink():
                raise ValueError("archive symlink")
            folder.mkdir(mode=0o700, exist_ok=True)
            with (folder / ".roll.lock").open("a") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                if not p.exists():
                    continue
                s = p.lstat()
                if (
                    not stat.S_ISREG(s.st_mode)
                    or s.st_nlink != 1
                    or s.st_uid != os.getuid()
                ):
                    raise ValueError("expected a regular user-owned log")
                if s.st_size < threshold:
                    continue
                dest = folder / (
                    p.name
                    + "."
                    + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
                    + "."
                    + uuid.uuid4().hex
                )
                os.rename(p, dest)
                # Open writers retain the renamed inode. A scheduler that has already recreated p wins the race.
                try:
                    fd = os.open(p, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                except FileExistsError:
                    pass
                else:
                    os.close(fd)
                changes.append(
                    dict(research_home=key, log=rel, archived_bytes_at_roll=s.st_size)
                )
    return changes


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("action", choices=["audit", "roll"])
    a = p.parse_args()
    print(
        json.dumps(
            inventory() if a.action == "audit" else rollover(), sort_keys=True, indent=2
        )
    )
