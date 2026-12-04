"""Diagnostic matched cash-deal cases, including an observed failed agreement."""

import json
from analysis import HERE, OUT, csv
from prices import bars
from engine import quantity, cost
from pandas import Timestamp


def run(root):
    actions = json.loads(
        (HERE.parent / "market_wide/corporate_actions.json").read_text()
    )
    out = []
    for s, day, amount, source in json.loads((HERE / "deals.json").read_text()):
        f = bars(s)
        entry = f.index[f.index > Timestamp(day)][0]
        px = f.at[entry, "raw_open"]
        q = quantity(290, px, False, True)
        if s in actions:
            stop, terminal, end_source = actions[s]
            exit_day = Timestamp(stop)
        else:
            stop = "2024-11-14"
            exit_day = f.index[f.index > Timestamp(stop)][0]
            terminal = f.at[exit_day, "raw_open"]
            end_source = "https://investors.tapestry.com/news-releases/news-release-details/tapestry-inc-announces-termination-merger-agreement-capri"
        out.append(
            dict(
                symbol=s,
                announced=day,
                source=source,
                entry=entry.date(),
                open=px,
                qty=q,
                cash_terms=amount,
                exit=exit_day.date(),
                end_price=terminal,
                end_source=end_source,
                days=(exit_day - entry).days,
                net_usd=q * (terminal - px)
                - cost(px * q, q, False, True)
                - cost(terminal * q, q, True, True),
                max_if_closed=q * (amount - px),
                outcome="completed" if s in actions else "terminated",
            )
        )
    csv(root, "deal_cases", out)


if __name__ == "__main__":
    run(OUT.parents[1] / "event-aware-20261203/results")
