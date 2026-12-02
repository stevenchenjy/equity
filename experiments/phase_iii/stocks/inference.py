"""Paired tests, factor/sector attribution, chronological risk controls, robustness and plot."""
import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from sources import HERE,P2,dump,members
from selection import SPEC,SPREADS,inputs
from accounts import metrics

sys.path.insert(0,str(HERE.parent))
from shared import factors,selection_risk
from analytics import uncertainty


def hac_attribution(r,f,sector):
    cols=["Mkt-RF","SMB","HML","RMW","CMA","Mom"]
    q=f[cols].copy()
    if sector is not None and sector.std()>1e-8:
        q=q.assign(sector_tilt=sector)
    x=np.column_stack([np.ones(len(q)),q]);y=(r-f.RF).to_numpy()
    b,_,dimension,_=np.linalg.lstsq(x,y,rcond=None)
    if not np.isfinite(b).all() or dimension!=x.shape[1]:raise ValueError("rank deficient attribution")
    e=y-np.einsum("ij,j->i",x,b)
    inv=np.linalg.inv(np.einsum("ij,ik->jk",x,x))
    influence=np.einsum("ij,j->i",x,inv[:,0])*e
    var=np.sum(influence**2)+sum(2*(1-lag/6)*np.sum(influence[lag:]*influence[:-lag]) for lag in range(1,6))
    ann,se=252*b[0],252*np.sqrt(max(var,0))
    result={"from":r.index[0],"through":r.index[-1],"sessions":len(r),"annual_alpha":ann,"alpha_se_hac5":se,
            "alpha_low_95":ann-1.96*se,"alpha_high_95":ann+1.96*se,
            "r_squared":1-np.sum(e**2)/np.sum((y-y.mean())**2),"annual_mean_excess":y.mean()*252}
    for n,loading in zip(q,b[1:]):
        result["beta_"+n]=loading;result["contribution_"+n]=252*loading*q[n].mean()
    return result


def run(path):
    r=pd.read_csv(path/"returns.csv.gz",index_col="date",parse_dates=True)
    c=r.stock_cash
    names=SPEC["candidates"]
    comp={n:("stock_cash" if n in SPREADS else "stock_equal") for n in names}
    diff=pd.DataFrame({n:r[n]-r[comp[n]] for n in names})
    u=uncertainty(diff.assign(spy=0.),names,{"draws":1999,"block_sessions":20,"seed":3713})
    u=u.rename(columns={"ann_arithmetic_excess_spy":"annual_mean_difference"});u["comparator"]=u.strategy.map(comp)
    dump(u,path/"uncertainty.csv")
    dsr,pbo=selection_risk(diff,blocks=8,additional_counts=())
    dump(dsr,path/"dsr.csv");dump(pbo,path/"pbo.csv")
    # Style-matched prior-calendar beta and volatility controls; negative beta clips to cash.
    matched=[]
    combined={}
    for n in names:
        for method in ["volatility","beta"]:
            yearly=[]
            for yr in [2024,2025,2026]:
                control=r.stock_equal-c
                past=r.index[(r.index.year>=2022)&(r.index.year<yr)]
                excess=r[n]-c
                k=(excess.loc[past].std()/control.loc[past].std() if method=="volatility" else excess.loc[past].cov(control.loc[past])/control.loc[past].var())
                w=float(np.clip(k,0,1))
                ix=r.index[r.index.year==yr]
                matched_r=c.loc[ix]+w*control.loc[ix]
                matched.append(dict(strategy=n,method=method,year=yr,weight=w,unclipped_weight=k,sessions=len(ix),
                                    strategy_return=(1+r.loc[ix,n]).prod()-1,control_return=(1+matched_r).prod()-1,
                                    strategy_vol=r.loc[ix,n].std()*np.sqrt(252),control_vol=matched_r.std()*np.sqrt(252)))
                yearly.append(matched_r)
            combined[n+"_"+method]=pd.concat(yearly)
    dump(pd.DataFrame(matched),path/"risk_controls.csv");dump(pd.DataFrame(combined),path/"risk_control_returns.csv.gz",True)
    prices,_,_,_=inputs(); etf=prices.pct_change(fill_method=None)
    pos=pd.read_csv(path/"positions.csv.gz",parse_dates=["date"]).set_index("date")
    nested=pd.read_csv(path/"nested_returns.csv.gz",index_col="date",parse_dates=True)
    all_returns={k:r[k] for k in r};all_returns["stock_nested"]=nested.iloc[:,0]
    ff=factors(); attrs=[];sector_series={}
    names_all=[x.split("_",1)[1] for x in pos if x.startswith("weight_") and x!="weight_SPY"]
    # Removed and changed names retain their last-known classification for held exits.
    groups={}
    for day in prices.index:
        if day in r.index or day==pos.index.min():
            previous=groups.get(next(reversed(groups)),{}) if groups else {}
            groups[day]={**previous,**members(day)}
    sector_returns=pd.DataFrame({s:[etf.at[day,mapping[s]]-etf.at[day,"SPY"] if s in mapping else 0. for day,mapping in groups.items()] for s in names_all},index=pd.Index(groups))
    for n,series in all_returns.items():
        ix=series.index.intersection(ff.index)
        positions=pos[pos.strategy==n][["weight_"+s for s in names_all]].shift(1);positions.columns=names_all
        tilt=positions.reindex(ix).multiply(sector_returns.reindex(ix)).sum(axis=1)
        sector_series[n]=tilt
        for label,sect in [("FF5+Mom",None),("FF5+Mom+lagged_sector_tilt",tilt)]:
            attrs.append(dict(strategy=n,model=label,**hac_attribution(series.loc[ix],ff.loc[ix],sect)))
    dump(pd.DataFrame(attrs),path/"factor_attribution.csv")
    dump(pd.DataFrame(sector_series),path/"sector_tilt_returns.csv.gz",True)
    plots(path,r)


def plots(path,r):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig,axes=plt.subplots(2,1,figsize=(10,6.4),sharex=True,layout="constrained")
    colors=["#26384b","#957324","#397a60","#805da4","#bb4d2a"]
    for ax,ids,title in [(axes[0],["stock_spy","stock_equal","stock_momentum","stock_hybrid","stock_distribution_yield"],"Long-only accounts"),
                         (axes[1],["stock_cash","stock_sector_spread","stock_neutral","stock_deterioration_spread"],"Short-enabled accounts and cash")]:
        for n,color in zip(ids,colors):
            growth=pd.concat([pd.Series({pd.Timestamp("2021-11-01"):1.}), (1+r[n]).cumprod()])
            ax.plot(growth.index,growth,color=color,lw=1.5,label=n.removeprefix("stock_").replace("_"," "))
        ax.set_title(title,loc="left",fontsize=11);ax.set_ylabel("Growth of $1");ax.grid(alpha=.2);ax.spines[["top","right"]].set_visible(False);ax.legend(ncol=len(ids),fontsize=8,loc="upper left")
    fig.suptitle("Individual-stock portfolios in the contemporary Dow 30",fontweight="bold")
    fig.savefig(path/"stock_paths.png",dpi=145);plt.close(fig)

if __name__=="__main__":
    parser=argparse.ArgumentParser();parser.add_argument("--output",type=Path,default=HERE/"results")
    run(parser.parse_args().output)
