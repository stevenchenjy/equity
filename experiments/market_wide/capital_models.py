"""Capital- and fee-specific refits of the same registered nested selection procedure."""

from collections import defaultdict
import pandas as pd
from replay import Tape, load_signals, choose, forecast, simulate, START, END, CAPITAL
from common import OUT, write_json
from signals_wide import dump


def run():
    tape = Tape()
    events, known, _ = load_signals(tape)
    panel = []
    models = {}
    conditions = []
    for capital in CAPITAL:
        for low in (False, True):
            pred, cfg = forecast(tape, events, capital, low)
            models[str(capital) + "/" + str(low)] = cfg
            take = choose(known, cfg)
            book = defaultdict(list)
            for event in events:
                _, rule, s = take.get(event.i, (0, None, None))
                if event.rank == 1 and (event.rule, event.s) == (rule, s):
                    book[event.i].append(event)
            st, _, _, _ = simulate(tape, book, capital, START, END, low=low)
            panel.append(
                dict(
                    capital=capital,
                    fee="low" if low else "standard",
                    eligible_signals=len(take),
                    **st,
                )
            )
            if capital == 290 and not low:
                pred["sector"] = [events[i].sector for i in pred.idx]
                pred["liquidity"] = [
                    "above $100m" if events[i].liquidity >= 1e8 else "$10m-$100m"
                    for i in pred.idx
                ]
                for dim in ("sector", "regime", "vol", "liquidity", "rule"):
                    for key, g in pred.groupby(dim):
                        conditions.append(
                            dict(
                                dimension=dim,
                                group=key,
                                n=len(g),
                                realized=g.realized.mean(),
                                forecast=g["mean"].mean(),
                                worst=g.realized.min(),
                            )
                        )
    write_json(OUT / "capital_model_cells.json", models)
    dump(pd.DataFrame(panel), "capital_adaptive.csv")
    dump(pd.DataFrame(conditions), "conditional_results.csv")


if __name__ == "__main__":
    run()
