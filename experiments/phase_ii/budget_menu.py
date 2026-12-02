"""Secondary low-exposure menu declared after seeing the historical grid's empty risky 10% band."""
import copy
import json

import pandas as pd

from core import BENCHMARKS, CFG, HERE, basic, save
from diagnostics import bands, frontier, metric_intervals, stress


def evaluate(market,index,base_metrics,dest):
    design=json.loads((HERE/"budget_design.json").read_text())
    subset=copy.copy(market)
    subset.specs={k:market.specs[k] for k in BENCHMARKS}
    subset.signals={k:market.signals[k] for k in BENCHMARKS}
    for key in design["sleeves"]:
        signal=market.signals[key]
        if key=="spy":
            month=signal.index.to_series().dt.to_period("M")
            signal=signal.where(month.ne(month.shift()),axis=0)
        for pct in design["capital_fractions"]:
            name=f"partial_{key}_{round(100*pct)}"
            subset.specs[name]={**market.specs[key],"id":name,"kind":"partial","leverage":pct}
            subset.signals[name]=signal*pct
    accounts,ret,extra=basic(subset,index,dest,ledgers=True)
    _,_,bad=basic(subset,index,dest/"adverse",fees=CFG["adverse_cost"])
    save(bad,dest/"adverse_metrics.csv",index=True)
    stress(accounts,dest)
    save(metric_intervals(ret),dest/"metric_intervals.csv")
    combined=pd.concat([base_metrics,extra.drop(index=list(BENCHMARKS))])
    save(combined,dest/"combined_metrics.csv",index=True)
    save(frontier(combined),dest/"expanded_pareto.csv")
    best=bands(combined)
    save(best,dest/"expanded_bands.csv")
    return combined,best
