"""Recompute each deterministic historical artifact against its registered digest."""

import hashlib
import json
import tempfile
from pathlib import Path
from analysis import run, HERE
from deal_replay import run as deals
from products import run as products
from short_controls import run as shorts


def check():
    expected = json.loads((HERE / "historical_hashes.json").read_text())
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        for fn in (run, deals, products, shorts):
            fn(root)
        actual = {
            p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in root.iterdir()
        }
        delta = sorted(
            k for k in set(expected) | set(actual) if expected.get(k) != actual.get(k)
        )
        if delta:
            raise ValueError("Historical outputs differ: " + ", ".join(delta))
        if (root / "forward_model.json").read_bytes() != (
            HERE / "model.json"
        ).read_bytes():
            raise ValueError("installed model differs from replay")
        print(
            f"Reproduced {len(actual)} historical files and the registered forward model."
        )


if __name__ == "__main__":
    check()
