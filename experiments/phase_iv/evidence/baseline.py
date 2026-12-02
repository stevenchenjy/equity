"""Catalogue the immutable Phase I–III research vintage and all prior candidate registries."""

import csv
import gzip
import hashlib
import io
import json
from pathlib import Path
import subprocess

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
BASE = "cde8f56a823378f01d71e033380bf43aeff32dd3"
EXP = ROOT / "experiments"
SCOPE = ["experiments/multi_strategy", "experiments/phase_ii", "experiments/phase_iii"]


def write(name, records):
    with (HERE / name).open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(records[0]), lineterminator="\n")
        w.writeheader()
        w.writerows(records)


def inventory():
    raw = subprocess.check_output(
        ["git", "ls-tree", "-r", "-z", BASE, "--", *SCOPE], cwd=ROOT
    )
    rows = []
    for entry in raw.split(b"\0"):
        if not entry:
            continue
        metadata, name = entry.decode().split("\t", 1)
        blob = metadata.split()[-1]
        data = (ROOT / name).read_bytes()
        if (
            hashlib.sha1(b"blob " + str(len(data)).encode() + b"\0" + data).hexdigest()
            != blob
        ):
            raise ValueError("Prior research output changed: " + name)
        category = "prior artifact"
        if name.endswith((".csv", ".csv.gz")):
            text = gzip.decompress(data) if name.endswith(".gz") else data
            reader = csv.reader(io.StringIO(text.decode("utf-8-sig")))
            header = next(reader, [])
            rows_n = sum(1 for _ in reader)
        else:
            rows_n = None
            header = []
        if "/data/" in name or "/inputs/" in name:
            category = "previously sourced historical data"
        elif "/results/" in name or "/drivers/" in name:
            category = "previously examined analysis or results"
        elif name.endswith(".py"):
            category = "implementation or test"
        elif name.endswith(".md"):
            category = "previous research or reproduction guidance"
        if "/forward/" in name:
            category = (
                "registered forward specification, implementation or inception receipt"
            )
        rows.append(
            dict(
                parent_path=name,
                git_blob=blob,
                sha256=hashlib.sha256(data).hexdigest(),
                category=category,
                table_rows=rows_n,
                table_columns="|".join(header),
            )
        )
    return rows


def strategies():
    phase1 = json.loads((EXP / "multi_strategy/protocol.json").read_text())[
        "candidates"
    ]
    phase2 = json.loads((EXP / "phase_ii/grid.json").read_text())
    phase3 = EXP / "phase_iii"
    rows = []

    def add(source, key, family, cls, rationale, link):
        rows.append(
            dict(
                origin=source,
                identifier=key,
                role_or_family=family,
                evidence_for_independent_alpha=cls,
                assessment=rationale,
                source_path=link,
            )
        )

    for source, variants, path in [
        ("I", phase1.items(), "multi_strategy/protocol.json"),
        ("II", [(s["id"], s) for s in phase2], "phase_ii/grid.json"),
    ]:
        for key, params in variants:
            role = params.get("family", params.get("kind", "historical scan"))
            add(
                source,
                key,
                role,
                "inconclusive",
                "Historical grid or passive comparator; no independently established alpha at this specification.",
                path,
            )
    rejected = {
        "bank_pairs",
        "event_spread",
        "stock_deterioration_spread",
        "stock_filing_long",
        "stock_filing_spread",
    }
    with (phase3 / "hypotheses.csv").open() as f:
        for r in csv.DictReader(f):
            key = r["id"]
            cls = "rejected" if key in rejected else "inconclusive"
            if key in {"nasdaq_shadow", "stock_distribution_yield"}:
                cls = "promising"
            add(
                "III family",
                key,
                r["family"],
                cls,
                r["study_status"]
                + ". See Phase IV synthesis for evidence gained since the original study.",
                "phase_iii/" + r["specification"],
            )
    with (phase3 / "results/observed_2026/leaderboard.csv").open() as f:
        for r in csv.DictReader(f):
            key = r["strategy"]
            cls = "inconclusive"
            if r["classification"] == "Rejected based on evidence":
                cls = "rejected"
            if key in {"n126_scaled", "stock_distribution_yield"}:
                cls = "promising"
            add(
                "III common-date account",
                key,
                r["role"],
                cls,
                r["classification"]
                + " (Phase III). "
                + (
                    "Benchmark role retained."
                    if r["classification"] == "Retain as benchmark"
                    else "Observed history."
                ),
                "phase_iii/results/observed_2026/leaderboard.csv",
            )
    return rows


if __name__ == "__main__":
    write("previous_evidence.csv", inventory())
    write("historical_registry.csv", strategies())
