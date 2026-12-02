"""Two-stage descriptive allocation/timing attribution using frozen prior-average ETF weights."""
import argparse
import json
from pathlib import Path
import sys

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
from core import Market, PHASE_ONE, digest, metrics, references, return_panel, save, settings, simulate

DESIGN = json.loads((HERE/'design.json').read_text())


def identity():
    files = [HERE/'design.json', HERE/'attribution.py', ROOT/'grid.json', ROOT/'protocol.json',
             ROOT/'signals_ii.py',ROOT/'core.py',ROOT/'data/prices.csv.gz',ROOT/'data/rates.csv.gz']
    return {**{str(f.relative_to(ROOT)):digest(f) for f in files},
            **{f'phase_one/{name}':digest(PHASE_ONE/name) for name in ('engine.py','strategies.py','analytics.py','run.py')}}


def mean_weights(daily):
    x = daily.filter(regex=r'^weight_').iloc[1:].rename(columns=lambda c:c[7:])
    if x.empty or not np.isfinite(x).all().all():
        raise ValueError('incomplete calibration weights')
    return {str(k):float(v) for k,v in x.mean().items()}


def lock(out):
    m = Market(max(window['fit_end'] for window in DESIGN['comparisons']))
    rows = []
    for window in DESIGN['comparisons']:
        idx = m.index(window['fit_start'],window['fit_end'])
        if idx[-1] >= pd.Timestamp(window['evaluation_start']):
            raise ValueError('fit overlaps evaluation')
        for name in DESIGN['candidates']:
            daily = m.account(name,idx)[0]
            w = mean_weights(daily)
            rows.append(dict(period=window['id'], candidate=name, fit_first=str(idx[1].date()),
                             fit_last=str(idx[-1].date()), fit_sessions=len(idx)-1,
                             weights=w, residual_cash=1-sum(w.values())))
    body = json.dumps({'identity':identity(),'controls':rows},indent=2,sort_keys=True,allow_nan=False)+'\n'
    path = out/'weights.json'
    if path.exists() and path.read_text() != body:
        raise ValueError('existing controls differ; use a separate output directory for a new run')
    path.write_text(body)
    sha = digest(path)
    (out/'weights.sha256').write_text(sha+'  weights.json\n')
    print('Frozen control weights',sha)


def static_targets(index,weights):
    out = pd.DataFrame(np.nan,index=index,columns=list(weights))
    months = index.to_series().dt.to_period('M')
    out.loc[months.ne(months.shift())] = np.array(list(weights.values()))
    return out


def evaluate(out,period):
    path = out/'weights.json'
    if digest(path)!=(out/'weights.sha256').read_text().split()[0]:
        raise ValueError('frozen weights checksum mismatch')
    saved = json.loads(path.read_text())
    if identity()!=saved['identity']:
        raise ValueError('registered methods or pinned data identities changed')
    window = next(x for x in DESIGN['comparisons'] if x['id']==period)
    m = Market(window['evaluation_end'])
    index = m.index(window['evaluation_start'],window['evaluation_end'])
    refs = references(return_panel({name:m.account(name,index) for name in ['cash','spy','qqq','tqqq']}))
    output = []
    returns = {}
    for record in saved['controls']:
        if record['period']!=period:
            continue
        name = record['candidate']
        w = record['weights']
        if pd.Timestamp(record['fit_last']) > index[0] or list(sorted(w))!=list(sorted(m.specs[name]['symbols'])):
            raise ValueError('invalid control fit clock or instruments')
        t = static_targets(index,w)
        terms = settings(m.specs[name])
        control = simulate(m.prices.loc[index,t.columns],t,m.rates.loc[index],terms)
        candidate = m.account(name,index)
        a,b = metrics(candidate,refs,terms), metrics(control,refs,terms)
        row = dict(period=period,candidate=name,first=str(index[1].date()),last=str(index[-1].date()),sessions=len(index)-1,
                   fit_end=record['fit_last'], static_cash_weight=record['residual_cash'])
        for field in DESIGN['statistics']:
            row['dynamic_'+field] = a[field]
            row['static_'+field] = b[field]
            row['dynamic_minus_static_'+field] = a[field]-b[field]
        output.append(row)
        returns[name+'_dynamic'] = candidate[0].daily_return.iloc[1:]
        returns[name+'_static'] = control[0].daily_return.iloc[1:]
    save(pd.DataFrame(output),out/(period+'_comparison.csv'))
    save(pd.DataFrame(returns),out/(period+'_returns.csv.gz'),index=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('phase',choices=['lock','evaluate'])
    parser.add_argument('--period',choices=['examined','reserved'])
    parser.add_argument('--output',type=Path, default=HERE)
    args = parser.parse_args()
    args.output.mkdir(parents=True,exist_ok=True)
    if args.phase=='lock':
        lock(args.output)
    elif args.period is None:
        parser.error('--period required for evaluation')
    else:
        evaluate(args.output,args.period)
