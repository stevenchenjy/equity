"""Retrospective annual earnings-yield extension with share-basis and action checks."""
import argparse
import hashlib
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

from accounts import metrics,net_panel,simulate_weights
from analytics import uncertainty
from selection import SPEC,SPREADS,inputs
from sources import CIKS,DATA,HERE,dump,get

NAME="stock_earnings_yield"


def fetch(symbol):
    url=f"https://data.sec.gov/api/xbrl/companyfacts/CIK{CIKS[symbol]:010d}.json"
    raw=get(url); obj=json.loads(raw)
    if obj["cik"]!=CIKS[symbol]:raise ValueError(symbol)
    records=[]
    for row in obj["facts"]["us-gaap"].get("EarningsPerShareDiluted",{}).get("units",{}).get("USD/shares",[]):
        if row["form"]!="10-K" or not ("2018-01-01"<=row["end"]<=row["filed"]<="2026-11-30"):continue
        delta=(pd.Timestamp(row["end"])-pd.Timestamp(row["start"])).days
        delay=(pd.Timestamp(row["filed"])-pd.Timestamp(row["end"])).days
        if 348<=delta<=382 and 1<=delay<=130:
            records.append((symbol,row["end"],row["filed"],row["accn"],row["val"]))
    df=pd.DataFrame(records,columns=["symbol","end","filed","accession","diluted_eps"]).drop_duplicates()
    if df.duplicated(["end","filed","accession"]).any():raise ValueError((symbol,"ambiguous EPS"))
    df=df.sort_values(["end","filed"]).drop_duplicates("end")
    return df,{"url":url,"sha256":hashlib.sha256(raw).hexdigest(),"rows":len(df)}


def pin():
    frames=[];proof={}
    with ThreadPoolExecutor(max_workers=3) as pool:
        for s,(f,h) in zip(sorted(CIKS),pool.map(fetch,sorted(CIKS))):
            frames.append(f);proof[s]=h
    p=DATA/"annual_eps.csv.gz";dump(pd.concat(frames),p)
    (DATA/"eps_manifest.json").write_text(json.dumps({"sha256":hashlib.sha256(p.read_bytes()).hexdigest(),"sources":proof},indent=2)+"\n")


def ranked(signals,eps,actions,close):
    log=[]
    split=actions[actions.kind=="splits"].copy()
    numbers=split.ratio.str.split(":",expand=True).astype(float)
    split["factor"]=numbers[0]/numbers[1]
    # Non-unit denominators in this captured panel are the archived corporate carve-outs.
    split["nonordinary"]=numbers[1]!=1
    for day,df in signals.groupby("decision"):
        for s in df.symbol:
            valid=eps[(eps.symbol==s)&(eps.filed<day)&(eps.end>=day-pd.Timedelta(days=550))].sort_values("end")
            price=close.at[day,s];score=np.nan
            end=filed=pd.NaT;accession=None;value=basis=np.nan;reason="no_original_eps"
            if len(valid):
                row=valid.iloc[-1];end,filed,accession,value=row.end,row.filed,row.accession,row.diluted_eps
                own=split[split.symbol==s]
                after_period=own[(own.date>end)&(own.date<=day)]
                basis=own[own.date>filed].factor.prod()
                if after_period.nonordinary.any():reason="restructuring_since_fiscal_end"
                elif (after_period.date<=filed).any():reason="split_before_filing"
                else:score=value/basis/price;reason="eligible"
            log.append((day,s,end,filed,accession,value,basis,price,score,reason))
    result=pd.DataFrame(log,columns=["decision","symbol","fiscal_end","filed","accession","reported_annual_diluted_eps","post_filing_vendor_share_factor","vendor_close","earnings_yield","eligibility"])
    result["rank"]=result.groupby("decision").earnings_yield.rank(method="first",ascending=False)
    t=result[result["rank"]<=6][["decision","symbol"]].assign(strategy=NAME,weight=1/6)
    if (t.groupby("decision").size()!=6).any():raise ValueError("incomplete valuation book")
    return result,t


def run(path):
    p=DATA/"annual_eps.csv.gz"
    if hashlib.sha256(p.read_bytes()).hexdigest()!=json.loads((DATA/"eps_manifest.json").read_text())["sha256"]:raise ValueError("EPS snapshot")
    eps=pd.read_csv(p,parse_dates=["filed","end"])
    actions=pd.read_csv(DATA/"corporate_actions.csv.gz",parse_dates=["date"])
    adj,close,_,rates=inputs()
    signals=pd.read_csv(path/"signals.csv.gz",parse_dates=["decision"])
    log,w=ranked(signals,eps,actions,close)
    dump(log,path/"valuation_signals.csv.gz");dump(w,path/"valuation_targets.csv.gz")
    a=simulate_weights(w,adj,rates);r=net_panel(a);d,t,l=a[NAME]
    dump(r,path/"valuation_returns.csv.gz",True);dump(d.reset_index().assign(strategy=NAME),path/"valuation_daily.csv.gz");dump(t.assign(strategy=NAME),path/"valuation_trades.csv.gz");dump(l.assign(strategy=NAME),path/"valuation_closed_lots.csv.gz")
    refs=pd.read_csv(path/"returns.csv.gz",index_col="date",parse_dates=True)
    events=pd.read_csv(path/"filing_returns.csv.gz",index_col="date",parse_dates=True)
    z=d.iloc[1:]
    dump(pd.DataFrame([dict(strategy=NAME,**metrics(r[NAME],refs.stock_cash),annual_turnover=z.turnover.mean()*252,transaction_cost=z.transaction_cost.sum(),avg_gross=z.gross_exposure.mean(),max_concentration=z.max_weight.max())]),path/"valuation_metrics.csv")
    all_diffs={n:refs[n]-refs["stock_cash" if n in SPREADS else "stock_equal"] for n in SPEC["candidates"]}
    all_diffs.update({n:events[n]-refs["stock_cash" if n.endswith("spread") else "stock_equal"] for n in events})
    all_diffs[NAME]=r[NAME]-refs.stock_equal
    for label,keys,seed in [("valuation_uncertainty",[NAME],3715),("all_16_uncertainty",list(all_diffs),3713)]:
        u=uncertainty(pd.DataFrame(all_diffs).assign(spy=0.),keys,{"draws":1999,"block_sessions":20,"seed":seed})
        dump(u.rename(columns={"ann_arithmetic_excess_spy":"annual_mean_difference"}),path/(label+".csv"))
    sys.path.insert(0,str(HERE.parent))
    from shared import fit_factors
    dump(fit_factors(r),path/"valuation_factor_attribution.csv")

if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--download",action="store_true");p.add_argument("--output",type=Path,default=HERE/"results");args=p.parse_args()
    if args.download:pin()
    else:run(args.output)
