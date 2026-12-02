"""Audit the generated Phase II accounts, selection clock, comparisons and constraints."""
from __future__ import annotations

import argparse
import json

import numpy as np
import pandas as pd
from core import CFG, HERE, Market, known_rates, snapshots
from audit_ledgers import account as verify_account


def read(path,name,**kwargs):
    return pd.read_csv(path/name,**kwargs)


def verify(output):
    lock=json.loads((output/"locked.json").read_text())
    assert lock["identities"]==snapshots()
    prices=read(HERE/"data","prices.csv.gz",index_col="date",parse_dates=True)
    rates=read(HERE/"data","rates.csv.gz",index_col="date",parse_dates=True).annual_rate
    rates=known_rates(rates,prices.index)
    market=Market(CFG["reserved"][1])
    n_accounts=observations=executions=matches=0
    for path in [output/"history",output/"crisis",output/"reserved",output/"history"/"budget_menu",output/"reserved"/"budget_menu",*sorted((output/"nested").glob("2*"))]:
        if not path.is_dir(): continue
        daily=read(path,"daily.csv.gz",parse_dates=["date"])
        fills=read(path,"executions.csv.gz",parse_dates=["signal_date","date"])
        closed=read(path,"closed_lots.csv.gz",parse_dates=["entry_date","exit_date"])
        nested=path.parent.name=="nested"
        m=read(path,"metrics.csv",index_col="selection_group" if nested else "strategy")
        panel=read(path,"returns.csv.gz",index_col="date",parse_dates=True)
        for key,x in daily.groupby("strategy"):
            d=x.set_index("date")
            if nested:
                selected=lock["nested_choices"][path.name][key]
                replay=market.account(selected["id"],d.index,scale=selected["scale"])
            elif key.startswith("partial_"):
                sleeve,percent=key.removeprefix("partial_").rsplit("_",1)
                scale=int(percent)/100
                replay=market.controls(d.index,scale) if sleeve=="spy" else market.account(sleeve,d.index,scale=scale)
            else:
                replay=market.account(key,d.index)
            # At 12 significant CSV digits, individually sub-cent rounding errors on large
            # signed settlements can accumulate near a zero cash balance. Confirm every
            # published fill/lot field first, then independently settle unrounded fills.
            for published,raw in [(fills,replay[1]),(closed,replay[2])]:
                printed=published.loc[published.strategy==key,raw.columns].reset_index(drop=True)
                pd.testing.assert_frame_equal(printed,raw.reset_index(drop=True),check_dtype=False,
                                              rtol=5.1e-12,atol=1e-12)
            check=verify_account(key,d,replay[1],replay[2],
                                 prices,rates,CFG["engine"],m.loc[key])
            n_accounts+=1; observations+=check[0];executions+=check[1];matches+=check[2]
            np.testing.assert_allclose(d.daily_return.iloc[1:],panel[key],atol=1e-10)
    inner=read(output/"nested","inner_validation.csv")
    assert ((inner.fit_last<inner.validation_year)&(inner.validation_year<inner.outer_start)).all()
    reserved=read(output/"reserved","metrics.csv",index_col="strategy")
    for (year,group),g in inner.groupby(["outer_start","selection_group"]):
        scores=g.groupby("candidate").active_log_growth.mean()
        winner=sorted(scores.index,key=lambda s:(-scores[s],s))[0]
        assert winner==lock["nested_choices"][str(year)][group]["id"]
    matched=read(output/"reserved","risk_matched.csv")
    for r in matched.itertuples():
        assert r.tenths==lock["reserved_controls"][r.strategy][r.matching_dimension]["tenths"]
    grid=json.loads((HERE/"grid.json").read_text())
    assert set(reserved.index)=={s["id"] for s in grid}
    primary=read(output/"reserved","primary_tests.csv")
    assert set(primary.strategy)==set(CFG["primary"])
    assert primary.max_t_one_sided_adjusted_p.between(0,1).all()
    for r in read(output/"reserved","locked_bands.csv").itertuples():
        assert r.locked_choice==lock["prior_band_choices"][r.historical_band]
        np.testing.assert_allclose(r.reserved_max_drawdown,reserved.loc[r.locked_choice,"max_drawdown"])
    print(f"Verified {n_accounts} ETF accounts, {observations:,} daily returns, {executions:,} simulated executions, {matches:,} closed lot matches and the frozen selection clocks.")


if __name__=="__main__":
    from pathlib import Path
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output",type=Path,default=HERE/"results")
    verify(parser.parse_args().output)
