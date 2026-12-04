"""Offline execution of all stock studies from the pinned source vintages."""

import subprocess
import sys
from pathlib import Path

if __name__ == "__main__":
    for script in [
        "study.py",
        "previous.py",
        "validation.py",
        "instruments.py",
        "multiplicity.py",
        "robustness.py",
        "deliver.py",
    ]:
        subprocess.run(
            [sys.executable, str(Path(__file__).with_name(script))], check=True
        )
    from market import HERE, OUT, digest
    import json

    expected = json.loads((HERE / "result_hashes.json").read_text())
    actual = {p.name: digest(p) for p in OUT.glob("*.csv*")}
    if actual != expected:
        raise ValueError(
            "Generated result tables differ from the locked reference hashes"
        )
    print(f"{len(actual)} result hashes verified")
