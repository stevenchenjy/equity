"""Independent provider checks of the stock adjusted returns that enter the engine."""
import argparse
import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

from sources import CIKS,DATA,HERE,dump


def retrieve(symbol):
    import requests
    url=f"https://api.stockanalysis.com/api/symbol/s/{symbol}/history?range=10Y&period=Daily"
    response=requests.get(url,timeout=30,headers={"User-Agent":"Mozilla/5.0"});response.raise_for_status()
    frame=pd.DataFrame(response.json()["data"])[["t","a","c"]].rename(columns={"t":"date","a":"second_adjusted","c":"second_close"}).assign(symbol=symbol)
    frame=frame.loc[frame.date.between("2020-08-27","2026-11-30")].sort_values("date")
    return frame,{"url":url,"sha256":hashlib.sha256(response.content).hexdigest(),"rows":len(frame)}


def pin():
    frames=[];receipts={}
    with ThreadPoolExecutor(max_workers=3) as pool:
        # WBA's primary provider already is Stock Analysis, so re-reading it offers no independent check.
        for s,(d,rec) in zip(sorted(set(CIKS)-{"WBA"}),pool.map(retrieve,sorted(set(CIKS)-{"WBA"}))):
            frames.append(d);receipts[s]=rec
    dest=DATA/"second_quotes.csv.gz";dump(pd.concat(frames),dest)
    (DATA/"second_manifest.json").write_text(json.dumps({"sha256":hashlib.sha256(dest.read_bytes()).hexdigest(),"receipts":receipts},indent=2)+"\n")


def audit(path):
    dest=DATA/"second_quotes.csv.gz"
    if hashlib.sha256(dest.read_bytes()).hexdigest()!=json.loads((DATA/"second_manifest.json").read_text())["sha256"]:raise ValueError("secondary prices")
    a=pd.read_csv(DATA/"quote.csv.gz");b=pd.read_csv(dest)
    merged=a.merge(b,on=["symbol","date"],validate="one_to_one")
    out=[];events=[]
    for s,g in merged.groupby("symbol"):
        g=g.sort_values("date").set_index("date")
        ret=g[["adjusted","second_adjusted"]].pct_change(fill_method=None)
        dif=(ret.adjusted-ret.second_adjusted)*10000
        days=dif.abs().dropna();q=days.idxmax()
        out.append(dict(symbol=s,first_return=days.index[0],last_return=days.index[-1],n=len(days),median_abs_bps=days.median(),
                        p99_abs_bps=days.quantile(.99),max_abs_bps=days.max(),max_date=q,days_over_25bps=(days>25).sum()))
        for t in days[days>25].index:
            events.append((s,t,ret.at[t,"adjusted"],ret.at[t,"second_adjusted"],dif[t]))
    dump(pd.DataFrame(out),path/"quote_checks.csv")
    dump(pd.DataFrame(events,columns=["symbol","date","primary","secondary","gap_bps"]),path/"quote_discrepancies.csv")

if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--download",action="store_true");p.add_argument("--output",type=Path,default=HERE/"results");args=p.parse_args()
    if args.download:pin()
    else:audit(args.output)
