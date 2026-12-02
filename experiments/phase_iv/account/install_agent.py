"""Install a dedicated, daily user-domain research collector with an immutable local code release."""

import argparse
import hashlib
import os
import plistlib
import subprocess
import sys
from pathlib import Path

from capture import DEFAULT, atomic_write, safe_root

LABEL = "org.equity.research.local-account-evidence-v1"
FILES = ("capture.py", "measurement.py", "sources.py")


def install(state, runtime):
    state = safe_root(state)
    if not (state / "performance.sqlite3").is_file():
        raise ValueError("initialize the captured baseline before installation")
    content = {name: Path(__file__).with_name(name).read_bytes() for name in FILES}
    version = hashlib.sha256(
        b"".join(k.encode() + b"\0" + v for k, v in content.items())
    ).hexdigest()
    release = state / "releases" / version
    release.mkdir(parents=True, exist_ok=True)
    for name, raw in content.items():
        p = release / name
        if p.exists() and p.read_bytes() != raw:
            raise ValueError("release content changed")
        if not p.exists():
            atomic_write(p, raw)
    logs = state / "logs"
    logs.mkdir(exist_ok=True)
    conf = {
        "Label": LABEL,
        "ProgramArguments": [
            str(Path(sys.executable).resolve()),
            str(release / "capture.py"),
            "--state",
            str(state),
            "--runtime",
            str(runtime.resolve()),
        ],
        "StartCalendarInterval": {"Hour": 21, "Minute": 25},
        "RunAtLoad": True,
        "ProcessType": "Background",
        "EnvironmentVariables": {
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONUNBUFFERED": "1",
        },
        "WorkingDirectory": str(state),
        "StandardOutPath": str(logs / "capture.out"),
        "StandardErrorPath": str(logs / "capture.err"),
    }
    folder = Path.home() / "Library/LaunchAgents"
    folder.mkdir(exist_ok=True)
    path = folder / (LABEL + ".plist")
    raw = plistlib.dumps(conf)
    domain = f"gui/{os.getuid()}"
    loaded = (
        subprocess.run(
            ["launchctl", "print", domain + "/" + LABEL],
            capture_output=True,
            check=False,
        ).returncode
        == 0
    )
    if not path.is_file() or path.read_bytes() != raw:
        if loaded:
            subprocess.run(["launchctl", "bootout", domain + "/" + LABEL], check=True)
        atomic_write(path, raw)
        loaded = False
    if not loaded:
        subprocess.run(["launchctl", "bootstrap", domain, str(path)], check=True)
    print("Account evidence LaunchAgent is registered in the user domain.")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--state", type=Path, default=DEFAULT)
    p.add_argument("--runtime", type=Path, default=Path.home() / "LocalRuntime/equity")
    args = p.parse_args()
    install(args.state, args.runtime)
