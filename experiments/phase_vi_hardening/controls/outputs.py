"""Publish immutable analytical reports, keeping populated portfolio details private."""

import json
import os
import stat
from pathlib import Path

from experiments.phase_vi.shadow.market import atomic

PRIVATE_ROOT = Path.home() / "Documents/equity/.research-data-private"


def aggregate(report):
    """Explicit field allowlist for portable coverage reports."""
    return dict(
        version=report["version"],
        registration_sha256=report["registration_sha256"],
        source_mode=report["source_mode"],
        cutoff=report["cutoff"],
        source_events=report["source_prefix"]["rows"],
        due_closes=report["decision_date_coverage"]["expected_due_source_closes"],
        missing_due_close_count=len(
            report["decision_date_coverage"]["missing_due_source_closes"]
        ),
        assessed_closes=sum(report["signal_date_status"].values()),
        eligible_signals=report["signal_date_status"].get("eligible", 0),
        completed_portfolio_intervals=len(
            report["funded_d_minus_c_attribution"]["daily"]
        ),
        horizons=[
            dict(horizon=r["horizon"], counts=r["status_counts"])
            for r in report["paired_summaries"]
        ],
    )


def deliver(report, db_path, directory=None, summary_only=False):
    prospective = report["source_mode"] == "prospective"
    portable = summary_only or (prospective and directory is None)
    public = aggregate(report) if portable else report
    raw = (
        json.dumps(public, sort_keys=True, indent=2, allow_nan=False) + "\n"
    ).encode()
    if directory is None:
        print(raw.decode(), end="")
        return

    dest = Path(directory).expanduser().resolve()
    if dest.is_relative_to(Path(db_path).resolve().parent):
        raise ValueError("Choose a report directory outside the source ledger")
    if prospective and not portable:
        # Compare to the intended physical directory before creating any output.
        base = PRIVATE_ROOT.expanduser()
        if base.is_symlink() or not dest.is_relative_to(base.resolve()):
            raise ValueError(
                "Detailed prospective controls require the private research directory; use --aggregate for a portable export"
            )
        base.mkdir(mode=0o700, parents=True, exist_ok=True)
        info = base.stat()
        if (
            not stat.S_ISDIR(info.st_mode)
            or info.st_uid != os.getuid()
            or info.st_mode & 0o077
        ):
            raise ValueError(
                "The private research root requires owner-only directory permissions"
            )
    name = "controls-summary.json" if portable else "controls.json"
    target = dest / name
    dest.mkdir(mode=0o700, parents=True, exist_ok=True)
    if target.is_symlink() or (target.exists() and not target.is_file()):
        raise ValueError("Unsafe analytical report destination")
    # Content is published with a no-replace hard link; conflicting retries cannot overwrite a prior result.
    atomic(target, raw)
    if target.is_symlink() or target.read_bytes() != raw:
        raise ValueError("Conflicting sealed report; choose a new output directory")
