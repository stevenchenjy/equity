"""Reconcile funded stock and sector contributions against terminal account P&L."""

import pandas as pd
from common import OUT
from signals_wide import dump


def run():
    legs = pd.read_csv(OUT / "trade_attribution.csv.gz")
    sources = (
        pd.read_csv(OUT / "features_enriched.csv.gz")
        .set_index(["day", "symbol"])
        .sector
    )
    peer = legs.sector.eq("paired leg")
    legs.loc[peer, "sector"] = [
        sources.get((d, s), "Unknown")
        for d, s in legs.loc[peer, ["signal", "symbol"]].itertuples(
            index=False, name=None
        )
    ]
    keys = ["profile", "mode", "capital"]
    totals = legs.groupby(keys).pnl.sum().rename("realized").reset_index()
    expected = pd.read_csv(OUT / "leaderboard.csv").rename(columns={"rule": "profile"})
    merged = totals.merge(expected[keys + ["pnl"]], on=keys, validate="one_to_one")
    if len(totals) != len(merged) or abs(merged.realized - merged.pnl).max() > 1e-4:
        raise ValueError("Funded ticket P&L does not reconcile")
    outputs = []
    for k in ("symbol", "sector", "rule", "side"):
        groups = legs.groupby(keys + [k], as_index=False).agg(
            pnl=("pnl", "sum"), fees=("fees", "sum"), legs=("pnl", "size")
        )
        outputs.append(groups.rename(columns={k: "name"}).assign(dimension=k))
    dump(pd.concat(outputs, ignore_index=True), "pnl_attribution.csv")


if __name__ == "__main__":
    run()
