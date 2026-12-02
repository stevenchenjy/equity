"""Install this research collector as its own per-user macOS job."""

import hashlib
import os
import plistlib
import subprocess
import sys
from pathlib import Path
from engine import HOME, canonical
from evaluate import atomic

LABEL = "local.equity.research.decision-evaluation-v1"
FILES = (
    "engine.py",
    "capture.py",
    "evaluate.py",
    "run.py",
    "sectors.json",
    "sector_baskets.json",
    "sector_sources.json",
    "protocol.json",
)


def install():
    os.umask(0o077)
    base = Path(__file__).resolve().parent
    inputs = {name: (base / name).read_bytes() for name in FILES}
    release_id = hashlib.sha256(
        canonical(
            {n: hashlib.sha256(b).hexdigest() for n, b in inputs.items()}
        ).encode()
    ).hexdigest()
    release = HOME / "releases" / release_id
    for n, b in inputs.items():
        dest = release / n
        atomic(dest, b)
        if dest.read_bytes() != b:
            raise ValueError("existing release differs")
    args = [sys.executable, str(release / "run.py"), "collect"]
    job = dict(
        Label=LABEL,
        ProgramArguments=args,
        RunAtLoad=True,
        StartInterval=900,
        StandardOutPath=str(HOME / "collector.log"),
        StandardErrorPath=str(HOME / "errors.log"),
        ProcessType="Background",
    )
    plist = Path.home() / "Library/LaunchAgents" / (LABEL + ".plist")
    new = plistlib.dumps(job)
    domain = "gui/" + str(os.getuid())
    active = (
        subprocess.run(
            ["/bin/launchctl", "print", domain + "/" + LABEL], capture_output=True
        ).returncode
        == 0
    )
    if plist.exists() and plist.read_bytes() != new:
        old = plistlib.loads(plist.read_bytes())
        if old.get("Label") != LABEL or not str(
            old.get("ProgramArguments", ["", ""])[1]
        ).startswith(str(HOME / "releases") + "/"):
            raise ValueError("unexpected service ownership")
        if active:
            subprocess.run(
                ["/bin/launchctl", "bootout", domain + "/" + LABEL], check=True
            )
            active = False
        tmp = plist.with_suffix(".tmp")
        tmp.write_bytes(new)
        tmp.replace(plist)
    else:
        atomic(plist, new)
    if not active:
        subprocess.run(["/bin/launchctl", "bootstrap", domain, str(plist)], check=True)
    print(release_id)


if __name__ == "__main__":
    install()
