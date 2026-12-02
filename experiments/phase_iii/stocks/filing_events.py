"""Two separate short-horizon strategies following as-filed annual changes in quarterly earnings."""
import argparse
import hashlib
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

from sources import CIKS,DATA,HERE,dump,get,members
from selection import START,inputs
from accounts import metrics,net_panel,simulate_weights
from analytics import uncertainty


def quarterly(symbol):
    url=f"https://data.sec.gov/api/xbrl/companyfacts/CIK{CIKS[symbol]:010d}.json"
    raw=get(url)
    obj=json.loads(raw)
    assert obj["cik"]==CIKS[symbol]
    parts=[]
    for tag in ["NetIncomeLoss","Assets"]:
        records=[]
        for row in obj["facts"]["us-gaap"].get(tag,{}).get("units",{}).get("USD",[]):
            if row["form"]!="10-Q" or not ("2018-01-01"<=row["end"]<=row["filed"]<="2026-11-30"):continue
            if not 1<=(pd.Timestamp(row["filed"])-pd.Timestamp(row["end"])).days<=105:continue
            if tag=="NetIncomeLoss" and not 75 <= (pd.Timestamp(row["end"])-pd.Timestamp(row["start"])).days <= 106:continue
            records.append([row["end"],row["filed"],row["accn"],row["val"]])
        rows=pd.DataFrame(records,columns=["end","filed","accession",tag]).drop_duplicates()
        if rows.duplicated(["end","filed","accession"]).any():raise ValueError((symbol,tag))
        parts.append(rows)
    result=parts[0].merge(parts[1],on=["end","filed","accession"],validate="one_to_one").sort_values(["end","filed"]).drop_duplicates("end").assign(symbol=symbol)
    return result,{"url":url,"raw_sha256":hashlib.sha256(raw).hexdigest(),"used_quarters":len(result)}


def download():
    rows=[];receipts={}
    with ThreadPoolExecutor(max_workers=3) as pool:
        for symbol,(row,receipt) in zip(sorted(CIKS),pool.map(quarterly,sorted(CIKS))):
            rows.append(row);receipts[symbol]=receipt
    p=DATA/"quarterly.csv.gz"
    dump(pd.concat(rows,ignore_index=True),p)
    (DATA/"quarterly_manifest.json").write_text(json.dumps({"file_sha256":hashlib.sha256(p.read_bytes()).hexdigest(),"sources":receipts},indent=2)+"\n")


def events(quarters,dates):
    records=[]
    for s,group in quarters.groupby("symbol"):
        for row in group.itertuples():
            interval=(row.end-group.end).dt.days
            prior=group[interval.between(350,380)&(group.filed<row.filed)]
            if len(prior)!=1:continue
            previous=prior.iloc[0]
            if previous.Assets<=0:raise ValueError(s)
            i=dates.searchsorted(row.filed,side="right")
            if i>=len(dates) or i+20<=dates.searchsorted(START):continue
            last=min(i+19,len(dates)-1)
            records.append((s,row.end,row.filed,row.accession,previous.end,previous.accession,
                            (row.NetIncomeLoss-previous.NetIncomeLoss)/previous.Assets,dates[i],dates[last]))
    return pd.DataFrame(records,columns=["symbol","fiscal_end","filed","accession","prior_end","prior_accession","change","first_signal","last_signal"])


def plan(ev,dates):
    out=[];key=None
    for day in dates[dates>=START]:
        active=ev[ev.first_signal.le(day)&ev.last_signal.ge(day)&ev.symbol.isin(members(day))]
        if active.symbol.duplicated().any():raise ValueError("overlapping public events for one issuer")
        hi=sorted(active.loc[active.change>0,"symbol"]);lo=sorted(active.loc[active.change<0,"symbol"])
        new=(tuple(hi),tuple(lo))
        if new==key:continue
        key=new
        for n,winner,loser in [("stock_filing_long",1.,0.),("stock_filing_spread",.5,-.5)]:
            # A zero row materializes complete exits and true all-cash signals.
            out.append((day,n,"SPY",0.))
            out.extend((day,n,s,winner/len(hi)) for s in hi)
            if loser:out.extend((day,n,s,loser/len(lo)) for s in lo)
    return pd.DataFrame(out,columns=["decision","strategy","symbol","weight"])


def run(output):
    source=DATA/"quarterly.csv.gz"
    if hashlib.sha256(source.read_bytes()).hexdigest()!=json.loads((DATA/"quarterly_manifest.json").read_text())["file_sha256"]:raise ValueError("quarterly snapshot hash")
    adj,_,_,rates=inputs()
    q=pd.read_csv(source,parse_dates=["end","filed"])
    ev=events(q,adj.index)
    w=plan(ev,adj.index)
    a=simulate_weights(w,adj,rates);r=net_panel(a)
    dump(r,output/"filing_returns.csv.gz",True);dump(w,output/"filing_targets.csv.gz");dump(ev,output/"filing_sources.csv.gz")
    refs=pd.read_csv(output/"returns.csv.gz",index_col="date",parse_dates=True)
    out=[];diff={}
    for n,(d,t,l) in a.items():
        comparator="stock_equal" if n.endswith("long") else "stock_cash"
        diff[n]=r[n]-refs[comparator]
        exposure=d.net_exposure.shift().loc[r.index]
        matched=refs.stock_cash+exposure*(refs.stock_equal-refs.stock_cash)
        z=d.iloc[1:]
        out.append(dict(strategy=n,comparator=comparator,**metrics(r[n],refs.stock_cash),avg_gross=z.gross_exposure.mean(),avg_net=z.net_exposure.mean(),
                        annual_turnover=z.turnover.mean()*252,transaction_cost=z.transaction_cost.sum(),borrow_cost=z.borrow_cost.sum(),
                        annual_excess_vs_lagged_net_control=(r[n]-matched).mean()*252))
    dump(pd.DataFrame(out),output/"filing_metrics.csv")
    dump(pd.concat([t[1].assign(strategy=n) for n,t in a.items()]),output/"filing_trades.csv.gz")
    dump(pd.concat([t[0].reset_index().assign(strategy=n) for n,t in a.items()]),output/"filing_daily.csv.gz")
    dump(pd.concat([t[2].assign(strategy=n) for n,t in a.items()]),output/"filing_closed_lots.csv.gz")
    u=uncertainty(pd.DataFrame(diff).assign(spy=0.),list(diff),{"draws":1999,"block_sessions":20,"seed":3714}).rename(columns={"ann_arithmetic_excess_spy":"annual_mean_difference"})
    dump(u,output/"filing_uncertainty.csv")
    sys.path.insert(0,str(HERE.parent))
    from shared import fit_factors
    dump(fit_factors(r),output/"filing_factor_attribution.csv")

if __name__=="__main__":
    parser=argparse.ArgumentParser();parser.add_argument("--download",action="store_true");parser.add_argument("--output",type=Path,default=HERE/"results")
    args=parser.parse_args()
    if args.download:download()
    else:run(args.output)
