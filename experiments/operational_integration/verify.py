"""Offline acceptance tests and byte comparisons for the isolated integration release."""

from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
import unittest

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]


def verify():
    names = [
        ".".join(p.relative_to(REPO).with_suffix("").parts)
        for p in sorted(HERE.rglob("test_*.py"))
    ]
    suite = unittest.defaultTestLoader.loadTestsFromNames(names)
    result = unittest.TextTestRunner().run(suite)
    if not result.wasSuccessful() or result.skipped:
        raise SystemExit(1)
    subprocess.run(
        [
            sys.executable,
            "-B",
            "-m",
            "experiments.operational_integration.strategy.study",
            "--check",
        ],
        cwd=REPO,
        stdout=subprocess.DEVNULL,
        check=True,
    )
    public = sorted((HERE / "strategy/results").glob("*.json"))
    reg = HERE / "strategy/quote_cost_registration.json"
    return {
        "tested": result.testsRun,
        "skipped": len(result.skipped),
        "failures": 0,
        "test_modules": names,
        "deterministic_strategy_artifacts_sha256": {
            p.name: sha256(p.read_bytes()).hexdigest() for p in public
        },
        "separate_cost_registration_sha256": sha256(reg.read_bytes()).hexdigest(),
        "uses_live_account": False,
    }


if __name__ == "__main__":
    print(json.dumps(verify(), sort_keys=True, indent=2))
