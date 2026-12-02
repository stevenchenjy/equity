"""Replay public hardening outputs offline and execute all hardening contracts."""

from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
PKG = "experiments.phase_vi_hardening."


def run(*args):
    return subprocess.run(
        [sys.executable, "-B", "-m", *map(str, args)],
        cwd=REPO,
        check=True,
        capture_output=True,
    ).stdout


def repeated_period_reports(directory):
    """Run each public CLI twice from independent synthetic journals and output trees."""
    cases = {
        "monthly": (
            ["--period", "2026-12"],
            "closed",
            "2027-01-01T04:59:59.999999+00:00",
        ),
        "checkpoint": (
            ["--session", "20"],
            "sealed_checkpoint",
            "2026-12-31T23:05:00+00:00",
        ),
    }
    summaries = {}
    for frequency, (period, status, cutoff) in cases.items():
        runs = []
        for attempt in (1, 2):
            dest = directory / f"{frequency}-{attempt}"
            run(
                PKG + "reporting.report",
                frequency,
                "--fixture",
                "original",
                "--as-of",
                "2027-01-08T20:00:00-05:00",
                *period,
                "--out",
                dest,
            )
            runs.append(
                {
                    name: (dest / name).read_bytes()
                    for name in ("report.json", "report.md")
                }
            )
        if runs[0] != runs[1]:
            raise ValueError(f"{frequency} reports differ between independent replays")
        report = json.loads(runs[0]["report.json"])
        md = runs[0]["report.md"].decode("utf-8")
        fills = report["simulated_fills"]
        expected = {"A": 1, "B": 1, "C": 6, "D": 5, "E": 3}
        refs = [ref for fill in fills for ref in fill["decision_sources"]]
        if not (
            report["frequency"] == frequency
            and report["evidence_class"] == "synthetic"
            and report["period_status"] == status
            and report["effective_cutoff"] == cutoff
            and report["sample"]["return_intervals"] == 20
            and report["sealed_prefix"]["event_count"] == 1259
            and Counter(f["book"] for f in fills) == expected
            and report["unresolved_fills"] == 0
            and all(
                f["resolved"]
                and f["fill_quote_verified"]
                and f["decision_event"]
                and f["order_event"]
                and f["position_event"]
                and f["opportunity_event"]
                for f in fills
            )
            and len(refs) == 17
            and all(ref["verified"] for ref in refs)
            and all(
                len(b["daily"]) == 20 and b["daily"][-1]["day"] == "2026-12-31"
                for b in report["books"].values()
            )
        ):
            raise ValueError(
                f"{frequency} report sample, cutoff, or fill lineage differs"
            )
        if not (
            md.startswith(f"# {frequency.capitalize()} shadow portfolio report")
            and cutoff in md
            and "20 completed return intervals" in md
            and "Simulated fills 16." in md
            and all(f["fill_id"][:12] in md for f in fills)
        ):
            raise ValueError(f"{frequency} Markdown lacks a verified reporting field")
        if frequency == "checkpoint":
            sealed = report["sealed_checkpoint"]
            if not (
                report["checkpoint_status"] == "sealed"
                and sealed["sealed_at"] == cutoff
                and sealed["payload"]["sessions"] == 20
                and len(sealed["payload"]["comparisons"]) == 4
                and all(
                    r["status"] == "descriptive" and r["p"] is None
                    for r in sealed["payload"]["comparisons"]
                )
                and "Registered checkpoint 20 is **sealed**." in md
            ):
                raise ValueError(
                    "reached checkpoint does not reproduce the original descriptive seal"
                )
        summaries[frequency] = dict(
            independent_runs=len(runs),
            effective_cutoff=cutoff,
            sessions=20,
            resolved_fills=len(fills),
            verified_decision_source_references=len(refs),
            files_sha256={
                name: sha256(raw).hexdigest() for name, raw in runs[0].items()
            },
        )
    return summaries


def verify():
    files = {}

    def compare(name, raw):
        if raw != (HERE / name).read_bytes():
            raise ValueError("deterministic output differs: " + name)
        files[name] = sha256(raw).hexdigest()

    compare("controls/results/synthetic.json", run(PKG + "controls.fixture"))
    compare("broker/fixture_results.json", run(PKG + "broker.fixtures"))
    compare("reporting/evidence/original_demo.json", run(PKG + "reporting.verify_demo"))
    with TemporaryDirectory() as tmp:
        for kind, at in [
            ("empty", "2026-12-02T20:00:00+00:00"),
            ("normal", "2026-12-05T01:00:00+00:00"),
        ]:
            out = Path(tmp) / kind
            run(
                PKG + "reporting.report",
                "weekly",
                "--fixture",
                kind,
                "--as-of",
                at,
                "--out",
                out,
            )
            for name in ["report.json", "report.md"]:
                compare(
                    "reporting/examples/" + kind + "/" + name, (out / name).read_bytes()
                )
        period_reports = repeated_period_reports(Path(tmp))
    tests = unittest.defaultTestLoader.loadTestsFromNames(
        [
            ".".join(p.relative_to(REPO).with_suffix("").parts)
            for p in sorted(HERE.glob("*/test_*.py"))
        ]
    )
    result = unittest.TextTestRunner().run(tests)
    if not result.wasSuccessful():
        raise SystemExit(1)
    return {
        "hardening_tests": result.testsRun,
        "skips": len(result.skipped),
        "byte_identical_public_artifacts": len(files),
        "files_sha256": files,
        "byte_identical_independent_period_artifacts": sum(
            len(r["files_sha256"]) for r in period_reports.values()
        ),
        "independent_period_reports": period_reports,
    }


if __name__ == "__main__":
    print(json.dumps(verify(), sort_keys=True, indent=2))
