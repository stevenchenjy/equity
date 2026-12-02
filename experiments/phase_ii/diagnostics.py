"""Risk attribution, synchronized uncertainty, drawdown bands, and liquidation scenarios."""
from __future__ import annotations

import numpy as np
import pandas as pd

from core import CFG, BENCHMARKS, PHASE_ONE, drawdown_stats, save, uncertainty
from analytics import frontier


def bands(m):
    rows=[]
    for limit in [*CFG["bands"],None]:
        eligible = m if limit is None else m[m.max_drawdown<=limit]
        winner = eligible.sort_values(["cagr","max_drawdown"],ascending=[False,True]).iloc[0]
        rows.append(dict(band=limit,eligible=len(eligible),winner=winner.name,
                         cagr=winner.cagr, max_drawdown=winner.max_drawdown))
    return pd.DataFrame(rows)


def interval_stats(ret):
    eligible=[k for k in ret if k not in BENCHMARKS]
    settings=CFG["bootstrap"]
    parts=[]
    for length in [settings["main_block"],*settings["sensitivity_blocks"]]:
        parts.append(uncertainty(ret,eligible,{"seed":settings["seed"],"draws":settings["draws"],"block_sessions":length}))
    return pd.concat(parts,ignore_index=True)


def metric_intervals(ret):
    """Pointwise uncertainty of net CAGR, cash-relative Sharpe and its paired difference."""
    n,k=ret.shape
    cfg=CFG["bootstrap"]
    length=cfg["main_block"]
    # Annualize the sampled daily log growth at 252 sessions for this uncertainty diagnostic.
    x=ret.to_numpy()
    if not np.isfinite(x).all() or (x<=-1).any():
        raise ValueError("return resampling requires finite returns above total loss")
    excess=ret.sub(ret.cash,axis=0).to_numpy()
    series=np.column_stack([np.log1p(x),excess,excess**2])
    extended=np.concatenate([series,series[:length]])
    cumulative=np.vstack([np.zeros(3*k),extended.cumsum(axis=0)])
    count=(n+length-1)//length
    tail=n-(count-1)*length
    full=cumulative[length:length+n]-cumulative[:n]
    last=cumulative[tail:tail+n]-cumulative[:n]
    rng=np.random.default_rng(cfg["seed"])
    growth=np.empty((cfg["draws"],k))
    sharpes=np.full_like(growth,np.nan)
    for i in range(cfg["draws"]):
        ids=rng.integers(n,size=count)
        a,mean,second=np.split((full[ids[:-1]].sum(axis=0)+last[ids[-1]])/n,3)
        growth[i]=np.expm1(252*a)
        sd=np.sqrt(np.maximum(second-mean**2,0)*n/(n-1))
        np.divide(np.sqrt(252)*mean,sd,out=sharpes[i],where=sd>1e-12)
    rows=[]
    for j,key in enumerate(ret):
        row={"strategy":key,"block_sessions":length,"draws":cfg["draws"]}
        for name,values in [("cagr_252",growth[:,j]),("sharpe",sharpes[:,j]),
                            ("sharpe_diff_spy",sharpes[:,j]-sharpes[:,ret.columns.get_loc("spy")])]:
            valid=values[np.isfinite(values)]
            lo,hi=np.quantile(valid,[.025,.975]) if len(valid) else (np.nan,np.nan)
            row[name+"_lo95"]=lo
            row[name+"_hi95"]=hi
        rows.append(row)
    return pd.DataFrame(rows)


def primary_tests(ret,controls,fit):
    diffs = pd.DataFrame(index=ret.index)
    for k in CFG["primary"]:
        n=fit[k]["volatility"]["tenths"]
        diffs[k]=ret[k]-controls[n][0].daily_return.iloc[1:]
    if not np.isfinite(diffs.to_numpy()).all():
        raise ValueError("Unpaired primary comparison clocks")
    diffs["spy"]=0.0
    settings=CFG["bootstrap"]
    table=uncertainty(diffs,CFG["primary"],{"seed":settings["seed"],"draws":settings["draws"],
                                           "block_sessions":settings["main_block"]})
    return table.rename(columns={"ann_arithmetic_excess_spy":"ann_arithmetic_excess_vs_prefit_control"})


def correlations(ret,dest):
    n=CFG["correlation_window"]
    market=ret.spy
    def pairs(frame,tag):
        idx=np.triu_indices(len(ret.columns),k=1)
        arr=frame.corr().to_numpy()
        return pd.DataFrame({"window":tag,"observations":len(frame),"a":ret.columns[idx[0]],
                             "b":ret.columns[idx[1]],"correlation":arr[idx]})
    chunks=[]
    for end in ret.groupby(ret.index.to_period("M")).tail(1).index:
        history=ret.loc[:end].tail(n)
        if len(history)==n:
            chunks.append(pairs(history,end.date()))
    if chunks:
        save(pd.concat(chunks,ignore_index=True),dest/"rolling_correlations.csv.gz")
    parts=[pairs(ret,"all"),pairs(ret[market<=-.02],"SPY down at least 2%"),
           pairs(ret[market>-.02],"other sessions")]
    save(pd.concat(parts,ignore_index=True),dest/"conditional_correlations.csv.gz")


