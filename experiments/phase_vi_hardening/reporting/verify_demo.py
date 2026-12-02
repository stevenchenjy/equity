"""Reconstruct the already published Phase VI 24-session demonstration and verify every fill."""

from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
import json
from experiments.phase_vi.shadow.common import ROOT, stamp
from .evidence import evidence
from .fixtures import make
from .lineage import resolve


def verify_demo():
    original = json.loads((ROOT / "results/shadow_demo.json").read_bytes())
    with TemporaryDirectory() as tmp:
        home = Path(tmp)
        make(home, "original")
        snap = evidence(home, stamp("2027-02-01T00:00:00Z"), fixture=True)
    trail = snap["trail"]
    rows = resolve(trail, trail["fill"])
    counts = Counter(f["book"] for f in rows)
    if (
        snap["head"] != original["replay"]["head"]
        or snap["events"] != original["replay"]["verified_events"]
        or len(rows) != original["simulated_fills"]
        or any(not f["resolved"] for f in rows)
        or any(
            counts[b] != v["simulated_fills"] for b, v in original["portfolios"].items()
        )
    ):
        raise ValueError(
            "original demonstration digest, fill count, or lineage differs"
        )
    return dict(
        evidence="reconstructed frozen synthetic demonstration",
        original_journal_head=snap["head"],
        verified_events=snap["events"],
        full_sessions=original["sessions"],
        fills=len(rows),
        fully_resolved=sum(f["resolved"] for f in rows),
        by_book=dict(sorted(counts.items())),
        by_engine=dict(sorted(Counter(f["engine"] for f in rows).items())),
        by_method=dict(sorted(Counter(f["method"] for f in rows).items())),
        fill_quotes_verified=sum(f["fill_quote_verified"] for f in rows),
        decision_source_references_verified=sum(
            ref["verified"] for f in rows for ref in f["decision_sources"]
        ),
        by_decision_source_role=dict(
            sorted(
                Counter(
                    ref["role"] for f in rows for ref in f["decision_sources"]
                ).items()
            )
        ),
        with_native_source_instruction=sum(
            bool(f["source_instruction_id"]) for f in rows
        ),
        with_registry_decision=sum(
            bool(f["source_registry_decision_id"]) for f in rows
        ),
    )


if __name__ == "__main__":
    print(json.dumps(verify_demo(), indent=2, sort_keys=True))
