"""Post-hoc concentration diagnostic that leaves each original bank out in turn."""
from pathlib import Path

import numpy as np
import pandas as pd

from study import ACTIVE, BANKS, CONF, HERE, BENCHMARKS, describe, dates_for, phase1_inputs, save, simulate_accounts


def rank_panels(scores, names, dates):
    names = sorted(names)
    panels = {n:pd.DataFrame(np.nan,index=dates,columns=names) for n in ["banks_equal","banks_mom","banks_hybrid","banks_profit"]}
    for stamp, rows in scores.groupby("decision"):
        rows = rows.set_index("symbol").loc[names]
        if rows[["momentum","profit_to_equity"]].isna().any().any():
            continue
        scores_here = {"banks_mom":rows.momentum,"banks_profit":rows.profit_to_equity,
                       "banks_hybrid":rows[["momentum","profit_to_equity"]].rank(method="average",pct=True).mean(axis=1)}
        panels["banks_equal"].loc[stamp] = 1/len(names)
        for key,values in scores_here.items():
            panels[key].loc[stamp] = 0
            panels[key].loc[stamp,values.sort_values(ascending=False,kind="stable").index[:2]] = 0.5
    return panels


def run(out):
    scores = pd.read_csv(out/"signal_sources.csv.gz",parse_dates=["decision"])
    banks = pd.read_csv(HERE/"data/prices.csv.gz",index_col="date",parse_dates=True)
    market,rates = phase1_inputs("2025-12-31")
    market = market.loc[banks.index,["SPY","QQQ","TQQQ"]].join(banks)
    dates = dates_for(market,*CONF["periods"]["examined"])
    refs = {k:pd.DataFrame({k.upper() if k!="cash" else "SPY":float(k!="cash")},index=banks.index) for k in BENCHMARKS}
    rows = []
    for excluded in ["none", *BANKS]:
        included = [s for s in BANKS if s != excluded]
        signals = {**rank_panels(scores,included,banks.index),**refs}
        ledger = simulate_accounts(market,rates,signals,dates,CONF["execution_scenarios"]["base"])
        _, stats = describe(ledger)
        stats = stats.loc[["banks_equal","banks_mom","banks_hybrid","banks_profit"],
                          ["cagr","max_drawdown","sharpe","excess_cagr_vs_banks_equal"]]
        rows.append(stats.assign(excluded=excluded).reset_index())
    result = pd.concat(rows,ignore_index=True)
    base = pd.read_csv(out/"metrics.csv").query("period=='examined' and scenario=='base'").set_index("strategy")
    no_drop = result[result.excluded=="none"].set_index("strategy")
    np.testing.assert_allclose(no_drop.cagr.to_numpy(float),base.loc[no_drop.index,"cagr"].to_numpy(float),atol=2e-10)
    save(result,out/"leave_one_bank_out.csv")
    return result


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output",type=Path,default=HERE/"results")
    print(run(parser.parse_args().output).query("excluded!='none'").groupby("strategy").excess_cagr_vs_banks_equal.agg(["min","max"]))
