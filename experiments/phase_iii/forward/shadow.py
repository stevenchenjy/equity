"""Registered Nasdaq shadow ledger. Only collect fetches public observations."""
import argparse
import csv
from datetime import date, datetime, time, timedelta, timezone
import fcntl
import gzip
import hashlib
import io
import json
import math
import os
from pathlib import Path
import sys
import tempfile
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
EXP = HERE.parents[1]
COMMIT = 'bec14263ad312e4f836ae96f5ac3c597c7b09ae3'
REGISTERED = datetime.fromisoformat('2026-12-01T22:37:06-05:00')
SPEC_HASH = '31993efdb1a4a5374bd0032f279222d0af2e2ad4ebdfed0feb0efe200e47b4a2'
SPEC = json.loads((HERE/'specification.json').read_text())
NY = ZoneInfo('America/New_York')
SYMS = ['QQQ','TQQQ','SQQQ','SPY']
FUNDS = ['nasdaq_126', *SPEC['benchmarks']]
FED = 'https://www.federalreserve.gov/datadownload/Output.aspx?rel=H15&series=bf17364827e38702b42a58cf8eaa3f78&lastobs=&from=&to=&filetype=csv&label=include&layout=seriescolumn'
sys.path.insert(0, str(EXP/'phase_ii'))
sys.path.insert(0, str(EXP))
from signals_ii import build_signals
from multi_strategy.engine import simulate, _orders

ANCHOR = date.fromisoformat(SPEC['calendar']['expected_anchor'])
LAST = date.fromisoformat(SPEC['checkpoints']['126'])
HOLIDAYS = {date.fromisoformat(s) for s in SPEC['calendar']['holidays']}
EARLY = {date.fromisoformat(s) for s in SPEC['calendar']['early_closes']}


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def serialized(obj):
    return (json.dumps(obj,sort_keys=True,separators=(',',':'),allow_nan=False)+'\n').encode()


def wall():
    return datetime.now(timezone.utc)


def session(d):
    return d.weekday()<5 and d not in HOLIDAYS


def next_session(d):
    d += timedelta(days=1)
    while not session(d):
        d += timedelta(days=1)
    return d


def at(d,hour,minute=0):
    return datetime.combine(d,time(hour,minute),NY)


def earliest(d):
    return at(d,14 if d in EARLY else 17)


def on_time(d, observed):
    return observed < at(next_session(d),9,30)


def schedule():
    out = [ANCHOR]
    while out[-1]<LAST:
        out.append(next_session(out[-1]))
    return out


def verify_registration():
    if sha((HERE/'specification.json').read_bytes())!=SPEC_HASH:
        raise ValueError('registered specification integrity failure')
    for name, digest in SPEC['source_sha256'].items():
        if sha((EXP/name).read_bytes())!=digest:
            raise ValueError(f'frozen dependency changed: {name}')
    planned = schedule()
    if not at(ANCHOR,16)<REGISTERED<at(planned[1],9,30):
        raise ValueError('registration no longer agrees with the business calendar')
    if any(str(planned[int(n)])!=d for n,d in SPEC['checkpoints'].items()):
        raise ValueError('checkpoint calendar discrepancy')


