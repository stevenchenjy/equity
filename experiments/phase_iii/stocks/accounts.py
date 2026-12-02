"""Run the registered stock accounts, stress cases and chronological selection."""
import argparse
import sys
from pathlib import Path
import numpy as np
import pandas as pd

from sources import HERE,P2,dump
from selection import START,SPEC,SPREADS,STOCKS,inputs,decisions

P1=HERE.parents[1]/"multi_strategy"
sys.path.insert(0,str(P1))
from engine import simulate


def simulate_weights(weights,adjusted,rates,scenario="base",start=START):
    out={};fees=SPEC["fees"].copy()
    if scenario=="high_cost":fees.update(commission_bps=2,half_spread_bps=8,slippage_bps=10,short_borrow_bps=500,financing_spread_bps=350)
    for key,df in weights.groupby("strategy"):
        symbols=sorted(set(df.symbol)|({"SPY"} if key in ["stock_cash","stock_spy"] else set()))
        prices=adjusted.loc[start:,symbols]
        target=df.pivot(index="decision",columns="symbol",values="weight").reindex(columns=symbols).fillna(0.)
        if key=="stock_spy":target=target.iloc[:1]
        target=target.reindex(prices.index)
        if scenario=="delay":target=target.shift(1)
        cfg={**fees,"shortable":symbols if scenario!="no_borrow" else []}
        out[key]=simulate(prices,target,rates.loc[prices.index],cfg)
    return out


def net_panel(accounts):
    result=pd.DataFrame({name:items[0].daily_return for name,items in sorted(accounts.items())}).iloc[1:]
    result.index.name="date"
    return result


def metrics(r,cash):
    excess=r-cash
    years=(r.index[-1]-(r.index[0]-pd.Timedelta(days=1))).days/365.25
    growth=(1+r).cumprod()
    dd=1-growth/growth.cummax().clip(lower=1)
    denom=excess.std()
    cagr=growth.iloc[-1]**(1/years)-1
    tail=r[r<=r.quantile(.05)]
    down=np.minimum(excess,0)
    return dict(sessions=len(r),total_return=growth.iloc[-1]-1,cagr=cagr,volatility=r.std()*np.sqrt(252),
                sharpe=excess.mean()/denom*np.sqrt(252) if denom>1e-10 else np.nan,
                sortino=excess.mean()/np.sqrt(np.mean(down**2))*np.sqrt(252) if np.mean(down**2)>1e-16 else np.nan,
                max_drawdown=dd.max(),calmar=cagr/dd.max() if dd.max()>1e-8 else np.nan,
                cvar95_loss=-tail.mean(),annual_excess_cash=252*excess.mean())


def nested(weights,returns):
    candidates=SPEC["candidates"]
    rows=[];selections=[]
    for year in [2024,2025,2026]:
        scores={}
        for n in candidates:
            scores[n]=[]
            for inner in range(2022,year):
                d=(returns[n]-returns.stock_cash).loc[str(inner)]
                scores[n].append(np.sqrt(252)*d.mean()/d.std())
                rows.append((year,inner,n,scores[n][-1]))
        winner=sorted(candidates,key=lambda k:(-np.mean(scores[k]),k))[0]
        selections.append((year,winner,np.mean(scores[winner])))
    all_weights=[]; anchor=None
    for year,name,_ in selections:
        forecast=returns.index[returns.index.year==year][0]
        # Previous completed trading year determines parameters at year-end close.
        anchor_day=returns.index[returns.index<forecast][-1]
        if anchor is None:anchor=anchor_day
        w=weights[weights.strategy==name].copy()
        last=w.loc[w.decision<=anchor_day,"decision"].max()
        prior=w[w.decision==last].assign(decision=anchor_day)
        part=w[(w.decision>=forecast)&(w.decision.dt.year==year)]
        if year<2026:
            # Superseded by next model choice on last trading close of this year.
            part=part[part.decision!=returns.index[returns.index.year==year][-1]]
        all_weights.extend([prior,part])
    return pd.concat(all_weights).assign(strategy="stock_nested"),anchor,pd.DataFrame(rows,columns=["test_year","inner_year","candidate","sharpe"]),pd.DataFrame(selections,columns=["year","selected","mean_inner_sharpe"])