def attribution(market,ret,dest):
    import importlib.util
    file = PHASE_ONE/"supplement/analyze.py"
    module_spec=importlib.util.spec_from_file_location("phase_one_reference",file)
    reference=importlib.util.module_from_spec(module_spec)
    module_spec.loader.exec_module(reference)
    factors,_=reference.load_reference()
    if ret.index.isin(factors.index).all():
        save(reference.factor_attribution(ret,factors),dest/"french_factor_attribution.csv")
    p=market.prices.pct_change(fill_method=None).reindex(ret.index)
    rf=ret.cash
    # Drop common entry session. We want factor exposure after the first executable close.
    x=pd.DataFrame({"market":p.SPY-rf,"growth_minus_market":p.QQQ-p.SPY,
                    "duration":p.IEF-rf,"gold":p.GLD-rf,"foreign_minus_market":p.EFA-p.SPY}).iloc[1:]
    y=ret.sub(rf,axis=0).iloc[1:]
    design=np.column_stack([np.ones(len(x)),x])
    coefs,_,rank,_=np.linalg.lstsq(design,y.to_numpy(),rcond=None)
    if rank<design.shape[1]:
        raise ValueError("singular attribution window")
    err=y.to_numpy()-np.einsum("ij,jk->ik",design,coefs)
    if not np.isfinite(err).all():
        raise ValueError("nonfinite ETF factor residuals")
    rows=[]
    for j,key in enumerate(ret):
        sst=((y[key]-y[key].mean())**2).sum()
        row={"strategy":key,"sessions":len(y),"intercept_ann":252*coefs[0,j],
             "r_squared":1-(err[:,j]@err[:,j])/sst if sst>0 else np.nan}
        for i,col in enumerate(x,1):
            row["beta_"+col]=coefs[i,j]
            row["ann_contribution_"+col]=252*coefs[i,j]*x[col].mean()
        rows.append(row)
    save(pd.DataFrame(rows),dest/"etf_attribution.csv")


def scenario_values(weights,shock,maintenance,fee):
    """One NAV dollar and signed close weights. A call executes after the second adverse gap."""
    first=weights.mul(shock,axis="columns")
    post=weights+first
    nav1=1+first.sum(axis=1)
    gross1=post.abs().sum(axis=1)
    called=(gross1>0) & (nav1<maintenance*gross1)
    day2=shock * CFG["shock_continuation"]
    nav2=nav1+post.mul(day2,axis="columns").sum(axis=1)
    exit_cost=post.mul(1+day2,axis="columns").abs().sum(axis=1)*fee
    nav2=nav2-exit_cost.where(called,0)
    return pd.DataFrame({"return_day1":nav1-1,"call":called,"return_after_gap":nav2-1,
                         "liquidation_cost_per_nav":exit_cost.where(called,0),"deficit":nav2<0})


def stress(accounts,dest):
    base=CFG["shock"]
    equity_crash={s:r for s,r in base.items()}
    equity_crash.update({"GLD":.03,"IEF":.04,"TLT":.08})
    rally={s:-v*.75 for s,v in base.items()}
    expense=sum(CFG["adverse_cost"][i] for i in ("commission_bps","half_spread_bps","slippage_bps"))/10000
    rows=[]
    for key,account in accounts.items():
        w=account[0].iloc[1:].filter(regex="^weight_").rename(columns=lambda c:c[7:])
        for label,shock in (("joint_selloff",base),("flight_to_quality",equity_crash),("sudden_rally",rally)):
            for maintenance in (.25,.35):
                z=scenario_values(w,pd.Series(shock).loc[w.columns],maintenance,expense)
                worst=z.return_after_gap.idxmin()
                rows.append({"strategy":key,"scenario":label,"maintenance":maintenance,"sampled_closes":len(z),
                             "worst_day1":z.return_day1.min(),"worst_after_gap":z.loc[worst,"return_after_gap"],
                             "worst_position_date":worst.date(),"called_closes":int(z.call.sum()),
                             "liquidation_fee_on_worst":z.loc[worst,"liquidation_cost_per_nav"],
                             "deficit_closes":int(z.deficit.sum())})
    save(pd.DataFrame(rows),dest/"liquidation_stress.csv")


def leverage_grid(metrics,market,dest):
    rows=[]
    for k,s in market.specs.items():
        control=s.get("control")
        if control not in metrics.index or k not in metrics.index or k==control:
            continue
        r={"strategy":k,"control":control}
        for col in ("cagr","max_drawdown","sharpe","volatility","cvar95_loss",
                    "financing_usd","mean_lookthrough_gross","cagr_excess_per_gross"):
            r["delta_"+col]=metrics.loc[k,col]-metrics.loc[control,col]
        rows.append(r)
    if rows: save(pd.DataFrame(rows),dest/"incremental_exposure.csv")


def detail(market,accounts,ret,m,dest):
    save(bands(m),dest/"drawdown_bands.csv")
    save(frontier(m),dest/"pareto.csv")
    save(interval_stats(ret),dest/"bootstrap_vs_spy.csv")
    save(metric_intervals(ret),dest/"metric_intervals.csv")
    leverage_grid(m,market,dest)
    correlations(ret,dest)
    attribution(market,ret,dest)
    stress(accounts,dest)
