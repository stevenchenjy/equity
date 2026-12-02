"""Monthly individual-security rankings using contemporary membership and annual filings."""
import json
import numpy as np
import pandas as pd
from sources import CIKS, DATA, EVENTS, HERE, INITIAL, P2, members

SPEC=json.loads((HERE/"protocol.json").read_text())
STOCKS=sorted(CIKS)
START=pd.Timestamp("2021-11-01")
SPREADS=["stock_sector_spread","stock_neutral","stock_deterioration_spread"]


def inputs():
    rows=pd.read_csv(DATA/"quote.csv.gz",parse_dates=["date"])
    adjusted=rows.pivot(index="date",columns="symbol",values="adjusted").sort_index()
    close=rows.pivot(index="date",columns="symbol",values="close").sort_index()
    facts=pd.read_csv(DATA/"facts.csv.gz",parse_dates=["fiscal_end","filed"]).sort_values(["symbol","fiscal_end"])
    facts["roa"]=facts.NetIncomeLoss/facts.Assets
    previous=facts.groupby("symbol").fiscal_end.diff().dt.days
    facts["improvement"]=facts.groupby("symbol").roa.diff().where(previous.between(348,382))
    rates=pd.read_csv(P2/"data/rates.csv.gz",index_col="date",parse_dates=True).annual_rate
    import sys
    phase1=HERE.parents[1]/"multi_strategy"
    sys.path.insert(0,str(phase1))
    from run import known_rates
    return adjusted,close,facts,known_rates(rates,adjusted.index)


def ranks(v):
    return v.rank(pct=True,method="average")


def top_weights(score,method,vol):
    chosen=score.dropna().sort_values(ascending=False,kind="stable").head(6).index
    if len(chosen)!=6:raise ValueError("fewer than six eligible names")
    weights=pd.Series(1.,index=chosen)
    if method=="score":weights[:]=np.arange(6,0,-1)
    if method=="vol":weights=1/vol[chosen]
    return weights/weights.sum()


def spread_weights(s,groups):
    pairs=[]
    for g in sorted(set(groups)):
        known=s[(groups==g)&s.notna()].sort_values(ascending=False,kind="stable")
        if len(known)>1 and known.iloc[0]!=known.iloc[-1]:
            pairs.append((known.index[0],known.index[-1]))
    if not pairs: raise ValueError("no sector pairs available")
    w=pd.Series(0.,index=s.index)
    for hi,lo in pairs:
        w[hi]=0.5/len(pairs);w[lo]=-0.5/len(pairs)
    return w


def neutral(s,groups,beta):
    exposures=pd.get_dummies(groups,dtype=float).assign(beta=beta).to_numpy()
    x=(ranks(s)-0.5).to_numpy()
    residual=x-exposures@np.linalg.lstsq(exposures,x,rcond=None)[0]
    residual[np.abs(residual)<1e-11]=0
    w=residual/np.abs(residual).sum()
    if np.max(np.abs(w@exposures))>1e-8:raise ValueError("neutrality failure")
    return pd.Series(w,index=s.index)


def decisions(adjusted,close,facts,lookback=252):
    ret=adjusted.pct_change(fill_method=None)
    first=adjusted.index[~adjusted.index.to_period("M").duplicated()]
    days=first.union(pd.DatetimeIndex([d for d,*_ in EVENTS])).intersection(adjusted.index)
    docs=[]; weights=[]
    # The annual filings only become eligible on the first session strictly after EDGAR's filed date.
    for day in days[days>=START]:
        loc=adjusted.index.get_loc(day); group=pd.Series(members(day)); names=group.index
        end=loc-21; mid=end-126; begin=mid-126
        momentum=adjusted.iloc[end][names]/adjusted.iloc[loc-lookback][names]-1
        sector_mom=adjusted.iloc[end][group.values].to_numpy()/adjusted.iloc[loc-lookback][group.values].to_numpy()-1
        trailing=ret.iloc[loc-125:loc+1]
        vol=trailing[names].std()
        betas=trailing[names].apply(lambda s:s.cov(trailing.SPY)/trailing.SPY.var())
        residual={}
        for s,g in group.items():
            block=ret.iloc[begin+1:end+1]
            x=np.column_stack([np.ones(len(block)),block.SPY,block[g]-block.SPY])
            y=block[s].to_numpy()
            if len(y)!=252 or not np.isfinite(y).all():raise ValueError((day,s,"regression coverage"))
            b=np.linalg.lstsq(x[:126],y[:126],rcond=None)[0]
            errors=y[126:]-x[126:]@b
            residual[s]=errors.mean()/errors.std(ddof=1)
        residual=pd.Series(residual)
        total=adjusted.iloc[loc][names]/adjusted.iloc[loc-252][names]
        capital=close.iloc[loc][names]/close.iloc[loc-252][names]
        distribution=total/capital-1
        latest=facts[(facts.filed<day)&(facts.fiscal_end>=day-pd.Timedelta(days=550))].groupby("symbol").tail(1).set_index("symbol").reindex(names)
        quality=latest.roa; change=latest.improvement
        scores={"momentum":momentum,"sector_relative":momentum-sector_mom,"vol_momentum":momentum/vol,
                "residual":residual,"quality":quality,"improvement":change,"distribution_yield":distribution,
                "hybrid":(ranks(residual)+ranks(quality)+ranks(change))/3}
        d=latest[["fiscal_end","filed","accession"]].assign(sector=group,market_beta=betas,volatility=vol,**scores)
        d.index.name="symbol";docs.append(d.reset_index().assign(decision=day))
        target={"stock_equal":pd.Series(1/len(names),index=names),"stock_spy":pd.Series({"SPY":1.}),"stock_cash":pd.Series(dtype=float)}
        target.update({"stock_"+k:top_weights(v,"equal",vol) for k,v in scores.items()})
        target.update(stock_residual_score=top_weights(residual,"score",vol),stock_residual_invvol=top_weights(residual,"vol",vol),
                      stock_sector_spread=spread_weights(residual,group),stock_deterioration_spread=spread_weights(change,group),
                      stock_neutral=neutral(residual,group,betas))
        for key,series in target.items():
            weights.extend((day,key,s,float(w)) for s,w in series.items() if w!=0)
            if key=="stock_cash":weights.append((day,key,"SPY",0.))
    return pd.DataFrame(weights,columns=["decision","strategy","symbol","weight"]),pd.concat(docs,ignore_index=True)
