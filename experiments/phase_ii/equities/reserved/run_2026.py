"""Apply the unchanged frozen bank rules to the separate bounded 2026 window."""
import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from inputs_2026 import ANCHOR,CUTOFF,HERE,P2,load
from study import ACTIVE,BANKS,BENCHMARKS,CONF,decisions,describe,save,simulate_accounts
from analyze import factor_attribution
from analytics import uncertainty
from audit_ledgers import account
from run import known_rates


def run(out):
    prices,facts,factors,_=load(HERE/"data")
    end=factors.index[-1]
    if end>pd.Timestamp(CUTOFF):
        raise ValueError("Factor reference exceeds reserved cutoff")
    market=pd.read_csv(P2/"data/prices.csv.gz",index_col="date",parse_dates=True)
    rates=pd.read_csv(P2/"data/rates.csv.gz",index_col="date",parse_dates=True).annual_rate
    if not prices.index.equals(market.loc[prices.index[0]:CUTOFF].index):
        raise ValueError("ETF and bank calendars differ")
    market=market.loc[prices.index,["SPY","QQQ","TQQQ"]].join(prices)
    rates=known_rates(rates,market.index)
    panels,scores,neutral=decisions(prices[BANKS],facts,factors,252)
    simple={k:pd.DataFrame({k.upper() if k!="cash" else "SPY":float(k!="cash")},index=prices.index) for k in BENCHMARKS}
    panels.update(simple)
    out.mkdir(parents=True,exist_ok=True)
    scores=scores[scores.decision>=pd.Timestamp("2025-12-01")]
    if scores.profit_to_equity.isna().any() or (scores.usable_on>scores.decision).any():
        raise ValueError("Stale or missing filing used in reserved window")
    save(scores,out/"signal_sources.csv")
    save(neutral[neutral.decision>=pd.Timestamp("2025-12-01")],out/"target_neutrality.csv")
    windows={"common_factors":end}
    if end<pd.Timestamp(CUTOFF):
        windows["full_market"]=pd.Timestamp(CUTOFF)
    metrics=[]
    counts={}
    for period,end_date in windows.items():
        date_index=market.loc[ANCHOR:end_date].index
        if rates.reindex(date_index).isna().any() or date_index[-1]!=end_date:
            raise ValueError("Missing rate or benchmark mark at endpoint")
        folder=out/period
        folder.mkdir(parents=True,exist_ok=True)
        for scenario in ["base","adverse"]:
            cfg=CONF["execution_scenarios"][scenario]
            sims=simulate_accounts(market,rates,panels,date_index,cfg)
            returns,stats=describe(sims)
            metrics.append(stats.assign(period=period,scenario=scenario).reset_index())
            if scenario!="base":
                continue
            save(returns,folder/"returns.csv.gz",True)
            ledgers=[]
            fills=[]
            matched=[]
            totals=np.zeros(3,dtype=int)
            for name,(daily,executions,lots) in sims.items():
                totals+=account(name,daily,executions,lots,market,rates,{**cfg,"starting_capital":100000},stats.loc[name])
                ledgers.append(daily.reset_index().assign(strategy=name))
                if len(executions):
                    fills.append(executions.assign(strategy=name))
                if len(lots):
                    matched.append(lots.assign(strategy=name))
            save(pd.concat(ledgers,ignore_index=True),folder/"equity_curves.csv.gz")
            save(pd.concat(fills,ignore_index=True),folder/"trades.csv.gz")
            save(pd.concat(matched,ignore_index=True),folder/"closed_lots.csv.gz")
            counts[period]={"from":str(date_index[1].date()),"through":str(end_date.date()),"sessions":len(returns),
                            "audited_account_returns":int(totals[0]),"audited_fills":int(totals[1]),
                            "audited_lots":int(totals[2])}
            if period=="common_factors":
                family=returns[ACTIVE].assign(spy=returns.banks_equal)
                u=uncertainty(family,ACTIVE,{"seed":712031,"block_sessions":20,"draws":2000})
                save(u.rename(columns={"ann_arithmetic_excess_spy":"ann_arithmetic_excess_equal_banks"}),folder/"uncertainty.csv")
                save(factor_attribution(returns,factors),folder/"factor_attribution.csv")
    save(pd.concat(metrics,ignore_index=True),out/"metrics.csv")
    (out/"coverage.json").write_text(json.dumps(counts,indent=2,sort_keys=True)+"\n")
    return counts


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output",type=Path,default=HERE/"results")
    print(run(parser.parse_args().output))
