"""Actual issuer ETF returns for the same decision, dates, and $290 independent tickets."""

from analysis import OUT, old, csv
from engine import cost, quantity
import numpy as np
import pandas as pd

PRODUCTS = {"NVDA": ["NVDL", "NVDD"], "COIN": ["CONL", "CONI"]}


def dollars(raw, m, unit):
    q = quantity(290, raw, False, True)
    if not q:
        return None
    return (
        q * raw * (m - 1)
        - cost(q * raw, q, False, True)
        - cost(q * raw * m, q * unit, True, True)
    )


def run(root):
    t = old.Tape()
    ev, k, _ = old.load_signals(t)
    p = pd.read_csv(OUT / "forecasts.csv.gz")
    p["decile"] = np.ceil(10 * p.lower.rank(method="average") / len(p)).astype(int)
    rows = []
    for v in p.itertuples():
        e = ev[v.idx]
        if e.s not in PRODUCTS:
            continue
        l = e.legs[0]
        u = dollars(l.raw, l.marks[-1], l.units[-1])
        for product in PRODUCTS[e.s]:
            a = t.data(product)
            if a is None:
                continue
            raw = a[e.i, 2]
            ratio = a[e.end, 0 if e.reason == "next open stop" else 1] / a[e.i, 0]
            if not np.isfinite(raw + ratio) or min(raw, ratio) <= 0:
                continue
            z = dollars(raw, ratio, a[e.i, 3] / a[e.end, 3])
            rows.append(
                dict(
                    symbol=e.s,
                    product=product,
                    rule=e.rule,
                    day=t.days[e.i - 1],
                    hold=e.end - e.i + 1,
                    decile=v.decile,
                    ordinary=u,
                    product_pnl=z,
                    paired_increment=z - u if z is not None and u is not None else None,
                )
            )
    df = pd.DataFrame(rows)
    csv(root, "actual_product_pairs", df)
    if not df.empty:
        csv(
            root,
            "actual_product_summary",
            df.dropna(subset=["paired_increment"])
            .groupby(["product", "decile"])
            .agg(
                n=("ordinary", "size"),
                ordinary=("ordinary", "mean"),
                mean_product_pnl=("product_pnl", "mean"),
                increment=("paired_increment", "mean"),
            )
            .reset_index(),
        )
    return rows


if __name__ == "__main__":
    run(OUT.parents[1] / "event-aware-20261203/results")
