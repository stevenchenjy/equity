"""Compute contiguous account performance from observed NAVs and documented funding."""

from itertools import groupby
from math import prod

from experiments.phase_iv.account.measurement import instant, interval_result


def windows(observations, intervals, flows, coverage, benchmark):
    nav = {(r["account"], r["at"]): r for r in observations}
    rows = []
    for account, items in groupby(
        sorted(intervals, key=lambda r: (r["account"], instant(r["start"]))),
        key=lambda r: r["account"],
    ):
        batch = list(items)
        for family, valid in (
            ("flow_covered", lambda r: r["status"] == "measured"),
            ("exact_twr", lambda r: r.get("twr") is not None),
        ):
            groups = []
            for interval in batch:
                if not valid(interval):
                    groups.append([])
                    continue
                if not groups or (
                    groups[-1] and groups[-1][-1]["end"] != interval["start"]
                ):
                    groups.append([])
                groups[-1].append(interval)
            for pieces in filter(None, groups):
                first = nav[account, pieces[0]["start"]]
                last = nav[account, pieces[-1]["end"]]
                row = interval_result(
                    first,
                    last,
                    [f for f in flows if f["account"] == account],
                    [c for c in coverage if c["account"] == account],
                )
                if row["status"] != "measured":
                    continue
                if all(p.get("twr") is not None for p in pieces):
                    linked = prod(1 + p["twr"] for p in pieces) - 1
                    if row.get("twr") is not None and abs(linked - row["twr"]) > 1e-8:
                        raise ValueError("linked and direct TWR do not reconcile")
                    row["twr"] = linked
                # The investor IRR above is recalculated from dated flows across the entire window.
                benchmark(row, first, last)
                row.update(family=family, adjacent_intervals=len(pieces))
                rows.append(row)
    return rows
