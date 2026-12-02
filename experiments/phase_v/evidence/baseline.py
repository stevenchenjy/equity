"""Verify exact bytes of the complete four-phase starting vintage."""

from collections import Counter
import hashlib
import json
from pathlib import Path
import subprocess

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
BASE = "3a4395f67d6cf9e9802c8eca913887800e5726b0"
AREAS = ("multi_strategy", "phase_ii", "phase_iii", "phase_iv")


def receipt():
    args = ["git", "ls-tree", "-rz", BASE, "--", *["experiments/" + d for d in AREAS]]
    raw = subprocess.check_output(args, cwd=ROOT)
    counts = Counter()
    for row in raw.split(b"\0"):
        if not row:
            continue
        info, name = row.split(b"\t", 1)
        path = Path(name.decode())
        source = (ROOT / path).read_bytes()
        digest = hashlib.sha1(
            b"blob " + str(len(source)).encode() + b"\0" + source
        ).hexdigest()
        if digest != info.split()[-1].decode():
            raise ValueError("historical input differs: " + str(path))
        counts[path.parts[1]] += 1
    return dict(
        start_commit=BASE,
        git_tree_manifest_sha256=hashlib.sha256(raw).hexdigest(),
        files_per_phase=dict(counts),
        total_files=sum(counts.values()),
        historical_status="all previously seen data are observed",
    )


if __name__ == "__main__":
    print(json.dumps(receipt(), indent=2))
