"""Descriptive follow-ups after release. No ranking, model fit or signal changes."""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from core import BENCHMARKS, CFG, HERE, Market, metrics, references, save, settings
from diagnostics import interval_stats, metric_intervals
from engine import simulate


def diagnostics(out):
    market=Market(CFG["reserved"][1])
    rows=[]
    for label,bounds in (("history",CFG["history"]),("reserved",CFG["reserved"])):
        dest=out/label
        returns=pd.read_csv(dest/"returns.csv.gz",index_col="date",parse_dates=True)
        ix=market.index(*bounds)
        refs=references(returns)
        for weight in (1,3):
            targets=pd.DataFrame(float(weight),index=ix,columns=["QQQ"])
            terms=settings({"symbols":["QQQ"],"leverage":weight})
            a=simulate(market.prices.loc[ix,["QQQ"]],targets,market.rates.loc[ix],terms)
            m=metrics(a,refs,terms)
            rows.append(dict(period=label,series=f"synthetic_daily_financed_QQQ_{weight}x",
                             total_return=m["total_return"],cagr=m["cagr"],max_drawdown=m["max_drawdown"],
                             financing_usd=m["financing_usd"],liquidations=m["liquidation_days"]))
        m=pd.read_csv(dest/"metrics.csv",index_col="strategy").loc["tqqq"]
        rows.append(dict(period=label,series="observed_TQQQ_buy_hold",total_return=m.total_return,cagr=m.cagr,
                         max_drawdown=m.max_drawdown,financing_usd=m.financing_usd,
                         liquidations=m.liquidation_days))
        # The mechanical path starts earning three-times returns only after the common first execution.
        q=market.prices.QQQ.loc[ix].pct_change(fill_method=None).iloc[1:].copy()
        q.iloc[0]=0
        nav=np.r_[1,(1+3*q).cumprod()]
        rows.append(dict(period=label,series="mechanical_3x_QQQ_zero_cost",total_return=nav[-1]-1,
                         cagr=nav[-1]**(365.25/(ix[-1]-ix[0]).days)-1,
                         max_drawdown=(1-nav/np.maximum.accumulate(nav)).max(),financing_usd=0,liquidations=np.nan))
    save(pd.DataFrame(rows),out/"qqq_reset_diagnostic.csv")
    for year,_ in CFG["outer"]:
        dest=out/"nested"/str(year)
        ret=pd.read_csv(dest/"returns.csv.gz",index_col="date",parse_dates=True)
        save(metric_intervals(ret),dest/"metric_intervals.csv")
        save(interval_stats(ret),dest/"bootstrap_vs_spy.csv")


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output",type=Path,default=HERE/"results")
    diagnostics(parser.parse_args().output)
