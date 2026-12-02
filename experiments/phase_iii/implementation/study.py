"""Post-hoc implementation stress of the strongest observed stock yield portfolio."""

import argparse
from pathlib import Path
import sys

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from shared import CFG, HERE, Market, fit_factors, read_dates, save, simulate
from analytics import summarize


def run(out):
    src = HERE / "stocks"
    target = pd.read_csv(
        src / "results/targets.csv.gz", parse_dates=["decision"]
    ).query("strategy=='stock_distribution_yield'")
    wt = target.pivot(index="decision", columns="symbol", values="weight").fillna(0.0)
    factors = pd.read_csv(
        src / "results/signals.csv.gz", parse_dates=["decision"]
    ).pivot(index="decision", columns="symbol", values="market_beta")
    betas = factors.reindex(index=wt.index, columns=wt.columns)
    if (betas.isna() & wt.ne(0)).any().any():
        raise ValueError("hedge uses an undefined selected-stock beta")
    beta = (wt * betas.fillna(0)).sum(axis=1)
    h = (0.5 * beta).clip(0, 0.5)
    prices = pd.read_csv(src / "data/quote.csv.gz", parse_dates=["date"]).pivot(
        index="date", columns="symbol", values="adjusted"
    )
    market = Market(CFG["reserved"][1])
    prices = prices.loc[wt.index[0] :, wt.columns].join(
        market.prices[["SPY", "SH"]], how="left"
    )
    ix = prices.index
    refpanel = read_dates(src / "results/returns.csv.gz")
    refs = {"spy": refpanel.stock_spy, "cash": refpanel.stock_cash}
    rows = []
    daily = []
    tape = []
    returns = {}
    for k, scale in [
        ("ordinary_1x", 1.0),
        ("ordinary_half", 0.5),
        ("margin_1.25x", 1.25),
        ("half_direct_hedge", 0.5),
        ("half_inverse_sh", 0.5),
        ("half_short_unavailable", 0.5),
    ]:
        t = wt * scale
        if k in ("half_direct_hedge", "half_short_unavailable"):
            t = t.assign(SPY=-h)
        if k == "half_inverse_sh":
            t = t.assign(SH=h)
        cfg = {
            **CFG["engine"],
            "commission_bps": 1,
            "half_spread_bps": 2,
            "slippage_bps": 2,
            "short_borrow_bps": 150,
            "max_gross": 1.1 if k == "ordinary_1x" else 2,
            "shortable": ["SPY"] if k == "half_direct_hedge" else [],
        }
        a = simulate(prices[t.columns], t.reindex(ix), market.rates.loc[ix], cfg)
        d, f, c = a
        if k == "ordinary_1x":
            np.testing.assert_allclose(
                d.daily_return.iloc[1:], refpanel.stock_distribution_yield, atol=1e-11
            )
        shocks = {s: (0.2 if s == "SH" else -0.2) for s in t.columns}
        stats = summarize(d, c, refs, 0.5, 0.25, shocks)
        rows.append(dict(strategy=k, **stats))
        daily.append(d.reset_index().assign(strategy=k))
        tape.append(f.assign(strategy=k))
        returns[k] = d.daily_return.iloc[1:]
    save(pd.DataFrame(rows), out / "comparison.csv")
    save(pd.concat(tape), out / "executions.csv.gz")
    save(pd.concat(daily), out / "daily.csv.gz")
    save(pd.DataFrame(returns), out / "returns.csv.gz", index=True)
    save(fit_factors(pd.DataFrame(returns)), out / "six_factor.csv")
    save(
        pd.DataFrame({"basket_beta": beta, "hedge_fraction": h}),
        out / "decision_hedges.csv",
        index=True,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--out", type=Path, default=Path(__file__).resolve().parent / "results"
    )
    run(parser.parse_args().out)
