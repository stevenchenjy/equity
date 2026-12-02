"""Generate the public proof from a synthetic ledger in a temporary directory."""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.phase_vi.shadow import journal
from experiments.phase_vi.shadow.common import ANCHOR, clock, digest, next_session
from experiments.phase_vi.shadow.demo import make_packet

from .study import analyze


def make_fixture(home, count=30, late_index=23, thin_index=4):
    home.mkdir(parents=True, exist_ok=True)
    db, _ = journal.start(home, clock(ANCHOR, 12).isoformat(), "synthetic", "04d84957")
    d = ANCHOR
    dates = []
    try:
        for i in range(count):
            p = make_packet(d, timely=i != late_index)
            if i == thin_index:
                p["market"]["TQQQ"]["volume"] = 10000
                p["market"]["TQQQ"]["sha256"] = digest(
                    [p["market"]["TQQQ"]["sha256"], "fixture capacity 1"]
                )
            journal.take(db, "close/" + str(d), p)
            dates.append(d)
            d = next_session(d)
    finally:
        db.close()
    return dates


def fixture():
    with TemporaryDirectory() as tmp:
        home = Path(tmp)
        days = make_fixture(home)
        end = clock(days[-1], 19)
        x = analyze(home / "ledger.sqlite3", end)
        seen = [
            r for r in x["pairs"] if r["status"] == "observed" and r["horizon"] == 1
        ]
        thin = [
            r
            for r in seen
            if abs(r["pairs"]["whole_units"]["geared"]["entry"]["filled_units"]) == 1.0
        ]
        return dict(
            source_mode=x["source_mode"],
            cutoff=x["cutoff"],
            source_prefix=x["source_prefix"],
            note="Deterministic fictional prices. Deliberate fourth-session one-share TQQQ capacity and twenty-third-session late collection.",
            signal_date_status=x["signal_date_status"],
            paired_summaries=x["paired_summaries"],
            first_completed=seen[0],
            capacity_example=thin[0] if thin else None,
            funded_d_minus_c=x["funded_d_minus_c_attribution"]["cumulative"],
            registered_control_sha256=x["registration_sha256"],
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    raw = json.dumps(fixture(), sort_keys=True, indent=2, allow_nan=False) + "\n"
    if args.output:
        args.output.write_text(raw)
    else:
        print(raw, end="")
