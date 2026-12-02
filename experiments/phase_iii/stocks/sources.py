"""Pin used public quotations, original 10-K observations and roster changes."""
import argparse
import concurrent.futures
import hashlib
import json
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
P2 = HERE.parents[1] / "phase_ii"
DATA = HERE / "data"
INITIAL = {
    "XLC":"DIS VZ", "XLY":"HD MCD NKE", "XLP":"KO PG WBA WMT",
    "XLE":"CVX", "XLF":"AXP GS JPM TRV", "XLV":"AMGN JNJ MRK UNH",
    "XLI":"BA CAT HON MMM", "XLK":"AAPL CRM CSCO IBM INTC MSFT V", "XLB":"DOW"}
EVENTS = [
    ("2024-02-26","WBA","AMZN","XLY","https://press.spglobal.com/2024-02-20-Amazon-com-Set-to-Join-Dow-Jones-Industrial-Average-Uber-to-Join-Dow-Jones-Transportation-Average"),
    ("2024-11-08","INTC","NVDA","XLK","https://press.spglobal.com/2024-11-01-NVIDIA-and-Sherwin-Williams-Set-to-Join-Dow-Jones-Industrial-Average-Vistra-to-Join-Dow-Jones-Utility-Average"),
    ("2024-11-08","DOW","SHW","XLB","https://press.spglobal.com/2024-11-01-NVIDIA-and-Sherwin-Williams-Set-to-Join-Dow-Jones-Industrial-Average-Vistra-to-Join-Dow-Jones-Utility-Average"),
    ("2026-06-29","VZ","GOOGL","XLC","https://press.spglobal.com/2026-06-23-Alphabet-Set-to-Join-and-Honeywell-International-to-Remain-in-Dow-Jones-Industrial-Average")]
INITIAL_URL = "https://www.sec.gov/Archives/edgar/data/1041130/000119312520321524/d41971dn30d.htm"
CIKS = dict(zip("AAPL AMGN AMZN AXP BA CAT CRM CSCO CVX DIS DOW GOOGL GS HD HON IBM INTC JNJ JPM KO MCD MMM MRK MSFT NKE NVDA PG SHW TRV UNH V VZ WBA WMT".split(), [320193,318154,1018724,4962,12927,18230,1108524,858877,93410,1744489,1751788,1652044,886982,354950,773840,51143,50863,200406,19617,21344,63908,66740,310158,789019,320187,1045810,80424,89800,86312,731766,1403161,732712,1618921,104169]))
CALENDAR = pd.read_csv(P2/"data/prices.csv.gz",usecols=["date"],parse_dates=["date"]).date
DATES = pd.DatetimeIndex(CALENDAR[CALENDAR.between("2020-08-27","2026-11-30")], name="date")


def members(day):
    result = {s:g for g,names in INITIAL.items() for s in names.split()}
    if pd.Timestamp(day) >= pd.Timestamp("2023-03-20"):
        result["V"] = "XLF"
    for date,old,new,group,_ in EVENTS:
        if pd.Timestamp(day) >= pd.Timestamp(date):
            del result[old]
            result[new] = group
    assert len(result) == 30
    return dict(sorted(result.items()))


def dump(df, path, index=False):
    compression = {"method":"gzip","mtime":0} if path.suffix == ".gz" else None
    df.to_csv(path,index=index,float_format="%.12g",compression=compression,lineterminator="\n")


def get(url):
    from curl_cffi import requests
    for i in range(4):
        try:
            r=requests.get(url,timeout=30, impersonate="chrome",headers={"User-Agent":"Financial Research research@public.example.org"} if "data.sec.gov" in url else {})
            r.raise_for_status()
            return r.content
        except Exception:
            if i==3: raise
            time.sleep(1.1*(i+1))


def original_facts(s, raw):
    obj=json.loads(raw)
    assert obj["cik"] == CIKS[s]
    parts=[]
    for tag in ["NetIncomeLoss","Assets"]:
        rows=[]
        for rec in obj["facts"]["us-gaap"].get(tag,{}).get("units",{}).get("USD",[]):
            if rec["form"]!="10-K" or not ("2017-01-01"<=rec["end"]<=rec["filed"]<="2026-11-30"):continue
            if not 1 <= (pd.Timestamp(rec["filed"])-pd.Timestamp(rec["end"])).days <= 130:continue
            if tag=="NetIncomeLoss" and not 348 <= (pd.Timestamp(rec["end"])-pd.Timestamp(rec["start"])).days <= 382:continue
            rows.append((rec["end"],rec["filed"],rec["accn"],rec["val"]))
        p=pd.DataFrame(rows,columns=["fiscal_end","filed","accession",tag]).drop_duplicates()
        if p.duplicated(["fiscal_end","filed","accession"]).any():raise ValueError(f"ambiguous {s}/{tag}")
        parts.append(p)
    out=parts[0].merge(parts[1],on=["fiscal_end","filed","accession"],validate="1:1")
    out=out.sort_values(["fiscal_end","filed"]).drop_duplicates("fiscal_end").assign(symbol=s)
    if (out.Assets<=0).any():raise ValueError(s)
    return out


