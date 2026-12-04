"""Measure the full archive, security turnover and sector context independently of fills."""

import json, subprocess
import pandas as pd
from collections import defaultdict
from common import CACHE, OUT, EXCHANGES, ordinary, write_json
from history import number
from signals_wide import dump


def main():
    cov = pd.read_csv(OUT / "coverage.csv")
    seen = {}
    recent = set()
    join = leave = 0
    names = set()
    contexts = []
    rosters = []
    batch = subprocess.Popen(
        ["git", "--git-dir", str(CACHE / "symbols.git"), "cat-file", "--batch"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
    )
    for row in cov.itertuples():
        if row.anchors < 3 or row.exchanges != 3:
            continue
        universe = {}
        returns = defaultdict(list)
        excluded = 0
        for ex in EXCHANGES:
            batch.stdin.write(f"{row.commit}:{ex}/{ex}_full_tickers.json\n".encode())
            batch.stdin.flush()
            header = batch.stdout.readline().split()
            raw = batch.stdout.read(int(header[-1]))
            batch.stdout.read(1)
            for x in json.loads(raw):
                s = x["symbol"].strip()
                n = x.get("name") or ""
                if not ordinary(s, n):
                    excluded += 1
                    continue
                universe[s] = n
                v = number(x.get("pctchange"))
                if -100 < v < 1000:
                    returns[x.get("sector") or "Unknown"].append(v / 100)
        roster = set(universe)
        joins = roster - recent if recent else set()
        leaves = recent - roster
        join += len(joins)
        leave += len(leaves)
        for s, n in universe.items():
            names.add((s, n))
            seen.setdefault(s, [row.day, row.day])
            seen[s][1] = row.day
        contexts.extend(
            dict(
                published_day=row.day,
                price_day=row.price_day,
                sector=group,
                reported=len(rr),
                mean_return=sum(rr) / len(rr),
            )
            for group, rr in returns.items()
        )
        rosters.append(
            dict(
                day=row.day,
                ordinary=len(roster),
                excluded_rows=excluded,
                additions=len(joins),
                removals=len(leaves),
            )
        )
        recent = roster
    batch.stdin.close()
    batch.wait()
    dump(pd.DataFrame(contexts), "sector_context.csv.gz")
    dump(pd.DataFrame(rosters), "listing_turnover.csv")
    write_json(
        OUT / "universe_totals.json",
        dict(
            unique_tickers=len(seen),
            ticker_name_pairs=len(names),
            observed_entries=join,
            observed_removals=leave,
            no_longer_in_last_snapshot=len(set(seen) - recent),
            latest=len(recent),
            periods=len(rosters),
        ),
    )


if __name__ == "__main__":
    main()
