"""Compare private starting witnesses and the complete frozen Git trees."""

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess

from experiments.phase_v.registry.engine import inspect_db
from experiments.phase_vi.evidence import baseline, isolation
from experiments.phase_vi.shadow.common import HOME
from .audit import BASE, REPO


def git(*args):
    return subprocess.check_output(["git", *args], cwd=REPO, text=True).strip()


def frozen_trees():
    trees = {}
    for phase in [*baseline.PHASES, "phase_vi"]:
        path = "experiments/" + phase
        expected = git("rev-parse", BASE + ":" + path)
        committed = git("rev-parse", "HEAD:" + path)
        edits = git("status", "--porcelain", "--untracked-files=all", "--", path)
        if expected != committed or edits:
            raise ValueError("Inherited research tree differs: " + phase)
        trees[phase] = expected
    return trees


def registered_prefix(prior):
    db = inspect_db(HOME)
    try:
        db.execute("BEGIN")
        registration = db.execute(
            "SELECT body FROM ledger WHERE kind='registration' ORDER BY seq LIMIT 1"
        ).fetchone()
        head = db.execute(
            "SELECT 1 FROM ledger WHERE seq=? AND hash=?",
            (prior["health"]["verified_events"], prior["health"]["head"]),
        ).fetchone()
        return bool(
            registration and json.loads(registration[0]) == prior["registration"]
        ), bool(head)
    finally:
        db.close()


def boundary(production, services, phase_vi):
    continuity = baseline.continuity(
        json.loads(services.read_bytes()), baseline.services()
    )
    prod = isolation.compare(json.loads(production.read_bytes()), isolation.snap())
    registration, head = registered_prefix(json.loads(phase_vi.read_bytes()))
    checks = [v for v in prod.values() if isinstance(v, bool)]
    if not all([*checks, *continuity.values(), registration, head]):
        raise ValueError("Isolation or custody comparison failed")
    return {
        "as_of_utc": datetime.now(timezone.utc).isoformat(),
        "production": prod,
        "prior_collectors": continuity,
        "initial_phase_vi_registration_identical": registration,
        "initial_phase_vi_head_on_current_chain": head,
        "all_phase_i_to_vi_trees": frozen_trees(),
        "frozen_base": BASE,
        "scope": "Existing recorded holdings and execution inputs, scheduler definitions, loaded roles, inherited source, and sealed research prefix. No assertion about external brokerage activity.",
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    for name in ("production", "services", "phase-vi"):
        parser.add_argument("--before-" + name, type=Path, required=True)
    args = parser.parse_args()
    result = boundary(
        args.before_production, args.before_services, args.before_phase_vi
    )
    print(json.dumps(result, sort_keys=True, indent=2))
