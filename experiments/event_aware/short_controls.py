"""Directional and pairs diagnostics with hypothetical historical locates."""

from collections import defaultdict
from types import SimpleNamespace
import pandas as pd
from analysis import OUT, old, csv
from signals_wide import SHORT


def run(root):
    t = old.Tape()
    ev, _, _ = old.load_signals(t)
    books = defaultdict(lambda: defaultdict(list))
    for e in ev:
        if e.rank == 1 and e.rule in SHORT:
            books[e.rule][e.i].append(e)
    features = pd.read_csv(OUT / "features_enriched.csv.gz", parse_dates=["day"])
    neg = (
        features[features.momentum < 0]
        .sort_values(["day", "momentum", "symbol"], kind="stable")
        .drop_duplicates("day")
    )
    for x in neg.itertuples():
        # Reuse the ten-session engine horizon and reverse the sign of the single leg.
        e = t.event(
            SimpleNamespace(
                rule="momentum",
                day=x.day,
                symbol=x.symbol,
                second="short",
                bar_match=x.bar_match,
                sector=x.sector,
                vol=x.vol,
                liquidity=x.liquidity,
                rank=1,
            )
        )
        if e:
            books["bearish_momentum"][e.i].append(e)
    out = []
    for rule, book in sorted(books.items()):
        for name, opts in [
            ("cash_account", {}),
            ("theoretical_locate", dict(short=True)),
            ("adverse_theoretical_locate", dict(short=True, adverse=True)),
        ]:
            st, _, _, _ = old.simulate(
                t, book, 290, old.START, old.END, low=True, **opts
            )
            out.append(dict(rule=rule, mode=name, **st))
    csv(root, "short_and_pair_controls", out)


if __name__ == "__main__":
    run(OUT.parents[1] / "event-aware-20261203/results")
