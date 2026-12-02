"""Run historical development, freeze the next-period choices, then evaluate the reserved window."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from core import (BENCHMARKS, CFG, HERE, Market, basic, digest, metrics, references, return_panel,
                  save, save_ledgers, settings, snapshots, write_json)
from budget_menu import evaluate as evaluate_budget
from diagnostics import bands, detail, primary_tests


def dates(first,last):
    return f"{first}-01-01",f"{last}-12-31"


def prior_scale(history,key,year):
    c=CFG["nested"]
    past=history.loc[f"{year-c['fit_years']}-01-01":f"{year-1}-12-31",key]
    if len(past)<490 or past.index[-1].year!=year-1 or past.index[0].year!=year-c["fit_years"]:
        raise ValueError(f"Insufficient prior training history for {year}")
    vol=float(past.std()*np.sqrt(252))
    if vol<=0 or not np.isfinite(vol):
        raise ValueError(f"Invalid fit volatility for {key} in {year}")
    return float(np.clip(c["target_vol"]/vol,c["min_scale"],c["max_scale"]))


def inner_fit(market,history,year):
    groups={}
    for key,s in market.specs.items():
        if s.get("selection_group"):
            groups.setdefault(s["selection_group"],[]).append(key)
    rows=[]; winners={}
    for group,keys in groups.items():
        if len(keys)<2: raise ValueError(f"empty selection contest {group}")
        scores={}
        for key in keys:
            samples=[]
            for inner in range(year-CFG["nested"]["inner_years"],year):
                scale=prior_scale(history,key,inner)
                index=market.index(*dates(inner,inner))
                act=market.account(key,index,scale=scale)[0].daily_return.iloc[1:]
                cash=history.cash.loc[act.index]
                score=float(np.log1p(act).sum()-np.log1p(cash).sum())
                samples.append(score)
                rows.append(dict(outer_start=year,selection_group=group,candidate=key,
                                 fit_first=inner-2,fit_last=inner-1,validation_year=inner,
                                 scale=scale,active_log_growth=score))
            scores[key]=sum(samples)/len(samples)
        best=min(keys,key=lambda k:(-scores[k],k))
        winners[group]={"id":best,"scale":prior_scale(history,best,year),"score":scores[best]}
    return winners,rows


def outer_evaluate(market,winners,index,out):
    bench={k:market.account(k,index) for k in BENCHMARKS}
    refs=references(return_panel(bench))
    selected={group:market.account(choice["id"],index,scale=choice["scale"]) for group,choice in winners.items()}
    rows=[]
    for group,acc in selected.items():
        winner=winners[group]
        row=metrics(acc,refs,settings(market.specs[winner["id"]],scaled=True))
        rows.append({**winner,"selection_group":group,**row})
    save(pd.DataFrame(rows),out/"metrics.csv")
    save(return_panel({**bench,**selected}),out/"returns.csv.gz",index=True)
    save_ledgers(selected,out)


def calibrate(market,year):
    index=market.index(*dates(year-3,year-1))
    acts={k:market.account(k,index) for k in market.specs}
    refs=references(return_panel(acts))
    table={n:metrics(market.controls(index,n/10),refs,settings({"symbols":["SPY"],"leverage":n/10}))
           for n in range(31)}
    fits={}
    for k,acc in acts.items():
        row=metrics(acc,refs,settings(market.specs[k]))
        matches={}
        for dimension in CFG["risk_match"]["dimensions"]:
            estimate=row[dimension]
            chosen=min(table,key=lambda n:(abs(table[n][dimension]-estimate),n))
            vals=[v[dimension] for v in table.values()]
            matches[dimension]=dict(tenths=chosen,candidate_fit=float(estimate),
                                    control_fit=float(table[chosen][dimension]),
                                    outside_calibration_range=bool(estimate<min(vals)-1e-10 or estimate>max(vals)+1e-10))
        fits[k]=matches
    return fits


def compare(market,fit,index,ret,m,dest):
    needed=sorted({cell["tenths"] for v in fit.values() for cell in v.values()})
    controls={n:market.controls(index,n/10) for n in needed}
    refs=references(ret)
    ms={n:metrics(a,refs,settings({"symbols":["SPY"],"leverage":n/10})) for n,a in controls.items()}
    rows=[]
    for k,v in fit.items():
        for dimension,cell in v.items():
            n=cell["tenths"]; c=ms[n]; act=m.loc[k]
            row={"strategy":k,"matching_dimension":dimension,"spy_weight":n/10,**cell,
                 "realized_candidate":act[dimension],"realized_control":c[dimension]}
            for col in ("total_return","cagr","volatility","max_drawdown","beta_spy","mean_lookthrough_gross","sharpe"):
                row[f"candidate_{col}"]=act[col];row[f"control_{col}"]=c[col]
            rows.append(row)
    save(pd.DataFrame(rows),dest/"risk_matched.csv")
    save(pd.DataFrame({f"spy_{n}tenths":a[0].daily_return.iloc[1:] for n,a in controls.items()}),
         dest/"matched_control_returns.csv.gz",index=True)
    return controls


def variants(market,index,dest):
    parts=[]
    for label,fees,delay in [("adverse_cost",CFG["adverse_cost"],0),("extra_session_delay",{},1),
                             ("standard_margin",{"initial_margin":.5,"max_gross":2.0},0)]:
        _,_,stats=basic(market,index,dest/label,fees=fees,delay=delay)
        parts.append(stats.reset_index().assign(scenario=label))
    save(pd.concat(parts,ignore_index=True),dest/"sensitivity.csv")


def regime_returns(panel,market,dest):
    windows=[("sideways_2015","2014-12-31","2015-12-31"),
             ("pandemic_crash","2020-02-19","2020-03-23"),("pandemic_recovery","2020-03-23","2020-12-31"),
             ("bear_2022","2021-12-31","2022-12-30"),("bull_2023_25","2022-12-30","2025-12-31")]
    rows=[]
    for name,anchor,end in windows:
        r=panel[(panel.index>anchor)&(panel.index<=end)]
        for k in panel:
            nav=np.r_[1.0,(1+r[k]).cumprod().to_numpy()]
            rows.append(dict(regime=name,strategy=k,anchor=anchor,end=end,sessions=len(r),
                             total_return=nav[-1]-1,max_drawdown=(1-nav/np.maximum.accumulate(nav)).max()))
    save(pd.DataFrame(rows),dest/"market_regimes.csv")


def development(out):
    market=Market(CFG["history"][1])
    print("Running previously examined ETF history",flush=True)
    idx=market.index(*CFG["history"])
    accounts,panel,stats=basic(market,idx,out/"history",ledgers=True)
    detail(market,accounts,panel,stats,out/"history")
    regime_returns(panel,market,out/"history")
    del accounts
    start_rows=[]
    for year in CFG["start_sensitivity_years"]:
        index=market.index(str(year),CFG["history"][1])
        acc,ret,m=basic(market,index,out/"starts"/str(year),ledgers=False)
        start_rows.append(m.reset_index().assign(start_year=year))
        if year==2019:
            compare(market,calibrate(market,year),index,ret,m,out/"starts"/str(year))
            variants(market,index,out/"starts"/str(year))
    save(pd.concat(start_rows,ignore_index=True),out/"start_sensitivity.csv")
    crisis=market.index(*CFG["crisis"])
    a,_,_=basic(market,crisis,out/"crisis",ledgers=True)
    write_json({"skipped":[k for k in market.specs if k not in a],"reason":"instrument or signal unavailable at common anchor"},out/"crisis"/"coverage.json")
    _,extended_bands=evaluate_budget(market,idx,stats,out/"history"/"budget_menu")
    prior_bands=bands(stats)
    selections=[]; locked={}
    for year,last in CFG["outer"]:
        print(f"Inner validation for outer fold beginning {year}",flush=True)
        winners,inner=inner_fit(market,panel,year)
        selections.extend(inner)
        locked[str(year)]=winners
        if year<2026:
            outer_evaluate(market,winners,market.index(*dates(year,last)),out/"nested"/str(year))
    save(pd.DataFrame(selections),out/"nested"/"inner_validation.csv")
    write_json({"identities":snapshots(),"prior_data_end":CFG["history"][1],"nested_choices":locked,
                "reserved_controls":calibrate(market,2026),
                "expanded_band_choices":{("unconstrained" if pd.isna(r.band) else f"{r.band:.2f}"):r.winner
                                         for r in extended_bands.itertuples()},
                "prior_band_choices":{("unconstrained" if pd.isna(r.band) else f"{r.band:.2f}"):r.winner
                                      for r in prior_bands.itertuples()}},out/"locked.json")
    print("Locked 2026 choices and risk-matched controls",flush=True)


def reserved(out):
    lock=json.loads((out/"locked.json").read_text())
    if lock["identities"]!=snapshots(): raise ValueError("Frozen input/code identity mismatch")
    market=Market(CFG["reserved"][1])
    idx=market.index(*CFG["reserved"]); dest=out/"reserved"
    accounts,ret,m=basic(market,idx,dest,ledgers=True)
    ctrl=compare(market,lock["reserved_controls"],idx,ret,m,dest)
    save(primary_tests(ret,ctrl,lock["reserved_controls"]),dest/"primary_tests.csv")
    detail(market,accounts,ret,m,dest)
    variants(market,idx,dest)
    outer_evaluate(market,lock["nested_choices"]["2026"],idx,out/"nested"/"2026")
    extended,_=evaluate_budget(market,idx,m,dest/"budget_menu")
    band_check(lock["expanded_band_choices"],extended,dest/"budget_menu"/"locked_bands.csv")
    band_check(lock["prior_band_choices"],m,dest/"locked_bands.csv")


def band_check(choices,m,output):
    checks=[]
    for band,k in choices.items():
        row=m.loc[k]
        checks.append({"historical_band":band,"locked_choice":k,"reserved_total_return":row.total_return,
                       "reserved_cagr":row.cagr,"reserved_max_drawdown":row.max_drawdown,
                       "within_band":None if band=="unconstrained" else row.max_drawdown<=float(band)})
    save(pd.DataFrame(checks),output)


if __name__=="__main__":
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--phase",choices=["development","reserved","all"],default="all")
    ap.add_argument("--output",type=Path,default=HERE/"results")
    args=ap.parse_args()
    args.output.mkdir(parents=True,exist_ok=True)
    if args.phase!="reserved": development(args.output)
    if args.phase!="development": reserved(args.output)