def atomic(path, raw, *, immutable=False):
    path.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent,delete=False,prefix='.stage-') as fh:
        tmp = Path(fh.name)
        fh.write(raw)
        fh.flush()
        os.fsync(fh.fileno())
    try:
        if immutable:
            os.chmod(tmp,0o444)
            try:
                os.link(tmp,path)
            except FileExistsError:
                if path.read_bytes()!=raw:
                    raise ValueError(f'append-only collision: {path}')
        else:
            os.replace(tmp,path)
        descriptor = os.open(path.parent,os.O_RDONLY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
    finally:
        tmp.unlink(missing_ok=True)


def source_urls(prev,day):
    q = urlencode(dict(period1=int(at(prev,0).timestamp()),period2=int(at(day+timedelta(days=1),0).timestamp()),
                       interval='1d',events='div,splits,capitalGains'))
    return {**{s:f'https://query1.finance.yahoo.com/v8/finance/chart/{s}?{q}' for s in SYMS},'H15':FED}


def fetch(state,prev,day):
    from curl_cffi import requests
    sources = {}
    for key,url in source_urls(prev,day).items():
        response = requests.get(url,impersonate='chrome',timeout=20)
        response.raise_for_status()
        raw = response.content
        h = sha(raw)
        captured = wall().isoformat()
        atomic(state/'sources'/(h+'.gz'),gzip.compress(raw,mtime=0),immutable=True)
        sources[key] = dict(sha256=h,url=url,observed_utc=captured)
    return sources


def extract(state,sources,prev,day):
    required = source_urls(prev,day)
    if set(required)!=set(sources):
        raise ValueError('incomplete public source set')
    ratios = {}
    for key,url in required.items():
        ref = sources[key]
        if ref['url']!=url or len(ref['sha256'])!=64:
            raise ValueError('unexpected source identity')
        raw = gzip.decompress((state/'sources'/(ref['sha256']+'.gz')).read_bytes())
        if sha(raw)!=ref['sha256']:
            raise ValueError('retained public input hash mismatch')
        if key=='H15':
            rows = csv.reader(io.StringIO(raw.decode('utf-8-sig')))
            col = next(r for r in rows if r and r[0]=='Time Period').index('RIFLGFCM03_N.B')
            choices = [(r[0],float(r[col])/100) for r in rows if r and
                       str(day-timedelta(days=15))<=r[0]<=str(day-timedelta(days=7)) and r[col] not in {'','ND'}]
            if not choices or not all(math.isfinite(v) and -0.05<=v<=.30 for _,v in choices):
                raise ValueError('missing, stale or invalid eligible Treasury observation')
            rate_date,rate = max(choices)
            continue
        response = json.loads(raw)['chart']
        if response['error'] is not None or len(response['result'])!=1:
            raise ValueError(f'{key}: invalid chart')
        chart = response['result'][0]
        meta = chart['meta']
        if (meta['symbol'],meta['currency'],meta['instrumentType'],meta['exchangeTimezoneName'])!=(key,'USD','ETF','America/New_York'):
            raise ValueError(f'{key}: unexpected instrument')
        dates = [datetime.fromtimestamp(t,NY).date() for t in chart['timestamp']]
        if dates!=[prev,day]:
            raise ValueError(f'{key}: expected exchange sessions {prev}, {day}, received {dates}')
        a,b = chart['indicators']['adjclose'][0]['adjclose']
        quote = chart['indicators']['quote'][0]
        if not all(x is not None and math.isfinite(x) and x>0 for x in [a,b,*quote['close'],*quote['volume']]):
            raise ValueError(f'{key}: missing or invalid finalized daily bar')
        actions = chart.get('events',{})
        if set(actions)-{'dividends','splits','capitalGains'}:
            raise ValueError(f'{key}: unrecognized corporate action')
        distribution = sum(e['amount'] for k in ['dividends','capitalGains'] for e in actions.get(k,{}).values()
                           if datetime.fromtimestamp(e['date'],NY).date()==day)
        expected = quote['close'][1]/(quote['close'][0]-distribution)
        if abs(b/a-expected)>0.003:
            raise ValueError(f'{key}: daily adjusted return inconsistent with supplied corporate actions')
        ratios[key]=b/a
    return ratios,{'date':rate_date,'annual_rate':rate}


def safe(x):
    if pd.isna(x):
        return None
    if isinstance(x,(pd.Timestamp,datetime,date)):
        return x.isoformat()[:10]
    return x.item() if isinstance(x,np.generic) else x


def fund_columns(key):
    return {'nasdaq_126':['QQQ','TQQQ','SQQQ'],'cash':['SPY'],'static_scaled_qqq':['QQQ']} .get(key,[key.upper()])


def compile_records(state, inputs):
    """Replay immutable inputs in calendar order, always using the previous sealed order."""
    if not inputs:
        return []
    prefix = pd.read_csv(EXP/'phase_ii/data/prices.csv.gz',index_col='date',parse_dates=True)[SYMS].tail(160)
    days = [date.fromisoformat(e['session']) for e in inputs]
    if days!=schedule()[:len(days)]:
        raise ValueError('ledger sessions must form an uninterrupted calendar prefix')
    prev = prefix.index[-1].date()
    linked = prefix.iloc[-1].copy()
    tape = []
    for d,e in zip(days,inputs):
        sealed = datetime.fromisoformat(e['sealed_utc'])
        acquired = [datetime.fromisoformat(v['observed_utc']) for v in e['sources'].values()]
        if sealed<REGISTERED or sealed<earliest(d) or min(acquired)<earliest(d) or max(acquired)>sealed:
            raise ValueError('source or seal time outside admissible window')
        ratios, rate = extract(state,e['sources'],prev,d)
        linked = linked * pd.Series(ratios)
        tape.append(dict(session=str(d),sources=e['sources'],sealed_utc=e['sealed_utc'],
                         observed_timely=on_time(d,sealed),marks=linked.to_dict(),cash_rate=rate))
        prev = d
    idx = pd.DatetimeIndex(days,name='date')
    current = pd.DataFrame([e['marks'] for e in tape],index=idx)
    full = pd.concat([prefix,current])
    signal = build_signals(full,SPEC['nasdaq_rule'])
    rates = pd.Series([e['cash_rate']['annual_rate'] for e in tape],index=idx)
    entries = [{**e,'specification_sha256':SPEC_HASH,'registration_commit':COMMIT,'accounts':{}} for e in tape]
    for key in FUNDS:
        symbols = fund_columns(key)
        p = current[symbols]
        targets = pd.DataFrame(np.nan,columns=symbols,index=idx)
        initialized = False
        for i,(day,e) in enumerate(zip(days,tape)):
            if not e['observed_timely']:
                continue
            if key=='nasdaq_126':
                # An untimely inception waits for the next weekly observation.
                s = signal.loc[:idx[i]].dropna().iloc[-1] if i==0 else signal.loc[idx[i]]
                if s.notna().all():
                    targets.iloc[i] = s.reindex(symbols)*SPEC['allocation']
            elif not initialized or (key=='static_scaled_qqq' and day.month!=days[max(i-1,0)].month):
                targets.iloc[i] = 0 if key=='cash' else SPEC['allocation'] if key=='static_scaled_qqq' else 1
            initialized = True
        terms = SPEC['account_settings']
        daily, fills, closed = simulate(p,targets,rates,terms)
        grouped = {date:frame for date,frame in fills.groupby('date')}
        held = np.zeros(len(symbols))
        for i,item in enumerate(entries):
            day = idx[i]
            target = targets.iloc[i]
            price = p.iloc[i].to_numpy()
            row = daily.iloc[i]
            executions = []
            if day in grouped:
                for fill in grouped[day].to_dict('records'):
                    sign = 1 if fill['side']=='buy' else -1
                    held[symbols.index(fill['symbol'])] += sign*fill['units']
                    executions.append({**{k:safe(v) for k,v in fill.items()},
                                       'order_id':f'{key}/{days[i-1]}/{fill["symbol"]}',
                                       'observation_quality':'timely' if item['observed_timely'] else 'late_mark_of_precommitted_simulation'})
            orders=[]
            if not target.isna().all() and days[i]<LAST:
                reductions,adds,*_ = _orders(target.to_numpy(),held,price,row.equity,np.zeros(len(symbols),bool),terms['max_gross'])
                for j,s in enumerate(symbols):
                    if reductions[j] != 0 or adds[j] != 0:
                        orders.append(dict(id=f'{key}/{days[i]}/{s}',symbol=s,unit_reduction=reductions[j],
                                           dollar_increase=adds[j],eligible_close=str(next_session(days[i]))))
            derived = dict(signal=target.to_dict() if target.notna().all() else None,orders=orders,
                           executions=executions,units=dict(zip(symbols,held.tolist())),
                           state={k:safe(v) for k,v in row.items()})
            if str(i) in SPEC['checkpoints']:
                r=daily.daily_return.iloc[1:i+1]
                nav=daily.equity.iloc[:i+1]
                cash = ((rates.iloc[1:i+1]) * idx.to_series().diff().dt.days.iloc[1:i+1]/365)
                excess=r-cash
                derived['checkpoint']=dict(session=i,net_return=nav.iloc[-1]/nav.iloc[0]-1,
                    vol_ann=r.std()*np.sqrt(252),drawdown=(1-nav/nav.cummax()).max(),
                    sharpe=safe(excess.mean()/excess.std()*np.sqrt(252)) if excess.std()>1e-12 else None,
                    turnover=daily.turnover.iloc[1:i+1].sum(),execution_cost_usd=daily.transaction_cost.iloc[1:i+1].sum(),
                    traded_notional_usd=float(fills.loc[fills.date<=day,'notional'].sum()),fills=int((fills.date<=day).sum()),
                    timely_sessions=sum(z['observed_timely'] for z in tape[1:i+1]),
                    late_session_dates=[z['session'] for z in tape[1:i+1] if not z['observed_timely']])
            item['accounts'][key]=derived
    for prior,item in zip(entries,entries[1:]):
        for key in FUNDS:
            committed = {o['id'] for o in prior['accounts'][key]['orders']}
            for fill in item['accounts'][key]['executions']:
                if fill['order_id'] not in committed:
                    raise ValueError(f'unevidenced simulated execution: {fill["order_id"]}')
    for item in entries:
        if 'checkpoint' in item['accounts']['nasdaq_126']:
            c=item['accounts']['nasdaq_126']['checkpoint']
            c['excess_total_return']={k:c['net_return']-item['accounts'][k]['checkpoint']['net_return'] for k in SPEC['benchmarks']}
    return entries


def envelope(record,parent):
    data={**record,'previous_sha256':parent}
    return {'sha256':sha(serialized(data)),'record':data}


def read_chain(state):
    """Check the chain and its persisted high-water mark, and fully recompute each record."""
    paths=sorted((state/'ledger').glob('*.json'))
    old=[json.loads(p.read_text()) for p in paths]
    for p,env in zip(paths,old):
        if p.name!=env['record']['session']+'.json':
            raise ValueError('ledger file/date mismatch')
    anchor=state/'head.json'
    if anchor.exists():
        h=json.loads(anchor.read_text())
        if len(old)<h['count'] or not h['count'] or old[h['count']-1]['sha256']!=h['sha256']:
            raise ValueError('chain truncation or anchor mismatch')
    prev=SPEC_HASH
    for actual,replayed in zip(old,compile_records(state,[e['record'] for e in old])):
        wrapped=envelope(replayed,prev)
        if serialized(wrapped)!=serialized(actual):
            raise ValueError('ledger replay or hash mismatch')
        prev=wrapped['sha256']
    return old


def pin_head(state,old):
    if old:
        atomic(state/'head.json',serialized({'count':len(old),'sha256':old[-1]['sha256']}))


def summary(old,now):
    planned=schedule()
    n=len(old)
    first=planned[n] if n<len(planned) else None
    return dict(as_of=now.isoformat(),registration_commit=COMMIT,spec_sha256=SPEC_HASH,
                registered_at=REGISTERED.isoformat(),first_eligible=str(planned[1]),
                first_eligible_open=at(planned[1],9,30).isoformat(),record_count=n,
                completed_sessions=max(n-1,0),timely_sessions=sum(e['record']['observed_timely'] for e in old[1:]),
                next_record=str(first) if first else None,earliest_collect=earliest(first).isoformat() if first else None,
                checkpoint_dates=SPEC['checkpoints'],last_record=old[-1]['sha256'] if old else None)


def collect(state):
    state.mkdir(parents=True,exist_ok=True)
    with (state/'collector.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        old=read_chain(state)
        pin_head(state,old)
        for d in schedule()[len(old):]:
            if wall()<earliest(d):
                break
            prev=date.fromisoformat(old[-1]['record']['session']) if old else date(2026,11,30)
            sources=fetch(state,prev,d)
            seal=wall()
            item=dict(session=str(d),sources=sources,sealed_utc=seal.isoformat())
            all_inputs=[x['record'] for x in old]+[item]
            new=compile_records(state,all_inputs)[-1]
            # A clock crossing during replay invalidates timely decisions. Rebuild before sealing.
            if new['observed_timely'] and not on_time(d,wall()):
                item['sealed_utc']=wall().isoformat()
                new=compile_records(state,all_inputs)[-1]
            env=envelope(new,old[-1]['sha256'] if old else SPEC_HASH)
            atomic(state/'ledger'/(str(d)+'.json'),serialized(env),immutable=True)
            old.append(env)
            pin_head(state,old)
        result=summary(old,wall())
        atomic(state/'status.json',serialized(result))
        return result


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('action',choices=['collect','verify'])
    ap.add_argument('--state',type=Path,default=Path.home()/'Library/Application Support/EquityNasdaqShadow/state')
    a=ap.parse_args()
    verify_registration()
    result=collect(a.state) if a.action=='collect' else summary(read_chain(a.state),wall())
    print(json.dumps(result,indent=2))


if __name__=='__main__':
    main()
