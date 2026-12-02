"""Install one user-cron witness for an existing registered research collector on macOS."""

import hashlib
import os
from pathlib import Path
import shlex
import subprocess
import sys

from witness import DEST, SCRIPT_DIR, registered

TAG = "# equity-research-phase-iv-nasdaq-witness"


def current_table():
    read = subprocess.run(["/usr/bin/crontab", "-l"], capture_output=True, text=True)
    if read.returncode == 1 and "no crontab for" in read.stderr:
        return ""
    read.check_returncode()
    return read.stdout


def desired(table, entry):
    lines = table.splitlines(keepends=True)
    hits = [i for i, line in enumerate(lines) if line.rstrip().endswith(TAG)]
    if len(hits) > 1:
        raise ValueError("multiple existing witness entries")
    if hits:
        lines[hits[0]] = entry + "\n"
        return "".join(lines)
    return table + ("\n" if table and not table.endswith("\n") else "") + entry + "\n"


def install():
    sh = registered(SCRIPT_DIR)
    src = Path(__file__).with_name("witness.py").read_bytes()
    release = DEST / "releases" / hashlib.sha256(src).hexdigest() / "witness.py"
    sh.atomic(release, src, immutable=True)
    cmd = shlex.join([sys.executable, str(release), "scheduled"])
    log = shlex.quote(str(DEST / "cron.log"))
    # Cron treats unescaped percent characters as input and must never prompt the shell.
    if "%" in cmd + log or "\n" in cmd + log:
        raise ValueError("unsupported cron path")
    entry = "2,17,32,47 * * * * " + cmd + " >> " + log + " 2>&1 " + TAG
    table = current_table()
    updated = desired(table, entry)
    if updated != table:
        if current_table() != table:
            raise RuntimeError("crontab changed during installation")
        subprocess.run(
            ["/usr/bin/crontab", "-"], input=updated, text=True, check=True, timeout=15
        )
    if current_table() != updated:
        raise RuntimeError("unable to verify installed entry")
    print(entry)


if __name__ == "__main__":
    install()
