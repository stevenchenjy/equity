"""Capture the real post-close screen, and inspect instruments for its first two ranked names."""

import json
from datetime import datetime
from experiments.market_wide.common import CACHE, OUT, write_json
from experiments.market_wide.runtime import directory, NY, rank, normalize, snapshots
from experiments.operational_integration.broker.transport import CodexMCP
from experiments.operational_integration.broker.adapter import Reader
from experiments.investment_intelligence.instruments.market import collect


def main():
    path = OUT / "current_screen.json"
    if path.exists():
        record = json.loads(path.read_text())
    else:
        seed = json.loads((CACHE / "seed.json").read_text())
        names, h = directory()
        issues = {}
        day = datetime.now(NY).date()
        with CodexMCP() as c:
            snap, hs, n = snapshots(
                Reader(c, provenance="authenticated_mcp"), sorted(names), issues
            )
        clean = normalize(snap, seed["symbols"], seed["day"], day, False, {})
        count, queue, rv = rank(clean)
        record = dict(
            date=str(day),
            received=datetime.now(NY).isoformat(),
            directory=len(names),
            received_rows=len(snap),
            same_day=len(clean),
            eligible=count,
            seed_size=len(seed["symbols"]),
            issues=issues,
            request_count=n,
            hashes=hs,
            directory_hash=h,
            stage_two=queue,
            top_rvol=rv[:10],
            ionq=next(
                (
                    dict(rank=i, **q)
                    for i, q in enumerate(rv, 1)
                    if q["symbol"] == "IONQ"
                ),
                None,
            ),
        )
        write_json(path, record)
    if not (CACHE / "advanced.json").exists():
        names = [x["symbol"] for x in record["top_rvol"][:2]]
        if not names:
            raise ValueError("empty real screen")
        with CodexMCP() as c:
            evidence = collect(c, names)
        write_json(CACHE / "advanced.json", evidence)
        write_json(
            OUT / "current_instruments.json",
            {
                k: evidence[k]
                for k in (
                    "assets",
                    "options",
                    "margins",
                    "issues",
                    "completed_at",
                    "session",
                    "request_telemetry",
                )
            },
        )
    print(
        record["date"],
        record["directory"],
        record["eligible"],
        [x["symbol"] for x in record["top_rvol"][:5]],
        flush=True,
    )


if __name__ == "__main__":
    main()
