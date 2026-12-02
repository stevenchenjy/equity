"""Pin a separate 2026 extension without changing historical files or accession rows."""
import argparse
import gzip
import io
import json
import sys
import time
from datetime import UTC,datetime
from pathlib import Path
from urllib.parse import urlencode

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parent))
import inputs
from inputs import CONF, P1, TAGS, VENDOR_SYMBOL, annual_rows, clean_prices, combine_facts, sha, write_gz

sys.path.insert(0,str(P1/"supplement"))
from prepare import URLS, french

CUTOFF = "2026-11-30"
ANCHOR = "2025-12-31"
P2 = HERE.parents[1]


def fetch(dest):
    from curl_cffi import requests
    if dest.exists() and any(dest.iterdir()):
        raise ValueError("Provide a new, empty destination")
    dest.mkdir(parents=True,exist_ok=True)
    phase2 = pd.read_csv(P2/"data/prices.csv.gz",index_col="date",parse_dates=True)
    sessions = phase2.loc[ANCHOR:CUTOFF].index
    query = urlencode({"period1":int(pd.Timestamp(ANCHOR,tz="UTC").timestamp()),
                       "period2":int(pd.Timestamp("2026-12-01",tz="UTC").timestamp()),
                       "interval":"1d","events":"div,splits,capitalGains"})
    journal = {"captured_utc":datetime.now(UTC).isoformat(),"source":{},"files":{},"checks":{}}
    def get(key,url):
        for attempt in range(3):
            res = requests.get(url,impersonate="chrome",timeout=45)
            if res.status_code==200:
                break
            time.sleep(1+attempt)
        res.raise_for_status()
        journal["source"][key] = {"url":url,"response_sha256":sha(res.content)}
        time.sleep(.20)
        return res.content
    checks, new_facts = [],[]
    for sym,cik in CONF["ciks"].items():
        vendor = VENDOR_SYMBOL.get(sym,sym)
        raw = get(sym,f"https://query1.finance.yahoo.com/v8/finance/chart/{vendor}?{query}")
        frame,audit = clean_prices(raw,sym,sessions)
        journal["checks"][sym]=audit
        checks.append(frame.assign(symbol=sym).reset_index())
        facts=[]
        for tag in TAGS:
            url=f"https://data.sec.gov/api/xbrl/companyconcept/CIK{cik:010d}/us-gaap/{tag}.json"
            facts.append(annual_rows(json.loads(get(f"{sym}.{tag}",url)),tag,cik,cutoff=CUTOFF))
        annual = combine_facts(*facts)
        new_facts.append(annual[(annual.fiscal_end=="2025-12-31") & (annual.filed>ANCHOR)].assign(symbol=sym))
    factors=[]
    for name,cols in [("five",["Mkt-RF","SMB","HML","RMW","CMA","RF"]),("mom",["Mom"])]:
        f,note=french(get(name,URLS[name]),cols)
        journal["source"][name]["vintage"]=note
        part=f.loc["2026-01-01":CUTOFF]
        if not np.isfinite(part).all().all() or part.isin([-99.99,-999]).any().any():
            raise ValueError("Missing factor input")
        factors.append(part/100)
    if not factors[0].index.equals(factors[1].index):
        raise ValueError("Factor and momentum dates differ")
    combined = pd.concat(new_facts,ignore_index=True)
    if set(combined.symbol)!=set(CONF["ciks"]) or len(combined)!=8:
        raise ValueError("Missing new original 10-K")
    for name,frame,index in [("price_checks.csv.gz",pd.concat(checks,ignore_index=True),False),
                             ("fundamentals.csv.gz",combined,False),
                             ("factors.csv.gz",factors[0].join(factors[1]),True)]:
        raw=frame.to_csv(index=index,float_format="%.14g",lineterminator="\n").encode()
        write_gz(dest/name,raw)
        journal["files"][name]={"sha256_uncompressed":sha(raw),"rows":len(frame)}
    dependencies=[P2/"data/prices.csv.gz",P2/"data/rates.csv.gz",HERE.parent/"data/prices.csv.gz",
                  HERE.parent/"data/fundamentals.csv.gz",P1/"supplement/inputs/factors.csv.gz"]
    import os
    journal["existing_dependencies"]={os.path.relpath(p,HERE):sha(p.read_bytes()) for p in dependencies}
    (dest/"manifest.json").write_text(json.dumps(journal,indent=2,sort_keys=True)+"\n")


def load(dest):
    m=json.loads((dest/"manifest.json").read_text())
    for name,meta in m["files"].items():
        if sha(gzip.decompress((dest/name).read_bytes()))!=meta["sha256_uncompressed"]:
            raise ValueError(f"Pinned reserved data changed: {name}")
    for name,digest in m["existing_dependencies"].items():
        if sha((HERE/name).read_bytes())!=digest:
            raise ValueError(f"Shared dependency changed: {name}")
    checks=pd.read_csv(dest/"price_checks.csv.gz",index_col="date",parse_dates=True)
    fresh=checks.pivot(columns="symbol",values="adjclose")
    old=pd.read_csv(HERE.parent/"data/prices.csv.gz",index_col="date",parse_dates=True)
    if pd.Timestamp(ANCHOR)!=fresh.index[0] or old.index[-1]!=fresh.index[0]:
        raise ValueError("Missing source overlap anchor")
    scale=old.iloc[-1] / fresh.iloc[0]
    prices=pd.concat([old,fresh.iloc[1:].multiply(scale,axis=1)]).sort_index(axis=1)
    if prices.isna().any().any() or (prices<=0).any().any():
        raise ValueError("Gap in bridge-linked bank prices")
    for sym in fresh:
        df=checks[checks.symbol==sym]
        err=(df.adjclose / df.adjclose.shift() - df.close / (df.close.shift()-df.dividend)).abs()
        if err.max()>0.0001 or len(df)!=len(fresh):
            raise ValueError(f"Reserved corporate action check failed: {sym}")
    facts=pd.concat([pd.read_csv(HERE.parent/"data/fundamentals.csv.gz"),
                     pd.read_csv(dest/"fundamentals.csv.gz")],ignore_index=True)
    old_f=pd.read_csv(P1/"supplement/inputs/factors.csv.gz",index_col="date",parse_dates=True)
    new_f=pd.read_csv(dest/"factors.csv.gz",index_col="date",parse_dates=True)
    if not new_f.index.equals(fresh.loc["2026-01-01":new_f.index[-1]].index):
        raise ValueError("French factors omit required session in primary interval")
    return prices, facts, pd.concat([old_f,new_f]),m


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--fetch",type=Path)
    a=p.parse_args()
    if a.fetch:
        fetch(a.fetch)
    prices,obs,factors,_=load(a.fetch or HERE/"data")
    print("Bank return cutoff",prices.index[-1].date(),"factor cutoff",factors.index[-1].date(),"total annual 10-K rows",len(obs))