def fetch(item):
    kind,s=item
    if kind=="facts":
        url=f"https://data.sec.gov/api/xbrl/companyfacts/CIK{CIKS[s]:010d}.json"
        raw=get(url)
        frame=original_facts(s,raw)
    elif s=="WBA":
        url="https://api.stockanalysis.com/api/symbol/s/WBA/history?range=10Y&period=Daily"
        import requests
        response=requests.get(url,timeout=30,headers={"User-Agent":"Mozilla/5.0"})
        response.raise_for_status()
        raw=response.content
        frame=pd.DataFrame(json.loads(raw)["data"]).rename(columns={"t":"date","c":"close","a":"adjusted","v":"volume"})
        frame["date"]=pd.to_datetime(frame.date)
        frame=frame.set_index("date")[["close","adjusted","volume"]].sort_index().assign(symbol=s)
        frame=frame.loc[DATES.min():"2024-03-04"]
    else:
        url=f"https://query1.finance.yahoo.com/v8/finance/chart/{s}?period1=1598486400&period2=1796083200&interval=1d&events=div%2Csplits%2CcapitalGains"
        raw=get(url)
        result=json.loads(raw)["chart"]["result"][0]
        if (result["meta"]["symbol"],result["meta"]["currency"]) != (s,"USD"): raise ValueError(s)
        dates=pd.to_datetime(result["timestamp"],unit="s",utc=True).tz_convert("America/New_York").tz_localize(None).normalize()
        q=result["indicators"]["quote"][0]
        frame=pd.DataFrame({"close":q["close"],"adjusted":result["indicators"]["adjclose"][0]["adjclose"],"volume":q["volume"],"symbol":s},index=dates)
        frame.index.name="date"
        frame=frame.loc[DATES.min():DATES.max()]
    if kind=="quote":
        expected=DATES[DATES<=("2024-03-04" if s=="WBA" else DATES.max())]
        if not frame.index.equals(expected) or not (frame[["close","adjusted","volume"]]>0).all().all():raise ValueError(f"Missing observed prices {s}: {expected.difference(frame.index)} {frame.isna().sum()}")
        frame=frame.reset_index()
    return kind,s,frame,{"url":url,"raw_sha256":hashlib.sha256(raw).hexdigest(),"rows":len(frame)}


def main():
    parser=argparse.ArgumentParser();parser.add_argument("--download",action="store_true")
    args=parser.parse_args()
    manifest=DATA/"manifest.json"
    if not args.download:
        for name,digest in json.loads(manifest.read_text())["files"].items():
            if hashlib.sha256((DATA/name).read_bytes()).hexdigest()!=digest:raise ValueError(name)
        return
    from concurrent.futures import ThreadPoolExecutor
    todo=[("quote",s) for s in sorted(set(CIKS)|set(INITIAL)|{"SPY"})]+[("facts",s) for s in sorted(CIKS)]
    sources={}; frames={"facts":[],"quote":[]}
    with ThreadPoolExecutor(max_workers=3) as pool:
        for kind,s,frame,details in pool.map(fetch,todo):
            sources[kind+"."+s]=details;frames[kind].append(frame)
    for kind,items in frames.items():
        df=pd.concat(items,ignore_index=True).sort_values(["symbol","date" if kind=="quote" else "fiscal_end"])
        dump(df,DATA/(kind+".csv.gz"))
    red=pd.DataFrame(EVENTS,columns=["date","removed","added","sector","source"])
    dump(red,DATA/"changes.csv")
    dump(pd.DataFrame(members("2020-10-31").items(),columns=["symbol","sector"]),DATA/"initial.csv")
    files={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in (DATA/x for x in ["quote.csv.gz","facts.csv.gz","initial.csv","changes.csv"])}
    manifest.write_text(json.dumps({"downloaded_utc":datetime.now(timezone.utc).isoformat(),"initial_roster":INITIAL_URL,"files":files,"sources":sources},indent=2)+"\n")

if __name__=="__main__": main()
