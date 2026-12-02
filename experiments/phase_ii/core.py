"""Shared, offline Phase II simulation. Phase I is imported from the pinned sibling directory."""
from __future__ import annotations

import json
from pathlib import Path
import sys

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
PHASE_ONE = HERE.parent / "multi_strategy"
sys.path.insert(0, str(PHASE_ONE))
from analytics import drawdown_stats, ratio, summarize, uncertainty
from engine import simulate
from run import dates_for, digest, known_rates, save, write_json
from strategies import targets_for_period

CFG = json.loads((HERE / "protocol.json").read_text())
BENCHMARKS = ("cash", "spy", "qqq", "tqqq")


def settings(spec, overrides=None, scaled=False):
    terms = CFG["engine"].copy()
    if not scaled and max(spec.get("cap", 1), spec.get("leverage", 1)) > 2:
        terms.update(CFG["three_x"])
    terms["shortable"] = [s for s in spec["symbols"] if s in {"SPY","QQQ","IWD","IWF"}]
    terms.update(overrides or {})
    return terms


class Market:
    def __init__(self, end):
        from signals_ii import build_signals
        self.prices = pd.read_csv(HERE/"data/prices.csv.gz",index_col="date",parse_dates=True).loc[:end]
        raw = pd.read_csv(HERE/"data/rates.csv.gz",index_col="date",parse_dates=True).annual_rate.loc[:end]
        self.rates = known_rates(raw,self.prices.index)
        grid = json.loads((HERE/"grid.json").read_text())
        self.specs = {s["id"]:s for s in grid}
        if len(self.specs) != len(grid):
            raise ValueError("Duplicate strategy ID")
        self.signals = {k:build_signals(self.prices,s) for k,s in self.specs.items()}
        if self.prices.index[-1] != pd.Timestamp(end):
            raise ValueError("missing specified last session")

    def index(self, start, end):
        return dates_for(self.prices,start,end)

    def available(self, key, index):
        symbols = self.specs[key]["symbols"]
        return (self.prices.loc[index,symbols].notna().all().all()
                and not self.signals[key].loc[:index[0]].dropna().empty)

    def account(self, key, index, *, delay=0, fees=None, scale=None):
        spec = self.specs[key]
        targets = targets_for_period(self.signals[key],spec,index)
        if scale is not None:
            targets = targets * scale
            gross = targets.abs().sum(axis=1,min_count=1)
            targets = targets.mul((2 / gross.where(gross != 0)).clip(upper=1).fillna(1),axis=0)
        if delay:
            targets = targets.shift(delay)
        terms = settings(spec,fees,scaled=scale is not None)
        panel = self.prices.loc[index,targets.columns]
        if panel.isna().any().any():
            raise ValueError(f"incomplete marks for {key}")
        return simulate(panel,targets,self.rates.reindex(index),terms)

    def controls(self, index, weight):
        weights = pd.DataFrame(np.nan,index=index,columns=["SPY"])
        period = index.to_series().dt.to_period("M")
        weights.loc[period.ne(period.shift()),"SPY"] = weight
        terms = settings({"symbols":["SPY"],"leverage":weight})
        return simulate(self.prices.loc[index,["SPY"]],weights,self.rates.loc[index],terms)


def return_panel(accounts):
    return pd.DataFrame({key:t[0].daily_return.iloc[1:] for key,t in accounts.items()})


def metrics(account, refs, terms):
    d,_,closed = account
    row = summarize(d,closed,refs,terms["initial_margin"],terms["maintenance_margin"],CFG["shock"])
    # The Phase I panel contained TQQQ and SH. Extend its look-through measures for SQQQ.
    w = d.iloc[1:].filter(regex="^weight_").rename(columns=lambda c:c[7:])
    multiple = pd.Series({s:{"TQQQ":3,"SQQQ":-3,"SH":-1}.get(s,1) for s in w})
    equivalent = w * multiple
    gross = equivalent.abs().sum(axis=1)
    row["mean_lookthrough_gross"] = gross.mean()
    row["peak_lookthrough_gross"] = gross.max()
    row["mean_lookthrough_net"] = equivalent.sum(axis=1).mean()
    row["cagr_excess_per_gross"] = ratio(row["excess_cagr_vs_cash"],gross.mean())
    row["margin_model_initial"] = terms["initial_margin"]
    row["mean_debit_to_nav"] = (-d.cash/d.equity).iloc[1:].clip(lower=0).mean()
    return row


def references(panel):
    return {k:panel[k] for k in BENCHMARKS if k in panel}


def metric_table(market, accounts, fees=None):
    refs = references(return_panel(accounts))
    rows = {k:metrics(v,refs,settings(market.specs[k],fees)) for k,v in accounts.items()}
    return pd.DataFrame.from_dict(rows,orient="index").rename_axis("strategy")


def feasibility(spec):
    if spec["leverage"] > 2 or spec.get("cap",1) > 2:
        return "hypothetical enhanced margin; account financing and collateral require verification"
    if spec.get("kind")=="hedge":
        return "conditional short; locate, borrow cost and collateral assumptions"
    if max(spec["leverage"],spec.get("cap",1),spec.get("positive_leverage",1)) > 1:
        return "financed ETF allocation; margin and fractional closing execution required"
    if {"TQQQ","SQQQ","SH"} & set(spec["symbols"]):
        return "involves leveraged/inverse fund eligibility and daily resetting exposures"
    return "long ETF or cash allocation; exact fractional closing fills assumed"


def save_ledgers(accounts, dest):
    dest.mkdir(exist_ok=True,parents=True)
    for i,name in enumerate(("daily","executions","closed_lots")):
        frames=[]
        for key,account in accounts.items():
            frame = account[i]
            if not len(frame):
                continue
            frame = frame.reset_index() if i==0 else frame.copy()
            frame.insert(0,"strategy",key)
            frames.append(frame)
        if frames:
            save(pd.concat(frames,ignore_index=True),dest/f"{name}.csv.gz")


def basic(market, index, dest, *, fees=None, delay=0, ledgers=False):
    accounts={k:market.account(k,index,fees=fees,delay=delay) for k in market.specs if market.available(k,index)}
    ret = return_panel(accounts)
    stats = metric_table(market,accounts,fees)
    stats["feasibility"] = [feasibility(market.specs[k]) for k in stats.index]
    save(stats,dest/"metrics.csv",index=True)
    save(ret,dest/"returns.csv.gz",index=True)
    if ledgers:
        save_ledgers(accounts,dest)
    return accounts,ret,stats


def snapshots():
    local = ["protocol.json","grid.json","signals_ii.py","core.py","study.py","diagnostics.py","budget_menu.py","budget_design.json","data/prices.csv.gz","data/rates.csv.gz"]
    dep = ["engine.py","analytics.py","run.py","strategies.py"]
    return {**{s:digest(HERE/s) for s in local},
            **{"phase_i/"+s:digest(PHASE_ONE/s) for s in dep}}
