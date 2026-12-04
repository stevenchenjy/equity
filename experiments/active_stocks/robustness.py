"""Post-result diagnostics for the thematic volume rule, including single-name dependence."""

import pandas as pd
from market import THEMES, BENCH, END, OUT, bars
from engine import Market, simulate
from study import dump, summary


def main():
    stocks = {s: bars(s) for s in THEMES + BENCH}
    market = Market(stocks)
    scores = {}
    for s in THEMES:
        f = stocks[s]
        v = f.volume / f.volume.shift().rolling(20).median()
        scores[s] = v.where(
            (v > 2)
            & (f.close > f.close.shift())
            & (f.raw_close >= 5)
            & (f.dollar_vol.rolling(20).median() >= 1e7)
        )
    df = pd.DataFrame(scores).sort_index(axis=1)
    grid = []
    contrib = []
    for omit in ["none"] + THEMES:
        use = df if omit == "none" else df.drop(columns=omit)
        use = use.dropna(how="all")
        mapping = {
            (d, "relative_volume"): (s, "") for d, s in use.idxmax(axis=1).items()
        }
        for bps in [5, 10, 25, 50] if omit == "none" else [10]:
            for ticket in [0, 0.5, 1, 2] if omit == "none" else [0]:
                d, t, _ = simulate(
                    market,
                    mapping,
                    {},
                    "relative_volume",
                    290,
                    "2024-01-01",
                    END,
                    low_fee=True,
                    slippage=bps / 10000,
                    ticket=ticket,
                )
                row = summary(d, t, 290)
                grid.append(dict(omitted=omit, bps=bps, ticket=ticket, **row))
                if omit == "none" and bps == 10 and not ticket:
                    for s, g in t.groupby("symbol"):
                        contrib.append(
                            dict(
                                symbol=s,
                                trades=len(g),
                                profit=g.basket_net.sum(),
                                best=g.basket_net.max(),
                                worst=g.basket_net.min(),
                            )
                        )
                    baseline = pd.read_csv(OUT / "leaderboard.csv").query(
                        'rule=="relative_volume" and capital==290 and mode=="low_fee" and window=="holdout" and universe=="thematic"'
                    )
                    assert abs(baseline.net_profit.iloc[0] - row["net_profit"]) < 1e-6
    dump(pd.DataFrame(grid), "volume_sensitivity.csv")
    dump(pd.DataFrame(contrib), "volume_contributions.csv")


if __name__ == "__main__":
    main()