def main(path):
    path.mkdir(parents=True,exist_ok=True)
    adjusted,close,facts,rates=inputs()
    weights,signals=decisions(adjusted,close,facts)
    dump(weights,path/"targets.csv.gz");dump(signals,path/"signals.csv.gz")
    acct=simulate_weights(weights,adjusted,rates)
    ret=net_panel(acct)
    dump(ret,path/"returns.csv.gz",True)
    nw,anchor,inner,winners=nested(weights,ret)
    nested_acct=simulate_weights(nw,adjusted,rates,start=anchor)
    dump(inner,path/"nested_inner.csv");dump(winners,path/"nested_selection.csv")
    dump(nw,path/"nested_targets.csv.gz");dump(net_panel(nested_acct),path/"nested_returns.csv.gz",True)
    stats=[];sensitivity=[]
    for name,(d,_,_) in {**acct,**nested_acct}.items():
        r=d.daily_return.iloc[1:]; c=ret.stock_cash.loc[r.index]
        for period,idx in [("full",r.index)]+[(str(y),r.index[r.index.year==y]) for y in sorted(set(r.index.year))]:
            z=d.loc[idx]
            stats.append(dict(strategy=name,period=period,**metrics(r.loc[idx],c.loc[idx]),avg_gross=z.gross_exposure.mean(),mean_max_name_weight=z.max_weight.mean(),annual_turnover=252*z.turnover.mean(),total_transaction_cost=z.transaction_cost.sum(),total_borrow=z.borrow_cost.sum(),total_financing=z.financing_cost.sum(),sessions_liquidating=z.liquidation.sum()))
    dump(pd.DataFrame(stats),path/"metrics.csv")
    all_acct={**acct,**nested_acct}
    ledger=pd.concat([d.reset_index().rename(columns={"index":"date","equity":"nav","daily_return":"net_return","max_weight":"max_name_weight"}).assign(strategy=name) for name,(d,_,_) in all_acct.items()],ignore_index=True)
    dump(ledger.drop(columns=[c for c in ledger if c.startswith("weight_")]),path/"daily.csv.gz")
    dump(ledger[["date","strategy"]+[c for c in ledger if c.startswith("weight_")]].fillna(0),path/"positions.csv.gz")
    for filename,j in [("trades.csv.gz",1),("closed_lots.csv.gz",2)]:
        dump(pd.concat([t[j].assign(strategy=n) for n,t in all_acct.items() if len(t[j])],ignore_index=True),path/filename)
    for scenario in ["high_cost","delay","no_borrow"]:
        use=weights[weights.strategy.isin(SPREADS)] if scenario=="no_borrow" else weights
        stressed=net_panel(simulate_weights(use,adjusted,rates,scenario))
        for n in stressed:sensitivity.append(dict(strategy=n,scenario=scenario,**metrics(stressed[n],ret.stock_cash)))
    for look in [210,294]:
        w,_=decisions(adjusted,close,facts,look)
        sel=w[w.strategy.isin(["stock_momentum","stock_sector_relative","stock_vol_momentum"])]
        stressed=net_panel(simulate_weights(sel,adjusted,rates))
        for n in stressed:sensitivity.append(dict(strategy=n,scenario=f"lookback_{look}",**metrics(stressed[n],ret.stock_cash)))
    dump(pd.DataFrame(sensitivity),path/"sensitivity.csv")

if __name__=="__main__":
    parser=argparse.ArgumentParser();parser.add_argument("--output",type=Path,default=HERE/"results")
    main(parser.parse_args().output)
