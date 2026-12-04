"""Exploratory correction across capital, universe and cost scenarios with shared dates."""

import pandas as pd
from study import OUT, inference, dump
from signals import SHORT


def main():
    a = pd.read_csv(
        OUT / "equity_curves.csv.gz",
        usecols=[
            "date",
            "universe",
            "rule",
            "capital",
            "mode",
            "window",
            "net_return",
            "exposure_matched_spy",
        ],
    )
    for window, name in [
        ("holdout", "joint_daily_inference.csv"),
        ("intraday", "intraday_inference.csv"),
    ]:
        d = a[
            (a.window == window)
            & (
                (a["mode"] == "low_fee")
                | ((a["mode"] == "model_1x") & a.rule.isin(SHORT))
                | ((a["mode"] == "cash") & ~a.rule.isin(SHORT))
            )
        ].copy()
        d["key"] = (
            d.universe + "|" + d.rule + "|" + d.capital.astype(str) + "|" + d["mode"]
        )
        d["excess"] = d.net_return - d.exposure_matched_spy
        panel = d.pivot(index="date", columns="key", values="excess").dropna()
        stat = inference({k: v.to_numpy() for k, v in panel.items()})
        stat[["universe", "strategy", "capital", "mode"]] = stat.rule.str.split(
            "|", expand=True
        )
        dump(stat, name)


if __name__ == "__main__":
    main()
