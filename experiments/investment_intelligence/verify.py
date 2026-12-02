"""Run offline integration tests and reproduce the sealed example from new private stores."""

from contextlib import closing
from datetime import timedelta
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from experiments.operational_integration.operations import worker
from . import journal, publisher
from .test_publisher import fixture

HERE = Path(__file__).resolve().parent


def replay():
    counts, files = {}, {}
    with TemporaryDirectory() as tmp:
        home = Path(tmp).resolve()
        with closing(worker.open_store(home)) as db:
            start = journal.stamp("2026-12-03T15:05:00Z")
            for index, status in enumerate(("defer", "defer", "reject")):
                now = start + timedelta(minutes=30 * index)
                publisher.scheduled(
                    db,
                    home,
                    now,
                    {"status": status},
                    collector=fixture,
                    clock=lambda: now + timedelta(seconds=3),
                )
            counts = publisher.audit(db, home)
        for path in sorted((home / "reports").rglob("*")):
            if path.is_file():
                files[path.relative_to(home / "reports").as_posix()] = sha256(
                    path.read_bytes()
                ).hexdigest()
    return {"counts": counts, "public_example_files": files}


def run():
    root = HERE.parents[1]
    modules = [
        ".".join(path.relative_to(root).with_suffix("").parts)
        for path in sorted(HERE.rglob("test_*.py"))
    ]
    result = unittest.TextTestRunner().run(
        unittest.defaultTestLoader.loadTestsFromNames(modules)
    )
    if not result.wasSuccessful() or result.skipped:
        raise SystemExit(1)
    first = replay()
    if first != replay():
        raise ValueError("isolated example replay differs")
    return {
        "tests": result.testsRun,
        "skips": 0,
        "failures": 0,
        "test_modules": modules,
        "separate_register": journal.REGISTRATION_SHA,
        "deterministic_replay": first,
    }


if __name__ == "__main__":
    print(json.dumps(run(), indent=2, sort_keys=True))
