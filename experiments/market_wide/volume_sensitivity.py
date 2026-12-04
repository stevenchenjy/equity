"""Exact re-ranking for removal of every winning stock and every represented sector."""

import pandas as pd
from types import SimpleNamespace
from common import OUT
from replay import Tape, simulate, START, END
from signals_wide import dump


def run():
    t = Tape()
    f = pd.read_csv(OUT / "features_enriched.csv.gz", parse_dates=["day"])
    f = f[
        (f.day >= pd.Timestamp(START) - pd.Timedelta(days=5))
        & (f.day <= pd.Timestamp(END))
        & (f.rvol_rank <= 10)
        & (f.rvol > 2)
        & (f.move > 0)
    ].sort_values(["day", "rvol_rank"])
    days = {}
    events = {}
    winners = set()
    for day, g in f.groupby("day"):
        candidates = []
        for r in g.itertuples():
            i = t.days.get_loc(day) + 1
            e = t.event(
                SimpleNamespace(
                    rule="relative_volume",
                    day=day,
                    symbol=r.symbol,
                    second="",
                    sector=r.sector,
                    vol=r.vol,
                    liquidity=r.liquidity,
                    rank=1,
                    bar_match=r.bar_match,
                )
            )
            candidates.append((r.symbol, r.sector))
            events[i, r.symbol] = e
        days[i] = candidates
        winners.add(candidates[0][0])
    rows = []
    for dim, groups in [
        ("none", ["none"]),
        ("symbol", sorted(winners | {"IONQ"})),
        ("sector", sorted(f.sector.unique())),
    ]:
        for group in groups:
            book = {}
            unresolved = 0
            changed = 0
            for i, ls in days.items():
                eligible = [
                    s
                    for s, sect in ls
                    if not (
                        dim == "symbol"
                        and s == group
                        or dim == "sector"
                        and sect == group
                    )
                ]
                if not eligible:
                    unresolved += int(len(ls) == 10)
                    continue
                s = eligible[0]
                changed += s != ls[0][0]
                if (e := events[i, s]) is not None:
                    book[i] = [e]
            st, _, _, _ = simulate(t, book, 290, START, END)
            rows.append(
                dict(
                    exclude=dim,
                    name=group,
                    changed_winners=changed,
                    unresolved_beyond_top_ten=unresolved,
                    **st,
                )
            )
    dump(pd.DataFrame(rows), "relative_volume_full_exclusions.csv")


if __name__ == "__main__":
    run()
