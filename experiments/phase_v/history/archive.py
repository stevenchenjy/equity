"""Freeze authorized local evidence outside Git for independent offline replay."""

import argparse
import csv
import gzip
import hashlib
import io
import json
import os
import sqlite3
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT = (
    Path.home() / "Documents/equity/.research-data-private/phase-v-decisions-20261202"
)
RUNTIME = Path.home() / "LocalRuntime/equity"
C = "04_research/company_research/"
M = "03_source_data/equity_research/"
D = "04_data/equity_research/"
E = "07_automation/email_delivery/"
P = "08_reviews/decision_publications.local/generations/"
AX = "06_execution_records/"
PLANS = "05_risk_and_positions/investment_plans.local.json"
SEED = M + "universe_seed.csv"


def digest(b):
    return hashlib.sha256(b).hexdigest()


def canonical(x):
    return digest(
        json.dumps(
            x, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode()
    )


def safe(root):
    os.umask(0o077)
    root = root.expanduser().resolve()
    if root.is_relative_to(HERE.parents[2]) or any(
        (parent / ".git").exists() for parent in [root, *root.parents]
    ):
        raise ValueError("Private archive requires a directory outside Git")
    root.mkdir(parents=True, exist_ok=True)
    root.chmod(0o700)
    return root


class Reader:
    def __init__(self, root):
        self.root = safe(root)
        self.manifest = json.loads((self.root / "sources.json").read_text())

    def raw(self, path):
        sha = self.manifest[path]
        data = gzip.decompress((self.root / "sources" / (sha + ".gz")).read_bytes())
        if digest(data) != sha:
            raise ValueError("Changed source bytes")
        return data

    def obj(self, path):
        return json.loads(self.raw(path))

    def csv(self, path):
        return list(csv.DictReader(io.StringIO(self.raw(path).decode("utf-8-sig"))))

    def paths(self, prefix):
        return sorted(p for p in self.manifest if p.startswith(prefix))


def freeze(runtime, root):
    os.umask(0o077)
    root = safe(root)
    if (root / "sources.json").exists():
        raise ValueError("Vintage already exists. Use the pinned archive.")
    blobs = root / "sources"
    blobs.mkdir(exist_ok=True)
    manifest = {}

    def add(key, raw):
        sha = digest(raw)
        dest = blobs / (sha + ".gz")
        if not dest.exists():
            dest.write_bytes(gzip.compress(raw, compresslevel=2, mtime=0))
        manifest[key] = sha

    files = [
        C + "recommendation_snapshots.local.jsonl",
        C + "recommendation_outcomes.local.csv",
        C + "thesis_dossiers.local.json",
        C + "opportunities.local/store.json",
        C + "opportunities.local/forward_outcomes.json",
        PLANS,
        AX + "manual_executions.local.csv",
        AX + "confirmed_execution_report.csv",
        E + "daily_delivery_ledger.csv",
        M + "sec_filing_artifact_index.json",
    ]
    patterns = [
        C + "opportunities.local/assessments/*.json",
        D + "company_valuation_observations.local/*.json",
        D + "company_valuation_admission_history.local/*.json",
        D + "valuation_input_history.local/*.json",
        E + "sent_decisions.local/*.json",
        P + "*/manifest.json",
        P + "*/capital_decision.local.json",
        M + "earnings_events.local/scans/*.json",
    ]
    for pattern in patterns:
        files.extend(str(f.relative_to(runtime)) for f in runtime.glob(pattern))
    for key in sorted(set(files)):
        add(key, (runtime / key).read_bytes())
    for f in sorted((runtime / (M + "market_discovery.local")).glob("*.json")):
        raw = f.read_bytes()
        d = json.loads(raw).get("payload", {})
        rows = d.get("rows", {})
        if (
            d.get("complete")
            and rows
            and "c" in next(iter(rows.values()))
            and d["session"] <= "2026-12-01"
        ):
            add(str(f.relative_to(runtime)), raw)
    log = subprocess.check_output(
        ["git", "-C", str(runtime), "log", "--format=%H %cI", "--", SEED], text=True
    )
    versions = []
    for line in log.splitlines():
        commit, when = line.split()
        if when[:10] <= "2026-12-01":
            key = "seed/" + commit + ".csv"
            add(
                key,
                subprocess.check_output(
                    ["git", "-C", str(runtime), "show", commit + ":" + SEED]
                ),
            )
            versions.append([when, key])
    add("seed_versions.json", json.dumps(sorted(versions)).encode())
    journal = runtime / (AX + "dashboard_feedback.local/journal.sqlite3")
    with sqlite3.connect(f"file:{journal}?mode=ro", uri=True) as db:
        add(
            "feedback_records.json",
            json.dumps(
                [
                    json.loads(s)
                    for (s,) in db.execute("select body from records order by id")
                ],
                sort_keys=True,
            ).encode(),
        )
    # Inventory archived text reports and raw experiment journals. These do not replace bound decisions.
    inventories = {}
    for key, pat in {
        "sent_text_reports": E + "sent_decisions.local/*.txt",
        "sent_html_reports": E + "sent_decisions.local/*.html",
        "analyst_artifacts": "08_reviews/analyst_followthrough.local/**/*",
        "owner_review_artifacts": "08_reviews/owner_requested.local/**/*",
        "shadow_experiment_ledgers": "08_reviews/*/ledger.jsonl",
        "published_reports": P + "*/daily_decision.md",
    }.items():
        inventories[key] = [
            str(s.relative_to(runtime))
            for s in sorted(runtime.glob(pat))
            if s.is_file()
        ]
    add("artifact_inventory.json", json.dumps(inventories).encode())
    (root / "sources.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n"
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--state", type=Path, default=DEFAULT)
    p.add_argument("--runtime", type=Path, default=RUNTIME)
    args = p.parse_args()
    freeze(args.runtime, args.state)
