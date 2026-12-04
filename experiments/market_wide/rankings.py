"""Rank strategies within comparable accounts, cost models, and investment windows."""

import pandas as pd
from common import OUT
from signals_wide import dump


def run():
    f = pd.read_csv(OUT / "leaderboard.csv")
    f = f.dropna(subset=["start"]).copy()
    f["window"] = f.start.str[:10] + " to " + f.end.str[:10]
    f["outcome"] = "funded simulations"
    f.loc[f.trades.eq(0), "outcome"] = "no fills"
    f.loc[(f.rule == "adaptive") & f.trades.eq(0), "outcome"] = "abstained"
    f.loc[f.rule == "cash", "outcome"] = "cash control"
    f.loc[(f.short_rejections > 0) & (f.trades == 0), "outcome"] = (
        "short permission unavailable"
    )
    comparable = f.trades.gt(0) | f.rule.isin({"adaptive", "cash"})
    keys = ["window", "capital", "mode"]
    f.loc[comparable, "rank"] = (
        f[comparable].groupby(keys).pnl.rank(ascending=False, method="min")
    )
    f = f.sort_values(keys + ["rank", "rule"])
    dump(
        f[
            [
                "window",
                "capital",
                "mode",
                "rank",
                "rule",
                "outcome",
                "pnl",
                "ending",
                "drawdown",
                "trades",
                "cost",
                "gross",
                "liquidations",
                "capital_failure",
            ]
        ],
        "ranked_strategies.csv",
    )


if __name__ == "__main__":
    run()
