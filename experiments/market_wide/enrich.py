"""Join newly sourced filings using accepted times, then rerun cross-sectional ranking."""

import pandas as pd
from signals_wide import frame, rank, dump
from common import OUT


def run():
    f = pd.read_csv(OUT / "features.csv.gz", parse_dates=["day", "price_day"])
    data = pd.read_csv(OUT / "public_filings.csv.gz")
    index = frame("SPY").index
    lookup = {}
    for row in data.itertuples():
        at = (
            pd.Timestamp(row.accepted)
            .tz_convert("America/New_York")
            .tz_localize(None)
            .normalize()
        )
        i = index.searchsorted(at, side="right")
        if i < len(index):
            lookup[row.symbol, index[i], row.kind] = row.value
    for k, x in f.iterrows():
        if not x.bar_match:
            continue
        if (
            (v := lookup.get((x.symbol, x.price_day, "earnings")))
            and x.move > 0
            and x.rvol > 1
        ):
            f.at[k, "earnings"] = x.move * x.rvol
        if v := lookup.get((x.symbol, x.price_day, "deterioration_short")):
            f.at[k, "deterioration_short"] = v
    dump(f, "features_enriched.csv.gz")
    dump(rank(f), "signals.csv.gz")


if __name__ == "__main__":
    run()
