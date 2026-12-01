"""Place frozen quote-proof subprocess scratch on the retained archive's filesystem."""
from __future__ import annotations

import os
import stat
import tempfile
from pathlib import Path

ARCHIVES = Path("03_source_data/equity_research/swing_candidate_quotes.local/input_history")
SCRATCH = Path("03_source_data/equity_research/swing_replay_scratch.local")


def configure(root: Path, environment=None) -> None:
    """Set TMPDIR at a worker boundary for the unchanged registered child interpreter."""
    environment = os.environ if environment is None else environment
    root = root.resolve()
    archives = root / ARCHIVES
    if not archives.is_dir():
        return  # No archived original quotes to reconstruct.
    device = archives.stat().st_dev
    temporary = Path(environment.get("TMPDIR") or tempfile.gettempdir())
    if temporary.is_dir() and temporary.stat().st_dev == device and os.access(temporary, os.W_OK | os.X_OK):
        return
    scratch = root / SCRATCH
    if scratch.resolve() != scratch:
        raise ValueError("swing_replay_scratch_path_unverified")
    scratch.mkdir(mode=0o700, exist_ok=True)
    info = scratch.stat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_dev != device or info.st_uid != os.geteuid()
            or stat.S_IMODE(info.st_mode) != 0o700):
        raise ValueError("swing_replay_scratch_permissions_or_device_unverified")
    environment["TMPDIR"] = str(scratch)


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Print the temporary directory for a direct frozen-study command.")
    parser.add_argument("--root", required=True, type=Path)
    args = parser.parse_args()
    configure(args.root)
    print(os.environ.get("TMPDIR") or tempfile.gettempdir())
