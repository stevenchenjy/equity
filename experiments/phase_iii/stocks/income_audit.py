"""Reconcile the 2026 distribution-ranked book to individual marked P&L and ex-date events."""
import argparse
import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

from accounts import P1
from selection import inputs
from sources import CIKS,DATA,HERE,dump,get

NAME="stock_distribution_yield"


def fetch_actions(symbol):
    src=json.loads((DATA/"manifest.json").read_text())["sources"]["quote."+symbol]
    raw=get(src["url"])
    obj=json.loads(raw)["chart"]["result"][0]
    actions=[]
    for kind,items in obj.get("events",{}).items():
        for rec in items.values():
            date=pd.Timestamp(rec["date"],unit="s",tz="UTC").tz_convert("America/New_York").date().isoformat()
            actions.append((symbol,date,kind,rec.get("amount"),rec.get("splitRatio")))
    return actions,{"url":src["url"],"raw_sha256":hashlib.sha256(raw).hexdigest(),"matches_original_response":hashlib.sha256(raw).hexdigest()==src["raw_sha256"]}


def pin():
    records=[];sources={}
    with ThreadPoolExecutor(max_workers=3) as pool:
        for s,(rows,proof) in zip(sorted(set(CIKS)-{"WBA"}),pool.map(fetch_actions,sorted(set(CIKS)-{"WBA"}))):
            records.extend(rows);sources[s]=proof
    p=DATA/"corporate_actions.csv.gz"
    dump(pd.DataFrame(records,columns=["symbol","date","kind","amount","ratio"]).sort_values(["symbol","date","kind"]),p)
    (DATA/"actions_manifest.json").write_text(json.dumps({"sources":sources,"sha256":hashlib.sha256(p.read_bytes()).hexdigest()},indent=2)+"\n")


def audit(path):
    a,c,_,_=inputs()
    p=DATA/"corporate_actions.csv.gz"
    assert hashlib.sha256(p.read_bytes()).hexdigest()==json.loads((DATA/"actions_manifest.json").read_text())["sha256"]
    acts=pd.read_csv(p,parse_dates=["date"])
    dist=acts[acts.kind.isin(["dividends","capitalGains"])].pivot_table(index="date",columns="symbol",values="amount",aggfunc="sum").reindex(index=c.index,columns=c.columns).fillna(0.)
    actual=a.pct_change(fill_method=None);priceonly=c.pct_change(fill_method=None)
    # Source close history is already split adjusted. Cash distributions are backward-adjusted
    # using the prior close; multiplying by a split ratio again would double count the split.
    event_factor=1/(1-dist/c.shift(1))
    impact=actual.sub(priceonly)
    record=pd.read_csv(path/"daily.csv.gz",parse_dates=["date"])
    record=record[record.strategy==NAME].set_index("date")
    pos=pd.read_csv(path/"positions.csv.gz",parse_dates=["date"]);pos=pos[pos.strategy==NAME].set_index("date").filter(like="weight_")
    pos.columns=pos.columns.str.removeprefix("weight_")
    repeat=pos.shift(1).multiply(record.nav.shift(1),axis=0)
    pnl=repeat*actual.reindex(index=repeat.index,columns=repeat.columns)
    capital=repeat*priceonly.reindex(index=repeat.index,columns=repeat.columns)
    carry=repeat*impact.reindex(index=repeat.index,columns=repeat.columns)
    idx=record.loc["2026"].index
    initial=record.loc[record.index<idx.min(),"nav"].iloc[-1]
    long=[]
    for s in pnl:
        seen=repeat.loc[idx,s].abs()>1e-6
        for t in idx[seen]:
            long.append((t,s,repeat.at[t,s],actual.at[t,s],pnl.at[t,s],capital.at[t,s],carry.at[t,s]))
    details=pd.DataFrame(long,columns=["date","symbol","previous_position_usd","adjusted_return","total_pnl","price_pnl","distribution_adjustment_pnl"])
    totals=details.groupby("symbol",as_index=False).agg(held_sessions=("date","size"),total_pnl=("total_pnl","sum"),price_pnl=("price_pnl","sum"),distribution_adjustment_pnl=("distribution_adjustment_pnl","sum"))
    totals["contribution_window_return"]=totals.total_pnl/initial
    one=details.groupby("date").total_pnl.sum().reindex(idx,fill_value=0.).to_frame("securities")
    one["cash_carry"]=record.loc[idx,"cash_interest"]-record.loc[idx,"financing_cost"]-record.loc[idx,"borrow_cost"]
    one["execution_fee"]=-record.loc[idx,"transaction_cost"]
    one["change_nav"]=record.nav.diff().loc[idx]
    one["residual"]=one.change_nav-one[["securities","cash_carry","execution_fee"]].sum(axis=1)
    if one.residual.abs().max()>.0001:raise ValueError("daily NAV contribution gap")
    signals=pd.read_csv(path/"signals.csv.gz",parse_dates=["decision"]);signals=signals[signals.decision.dt.year==2026]
    weights=pd.read_csv(path/"targets.csv.gz",parse_dates=["decision"]).query("strategy==@NAME")
    held=weights[weights.decision.dt.year==2026][["decision","symbol"]]
    rows=[]
    rm=event_factor.rolling(252,min_periods=252).apply(np.prod,raw=True)-1
    for d,group in signals.groupby("decision"):
        cutoff=c.index[c.index.get_loc(d)-252]
        for t in group.itertuples():
            s=t.symbol
            active=acts[(acts.symbol==s)&(acts.date>cutoff)&(acts.date<=d)]
            rows.append((d,s,t.distribution_yield,rm.at[d,s],len(active[active.kind=="dividends"]),len(active[active.kind=="capitalGains"]),len(active[active.kind=="splits"])))
    check=pd.DataFrame(rows,columns=["decision","symbol","adjustment_factor_yield","event_reconstruction","dividend_events","cap_gain_events","split_events"]).merge(held.assign(selected=True),how="left",on=["decision","symbol"])
    check["selected"]=check.selected.eq(True)
    check["difference_bps"]=(check.adjustment_factor_yield-check.event_reconstruction)*10000
    check["reconstructed_top_six"]=check.groupby("decision").event_reconstruction.rank(method="first",ascending=False)<=6
    dump(details,path/"income_daily_positions.csv.gz");dump(totals.sort_values("total_pnl",ascending=False),path/"income_contributions.csv")
    dump(one,path/"income_nav_bridge.csv",True);dump(check,path/"income_distribution_check.csv.gz")
    calc={"start_nav_2025_12_31":initial,"end_nav":record.loc[idx[-1],"nav"],"window_return":one.change_nav.sum()/initial,
          "gross_security_pnl":one.securities.sum(),"trading_cost_usd":-one.execution_fee.sum(),"net_cash_carry":one.cash_carry.sum(),"max_daily_nav_residual_usd":one.residual.abs().max(),
          "dates":len(idx),"rank_mismatches":int((check.selected!=check.reconstructed_top_six).sum()),"max_selected_signal_gap_bps":check[check.selected].difference_bps.abs().max()}
    (path/"income_bridge.json").write_text(json.dumps(calc,indent=2)+"\n")

if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--download",action="store_true");p.add_argument("--output",type=Path,default=HERE/"results");args=p.parse_args()
    if args.download:pin()
    else:audit(args.output)
