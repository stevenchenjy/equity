"""Post-hoc sensitivity to carrying existing positions into the 2026 common-session panel."""

import argparse
from pathlib import Path
import sys

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from shared import CFG, SCALE, Market, read_dates, save
from rotation.study import MAIN, account, constant


def run(out):
    market = Market(CFG["reserved"][1])
    ix = market.index("2011-01-01", CFG["reserved"][1])
    accounts = {
        k: market.account(k, ix) for k in ("spy", "cash", "qqq", "tqqq", "trend_1")
    }
    for name, scale in (("scaled", SCALE), ("full", 1.0)):
        accounts[f"control_{name}"] = constant(market, ix, scale)
        for n in MAIN:
            accounts[f"n{n}_{name}"] = account(market, ix, n, scale)[0]
    fresh = read_dates(ROOT / "rotation/results/recent_returns.csv.gz")
    rows = []
    books = []
    for key, acc in accounts.items():
        d = acc[0].loc[fresh.index]
        carry = d.daily_return
        total = np.expm1(np.log1p(carry).sum())
        cold = np.expm1(np.log1p(fresh[key]).sum())
        rows.append(
            dict(
                strategy=key,
                fresh_start_total=cold,
                carried_total=total,
                difference=total - cold,
                first_fresh_return=fresh[key].iloc[0],
                first_carried_return=carry.iloc[0],
            )
        )
        books.append(d.reset_index().assign(strategy=key))
    save(pd.concat(books), out / "carry_in_daily.csv.gz")
    save(pd.DataFrame(rows), out / "carry_in_comparison.csv")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=ROOT / "rotation/results")
    run(parser.parse_args().out)
