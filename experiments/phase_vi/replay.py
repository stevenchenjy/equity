"""Recompute every public Phase VI research table in a temporary directory; compare exact bytes."""

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import importlib.metadata

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]


def execute(*args):
    subprocess.run([sys.executable, *map(str, args)], cwd=REPO, check=True)


def verify():
    checked = {}

    def compare(original, generated):
        raw = generated.read_bytes()
        if raw != original.read_bytes():
            raise ValueError("replay mismatch: " + str(original.relative_to(HERE)))
        checked[str(original.relative_to(HERE))] = hashlib.sha256(raw).hexdigest()

    def compare_directory(original, generated):
        if {p.name for p in original.iterdir()} != {
            p.name for p in generated.iterdir()
        }:
            raise ValueError("replay output membership differs: " + str(original))
        for p in sorted(original.iterdir()):
            compare(p, generated / p.name)

    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        execute(
            "-m",
            "experiments.phase_vi.engines.examples",
            "--out",
            root / "decisions.json",
        )
        compare(HERE / "engines/synthetic_decisions.json", root / "decisions.json")
        execute(
            "-m", "experiments.phase_vi.execution.study", "--out", root / "execution"
        )
        compare_directory(HERE / "execution/results", root / "execution")
        execute(HERE / "risk/verify.py", "--receipt", root / "risk.json")
        compare(HERE / "risk/replay.json", root / "risk.json")
        checked.update(
            {
                "risk/results/" + n: v
                for n, v in json.loads((root / "risk.json").read_bytes())[
                    "sha256"
                ].items()
            }
        )
        execute("-m", "experiments.phase_vi.shadow.demo", "--out", root / "funded")
        compare_directory(HERE / "results", root / "funded")
    return dict(
        artifact_count=len(checked),
        sha256=dict(sorted(checked.items())),
        environment={
            "python": sys.version.split()[0],
            **{p: importlib.metadata.version(p) for p in ("numpy", "pandas", "scipy")},
        },
        procedure="fresh temporary output; deterministic public research artifacts byte-for-byte; operational timestamps separate",
    )


def tests():
    import unittest
    sys.path.insert(0,str(REPO))

    paths = sorted(HERE.glob("*/test_*.py"))
    suite = unittest.defaultTestLoader.loadTestsFromNames(
        [".".join(p.relative_to(REPO).with_suffix("").parts) for p in paths]
    )
    r = unittest.TextTestRunner(verbosity=1).run(suite)
    if not r.wasSuccessful():
        raise SystemExit(1)
    return dict(
        run=r.testsRun, passed=r.testsRun - len(r.skipped), skipped=len(r.skipped)
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--tests", action="store_true")
    p.add_argument("--receipt", type=Path)
    args = p.parse_args()
    result = tests() if args.tests else verify()
    output = json.dumps(result, sort_keys=True, indent=2) + "\n"
    if args.receipt:
        args.receipt.write_text(output)
    else:
        print(output, end="")
