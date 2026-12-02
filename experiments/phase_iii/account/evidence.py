"""Pin exactly the private source bytes consumed by the replay and archive coverage."""

import hashlib
import json
import shutil
import tempfile
from pathlib import Path


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify(dest):
    data = json.loads((dest / "sha256.json").read_text())
    for key, value in data.items():
        if digest(dest / key) != value:
            raise ValueError("private pinned source changed")


def pin(runtime, workspace, dest):
    evidence = "06_execution_records/dashboard_feedback.local/chase_statements.json"
    windows = json.loads((runtime / evidence).read_text())["windows"]
    files = [
        (runtime, Path(p), "runtime")
        for p in (
            evidence,
            "06_execution_records/chase_transactions.local.csv",
            "08_reviews/owner_requested.local/premarket-actions-20261109/broker-observation.local.json",
            "03_source_data/equity_research/market_close_history.local.csv",
            "03_source_data/equity_research/tactical_price_history.local.json",
            "08_reviews/momentum_experiment.local/ledger.jsonl",
            "07_automation/email_delivery/daily_delivery_ledger.csv",
            "06_execution_records/manual_executions.local.csv",
            "05_risk_and_positions/performance_observations.local.jsonl",
        )
    ]
    for w in windows:
        for k in ("activity", "observation"):
            path = Path(w[k]["path"])
            if digest(runtime / path) != w[k]["sha256"]:
                raise ValueError("statement hash mismatch")
            files.append((runtime, path, "runtime"))
    for p in (
        runtime / "03_source_data/equity_research/market_coverage_recompositions.local"
    ).glob("*/tactical_price_history.local.json"):
        files.append((runtime, p.relative_to(runtime), "runtime"))
    for p in (
        "chase-refresh-2026-09-24/transactions-last-30-days-after-xbi-sale.csv",
        "chase-refresh-2026-09-24/account-snapshot.json",
        "chase-refresh-2026-09-24/account-snapshot-after-xbi-sale-1514.json",
        "chase-review-2026-09-24-evening/account-snapshot.json",
    ):
        files.append((workspace, Path(p), "workspace"))
    if dest.exists():
        verify(dest)
        data = json.loads((dest / "sha256.json").read_text())
        if set(data) != {(Path(label) / path).as_posix() for _, path, label in files}:
            raise ValueError(
                "private snapshot has a different source inventory; use a new directory"
            )
        return
    temp = Path(tempfile.mkdtemp(dir=dest.parent))
    manifest = {}
    for root, path, label in files:
        out = temp / label / path
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(root / path, out)
        manifest[(Path(label) / path).as_posix()] = digest(out)
    (temp / "sha256.json").write_text(
        json.dumps(manifest, sort_keys=True, indent=2) + "\n"
    )
    temp.rename(dest)
