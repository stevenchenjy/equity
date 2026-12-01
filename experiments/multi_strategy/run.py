"""Reproduce the offline experiment in two chronological phases."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd

from analytics import annual_sharpe, calendar_returns, drawdown_stats, frontier, summarize, uncertainty
from engine import simulate
from strategies import evaluate_signals, targets_for_period

HERE = Path(__file__).resolve().parent
CONFIG = json.loads((HERE / "protocol.json").read_text())
BASELINES = ("cash", "spy", "qqq", "tqqq")


def save(frame, path, index=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    options = {"method":"gzip","mtime":0,"compresslevel":6} if path.suffix == ".gz" else None
    frame.to_csv(path, index=index, compression=options, float_format="%.12g", lineterminator="\n")


def write_json(data, path):
    path.write_text(json.dumps(data, indent=2, sort_keys=True, allow_nan=False) + "\n")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def identities():
    names = ("protocol.json","strategies.py","engine.py","analytics.py","run.py",
             "data/prices.csv.gz","data/rates.csv.gz")
    return {name:digest(HERE / name) for name in names}


def known_rates(rates, dates):
    # A full week between observation date and accrual end covers publication lag.
    obs = rates.sort_index().index
    cutoff = dates - pd.Timedelta(days=7)
    pos = obs.searchsorted(cutoff, side="right") - 1
    selected = rates.iloc[pos.clip(min=0)].set_axis(dates).copy()
    age = dates - obs[pos.clip(min=0)]
    return selected.where((pos >= 0) & (age <= pd.Timedelta(days=15)))


def inputs(end):
    prices = pd.read_csv(HERE / "data/prices.csv.gz", index_col="date", parse_dates=True).loc[:end]
    series = pd.read_csv(HERE / "data/rates.csv.gz", index_col="date", parse_dates=True).annual_rate
    return prices, known_rates(series.loc[:end], prices.index)


def dates_for(prices, start, end):
    dates = prices.index[(prices.index >= pd.Timestamp(start)) & (prices.index <= pd.Timestamp(end))]
    if dates.empty or prices.index.get_loc(dates[0]) == 0:
        raise ValueError(f"no prior session for interval {start} to {end}")
    return prices.index[prices.index.get_loc(dates[0])-1:prices.index.get_loc(dates[-1])+1]


def setup(prices):
    candidates = CONFIG["candidates"]
    skipped = {k:"optional underlying unavailable" for k,s in candidates.items()
               if s.get("optional") and set(s["symbols"]) - set(prices.columns)}
    signals = {k:evaluate_signals(prices,s) for k,s in candidates.items() if k not in skipped}
    return signals, skipped


def account(prices, rates, signals, key, dates, fees):
    spec = CONFIG["candidates"][key]
    weights = targets_for_period(signals[key], spec, dates)
    panel = prices.loc[dates,weights.columns]
    if panel.isna().any().any():
        raise ValueError(f"incomplete market marks inside {key} evaluation window")
    return run_weights(panel, weights, rates, fees)


def run_weights(panel, weights, rates, fees):
    settings = {**CONFIG["engine"], **fees}
    settings["shortable"] = sorted(set(settings["shortable"]) & set(weights.columns))
    return simulate(panel, weights, rates.reindex(panel.index), settings)


def simulation_panel(prices, rates, signals, dates, fees=None, keys=None):
    skips = {}
    accounts = {}
    for key in (keys or signals):
        symbols = CONFIG["candidates"][key]["symbols"]
        if symbols and prices.loc[dates[0],symbols].isna().any():
            skips[key] = f"unavailable at {dates[0].date()} anchor"
            continue
        accounts[key] = account(prices, rates, signals, key, dates, fees or {})
    return accounts, skips


def collect(accounts):
    return pd.DataFrame({k:data[0].daily_return.iloc[1:] for k,data in accounts.items()})


def metrics_for(accounts, returns):
    refs = {k:returns[k] for k in BASELINES if k in returns}
    return pd.DataFrame({k:summarize(v[0],v[2],refs,CONFIG["engine"]["initial_margin"],
                                      CONFIG["engine"]["maintenance_margin"],
                                      CONFIG["shock_returns"]) for k,v in accounts.items()}).T.rename_axis("strategy").infer_objects()


def log_accounts(accounts, dest):
    dest.mkdir(parents=True,exist_ok=True)
    returns = collect(accounts)
    metrics = metrics_for(accounts,returns)
    save(metrics,dest/"metrics.csv",index=True)
    save(returns,dest/"returns.csv.gz",index=True)
    for pos, name in enumerate(["daily","executions","closed_trades"]):
        tables = []
        for key, result in accounts.items():
            frame = result[pos].copy()
            if pos == 0:
                frame = frame.reset_index()
            frame.insert(0,"strategy",key)
            tables.append(frame)
        populated = [table for table in tables if len(table)]
        combined = pd.concat(populated,ignore_index=True) if populated else tables[0]
        save(combined,dest/f"{name}.csv.gz")
    save(calendar_returns(returns,"ME"),dest/"monthly.csv",index=True)
    save(calendar_returns(returns,"YE"),dest/"annual.csv",index=True)
    return returns, metrics


def episodes(returns, anchor):
    rows = []
    for label,(start,end) in CONFIG["regimes"].items():
        if pd.Timestamp(start) < anchor or pd.Timestamp(end) > returns.index[-1] + pd.Timedelta(days=4):
            continue
        subset = returns.loc[start:end]
        if label in {"financial_crisis","pandemic_crash"}:
            subset = subset[subset.index > pd.Timestamp(start)]
        if subset.empty:
            continue
        loc = returns.index.get_loc(subset.index[0])
        previous = anchor if loc == 0 else returns.index[loc-1]
        for key, r in subset.items():
            nav = pd.concat([pd.Series([1.0], index=[previous]),r.add(1).cumprod()])
            rows.append({"regime":label,"strategy":key,"anchor_close":previous.date(),"first":r.index[0].date(),
                         "last":r.index[-1].date(),"sessions":len(r),"total_return":nav.iloc[-1]-1,
                         "drawdown":drawdown_stats(nav)["max_drawdown"]})
    return pd.DataFrame(rows)


def choose(panel):
    eligible = CONFIG["trend_selection"]["eligible"]
    scores = {name:annual_sharpe(panel[name] - panel.cash) for name in eligible}
    return min(eligible,key=lambda k:(-scores[k],k)), scores


def development(out):
    train, val = [CONFIG["periods"][s] for s in ("train","validation")]
    p, rates = inputs(val[1])
    sig, skipped = setup(p)
    panels = {}
    metrics = {}
    for name, dates in (("train",train),("validation",val)):
        index = dates_for(p,*dates)
        sims, missing = simulation_panel(p,rates,sig,index)
        panels[name],metrics[name] = log_accounts(sims,out/name)
        save(episodes(panels[name],index[0]),out/name/"regimes.csv")
        write_json({**skipped,**missing},out/name/"excluded.json")
    # Truncated training comparison includes the real TQQQ on exactly matched dates.
    listed = p.TQQQ.first_valid_index()
    index = p.loc[listed:train[1]].index
    sims,_ = simulation_panel(p,rates,sig,index)
    matched = collect(sims)
    save(metrics_for(sims,matched),out/"train"/"tqqq_overlap.csv",index=True)
    training, validation = panels["train"],panels["validation"]
    full = pd.concat([training[validation.columns.intersection(training.columns)],validation])
    index = dates_for(p,*val)
    scheduled = pd.DataFrame(np.nan,index=index,columns=["SPY"])
    decisions = []
    for year, sample in validation.groupby(validation.index.year):
        entry = sample.index[0]
        anchor = p.index[p.index.get_loc(entry)-1]
        history = full.loc[:anchor]
        best,scores = choose(history)
        dates = index[(index >= anchor) & (index <= sample.index[-1])]
        scheduled.loc[dates] = targets_for_period(sig[best],CONFIG["candidates"][best],dates)
        decisions.append({"year":int(year),"information_through":str(anchor.date()),"chosen":best,"scores":scores})
    adaptive = run_weights(p.loc[index,["SPY"]],scheduled,rates,{})
    ref_accounts = {k:account(p,rates,sig,k,index,{}) for k in BASELINES}
    log_accounts({**ref_accounts,"walk_forward_trend":adaptive},out/"walk_forward")
    best,scores = choose(validation)
    write_json({"identities":identities(),"fit_through":val[1],"frozen_choice":best,
                "validation_scores":scores,"annual_forward_choices":decisions},out/"selection.json")


def holdout(out):
    selection = json.loads((out/"selection.json").read_text())
    if selection["identities"] != identities():
        raise ValueError("Inputs or implementation changed since development. Re-run development.")
    frozen,_ = choose(pd.read_csv(out/"validation"/"returns.csv.gz",index_col="date"))
    if frozen != selection["frozen_choice"]:
        raise ValueError("stored selection does not match validation returns")
    start,end = CONFIG["periods"]["test"]
    p,rates = inputs(end)
    sig,skipped = setup(p)
    index = dates_for(p,start,end)
    sims,missing = simulation_panel(p,rates,sig,index)
    dest = out/"test"
    ret,stats = log_accounts(sims,dest)
    write_json({**skipped,**missing},dest/"excluded.json")
    save(episodes(ret,index[0]),dest/"regimes.csv")
    save(ret.corr(),dest/"correlation.csv",index=True)
    save(frontier(stats),dest/"frontier.csv")
    active = [k for k in ret if k not in BASELINES]
    save(uncertainty(ret,active,CONFIG["resampling"]),dest/"uncertainty.csv")
    stressed,_ = simulation_panel(p,rates,sig,index,fees=CONFIG["cost_stress"])
    stress_returns = collect(stressed)
    save(metrics_for(stressed,stress_returns),dest/"cost_stress.csv",index=True)
    save(stress_returns,dest/"cost_stress_returns.csv.gz",index=True)
    shorts = [k for k, spec in CONFIG["candidates"].items() if spec["kind"] in {"pairs","hedge","style_spread"} and k in sims]
    constrained,_ = simulation_panel(p,rates,sig,index,fees={"shortable":[]},keys=[*BASELINES,*shorts])
    save(metrics_for(constrained,collect(constrained)),dest/"no_borrow_available.csv",index=True)
    # Incremental impact of financing or embedded leverage, summarized on matched clocks.
    pairs = [(k,s["control"]) for k,s in CONFIG["candidates"].items() if "control" in s] + [("tqqq","qqq")]
    delta = []
    for key,control in pairs:
        row = {"strategy":key,"control":control}
        for col in ("cagr","volatility","max_drawdown","cvar95_loss","sharpe","financing_usd"):
            row[f"delta_{col}"] = stats.loc[key,col] - stats.loc[control,col]
        delta.append(row)
    save(pd.DataFrame(delta),dest/"leverage.csv")
    # All panel benchmarks and candidates share the first observed TQQQ close as anchor.
    inception = p.loc[p.TQQQ.first_valid_index():end].index
    lifetime,_ = simulation_panel(p,rates,sig,inception)
    overlap=collect(lifetime)
    save(metrics_for(lifetime,overlap),out/"tqqq_history"/"metrics.csv",index=True)
    save(overlap,out/"tqqq_history"/"returns.csv.gz",index=True)
    # Frictionless mechanical reference only. QQQ is an ETF proxy for the underlying index.
    q = p.QQQ.reindex(inception).pct_change(fill_method=None).iloc[1:]
    fund = p.TQQQ.reindex(inception).pct_change(fill_method=None).iloc[1:]
    reset = pd.DataFrame({"qqq_return":q,"actual_tqqq_return":fund,"theoretical_3x_daily":3*q})
    save(reset,out/"tqqq_history"/"daily_reset_reference.csv.gz",index=True)
    write_json({"frozen_choice":frozen,"identities":identities(),"periods":CONFIG["periods"],
                "holdout_strategies":len(ret.columns),"holdout_sessions":len(ret),
                "python_packages":{"numpy":np.__version__,"pandas":pd.__version__}},out/"manifest.json")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--phase",choices=("development","holdout","all"),default="all")
    ap.add_argument("--output",type=Path,default=HERE/"results")
    args = ap.parse_args()
    args.output.mkdir(parents=True,exist_ok=True)
    if args.phase != "holdout":
        development(args.output)
    if args.phase != "development":
        holdout(args.output)


if __name__ == "__main__":
    main()
