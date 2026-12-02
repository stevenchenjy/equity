"""Offline Phase II eight-bank and Cboe collar comparison. Run after verifying inputs."""

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from inputs import CONF, HERE, P1, verify

sys.path.insert(0, str(P1))
from analytics import summarize, uncertainty
from engine import simulate
from run import dates_for, inputs as phase1_inputs
sys.path.insert(0, str(P1 / "supplement"))
from analyze import factor_attribution, load_reference, matched_levels

BANKS = sorted(CONF["ciks"])
ACTIVE = list(CONF["candidates"])[1:]
BENCHMARKS = ["spy", "qqq", "tqqq", "cash"]


def lookup_facts(raw, dates):
    """Only current fiscal-period original 10-K values can enter a rank."""
    out = {}
    for symbol in BANKS:
        records = raw[raw.symbol == symbol].sort_values("filed").copy()
        f = pd.to_datetime(records.filed)
        # A filing on a session is first eligible on the second subsequent session.
        effective = dates.searchsorted(f, side="right") + 1
        admissible = effective < len(dates)
        records = records.loc[admissible].copy()
        records["effective"] = dates[effective[admissible]]
        records["fiscal_end"] = pd.to_datetime(records.fiscal_end)
        records = records.sort_values("effective")
        if not records.fiscal_end.is_monotonic_increasing or records.effective.duplicated().any():
            raise ValueError(f"Ambiguous disclosure timeline: {symbol}")
        latest = pd.merge_asof(pd.DataFrame({"date":dates}), records, left_on="date",
                               right_on="effective",direction="backward").set_index("date")
        fresh = (latest.index - latest.fiscal_end).dt.days <= 500
        latest.loc[~fresh,"profit_to_equity"] = np.nan
        out[symbol] = latest
    return out


def neutral_weights(rank, stocks, factors):
    """Remove dollar exposure and OLS market, size, and value loadings at decision time."""
    aligned = factors.loc[stocks.index]
    x = np.column_stack((np.ones(len(stocks)), aligned[["Mkt-RF","SMB","HML"]].values))
    y = stocks.subtract(aligned.RF, axis=0).values
    betas, _, dim, _ = np.linalg.lstsq(x,y,rcond=None)
    if dim != 4:
        raise ValueError("Singular risk factor history")
    exposures = np.column_stack((np.ones(y.shape[1]), betas[1:].T))
    signal = (rank - rank.mean()).to_numpy()
    fit, _, dim, _ = np.linalg.lstsq(exposures,signal,rcond=None)
    if dim != 4:
        raise ValueError("Singular cross-section of exposures")
    residual = signal - np.einsum("ij,j->i",exposures,fit)
    if np.abs(residual).sum() < 1e-9:
        raise ValueError("No independent momentum tilt")
    weights = residual / np.abs(residual).sum()
    forecast = np.einsum("ij,i->j", exposures, weights)
    if np.abs(forecast).max() > 1e-7:
        raise ArithmeticError("Projected weights failed neutrality constraints")
    return weights, forecast


def decisions(prices, facts, factors, lookback):
    dated = lookup_facts(facts, prices.index)
    ratios = pd.DataFrame({s:f.profit_to_equity for s,f in dated.items()})
    ranks = prices.shift(21).div(prices.shift(lookback)).sub(1)
    ret = prices.pct_change(fill_method=None)
    monthly = prices.index[~prices.index.to_period("M").duplicated()]
    panels = {k:pd.DataFrame(np.nan,index=prices.index,columns=BANKS) for k in CONF["candidates"]}
    log, risks = [], []
    for date in monthly:
        panels["banks_equal"].loc[date] = 1/len(BANKS)
        score = ranks.loc[date,BANKS]
        if score.isna().any():
            continue
        rank = score.rank(method="first",ascending=True,pct=True)
        # DataFrame columns are in alphabetic order. Use stable ordering for ties.
        leaders = score.sort_values(ascending=False,kind="stable").index[:2]
        laggards = score.sort_values(ascending=True,kind="stable").index[:2]
        for name in ["banks_mom","banks_spread"]:
            panels[name].loc[date] = 0.
        panels["banks_mom"].loc[date,leaders] = 0.5
        panels["banks_spread"].loc[date,leaders] = 0.25
        panels["banks_spread"].loc[date,laggards] = -0.25
        history = ret.loc[:date-pd.Timedelta(days=45)].dropna().tail(252)
        if len(history) == 252:
            weights, forecast = neutral_weights(rank,history[BANKS],factors)
            panels["banks_neutral"].loc[date] = weights
            risks.append([date,history.index[0],history.index[-1],*forecast])
        profit = ratios.loc[date,BANKS]
        if profit.notna().all():
            hybrid = 0.5 * (profit.rank(method="average",pct=True) + score.rank(method="average",pct=True))
            for name,signal in [("banks_hybrid",hybrid),("banks_profit",profit)]:
                panels[name].loc[date] = 0.
                panels[name].loc[date,signal.sort_values(ascending=False,kind="stable").index[:2]] = 0.5
        for symbol in BANKS:
            f = dated[symbol].loc[date]
            log.append([date,symbol,score[symbol],profit[symbol], f.accession, f.filed, f.effective, f.fiscal_end])
    return panels, pd.DataFrame(log,columns=["decision","symbol","momentum","profit_to_equity","accession","filed","usable_on","fiscal_end"]), pd.DataFrame(risks,columns=["decision","estimation_from","estimation_to","net","estimated_market","estimated_size","estimated_value"])


def save(df, path, index=False):
    if path.suffix == ".gz":
        compression = {"method":"gzip","mtime":0}
    else:
        compression = None
    df.to_csv(path,index=index,float_format="%.12g",compression=compression,lineterminator="\n")


def simulate_accounts(all_prices,rates,panels,dates,fees,lag=0,no_borrow=False):
    accounts = {}
    for name,panel in panels.items():
        delayed = panel.shift(lag)
        hist = delayed.loc[:dates[0]].dropna()
        if hist.empty:
            raise ValueError(f"No initial signal for {name}")
        w = delayed.loc[dates].copy()
        w.iloc[0] = hist.iloc[-1]
        if name in BENCHMARKS:
            w.iloc[1:] = np.nan
        p = all_prices.loc[dates,w.columns]
        cfg = {**fees,"shortable":[] if no_borrow else list(w.columns)}
        accounts[name] = simulate(p,w,rates.loc[dates],cfg)
    return accounts


def describe(accounts):
    panel = pd.DataFrame({n:a[0].daily_return.iloc[1:] for n,a in accounts.items()})
    refs = {n:panel[n] for n in BENCHMARKS}
    refs["banks_equal"] = panel.banks_equal
    shocks = {**dict.fromkeys(BANKS,-0.35),"SPY":-0.20,"QQQ":-0.30,"TQQQ":-0.90}
    stats = pd.DataFrame({name:summarize(d,closed,refs,0.50,0.25,shocks) for name,(d,_,closed) in accounts.items()}).T
    return panel,stats.rename_axis("strategy")


def run(out):
    verify(HERE / "data")
    out.mkdir(parents=True,exist_ok=True)
    prices = pd.read_csv(HERE / "data/prices.csv.gz",index_col="date",parse_dates=True)[BANKS]
    records = pd.read_csv(HERE / "data/fundamentals.csv.gz")
    factors, option_refs = load_reference()
    etfs,rates = phase1_inputs("2025-12-31")
    market = etfs.loc[prices.index,["SPY","QQQ","TQQQ"]].join(prices)
    simple = {n:pd.DataFrame({n.upper() if n!="cash" else "SPY":float(n!="cash")},index=prices.index) for n in BENCHMARKS}
    base = CONF["execution_scenarios"]["base"]
    panels, scores, neutrality = decisions(prices,records,factors,252)
    alternate, _, _ = decisions(prices,records,factors,210)
    panels.update(simple)
    alternate.update(simple)
    save(scores,out/"signal_sources.csv.gz"); save(neutrality,out/"target_neutrality.csv")
    daily_rows, fills, roundtrips, stats_rows = [],[],[],[]
    returns_by_period = {}
    for period,bounds in CONF["periods"].items():
        dates = dates_for(market,*bounds)
        sims = simulate_accounts(market,rates,panels,dates,base)
        returns, stats = describe(sims)
        stats_rows.append(stats.assign(period=period,scenario="base").reset_index())
        returns_by_period[period] = returns
        save(returns,out / f"{period}_returns.csv.gz",True)
        for name,(d,f,c) in sims.items():
            daily_rows.append(d.reset_index().assign(strategy=name,period=period))
            fills.append(f.assign(strategy=name,period=period));roundtrips.append(c.assign(strategy=name,period=period))
    beta_fit = {}
    dev = returns_by_period["development"]
    cohort = dev.banks_equal - dev.cash
    for name in ACTIVE:
        beta_fit[name] = float(((dev[name]-dev.cash).cov(cohort) / cohort.var()).clip(0,2))
    dates = dates_for(market,*CONF["periods"]["examined"])
    controls = {**simple, "banks_equal":panels["banks_equal"]}
    for name,x in beta_fit.items():
        controls[name+"_bank_beta_control"] = panels["banks_equal"] * x
    risk_sims = simulate_accounts(market,rates,controls,dates,base)
    _, riskstats = describe(risk_sims)
    save(riskstats.assign(development_bank_weight=pd.Series({k+"_bank_beta_control":v for k,v in beta_fit.items()})),out/"risk_matched.csv",True)
    sensitivity = [("adverse_cost",panels,dates,CONF["execution_scenarios"]["adverse"],0,False),
                   ("delay_2_extra",panels,dates,base,2,False),
                   ("lookback_210",alternate,dates,base,0,False),
                   ("no_borrow",panels,dates,base,0,True),
                   ("alternate_start",panels,dates_for(market,"2020-07-01","2025-12-31"),base,0,False)]
    for scenario,signals,index,fees,lag,no_borrow in sensitivity:
        sims = simulate_accounts(market,rates,signals,index,fees,lag,no_borrow)
        _, stats = describe(sims)
        stats_rows.append(stats.assign(period="examined",scenario=scenario).reset_index())
    save(pd.concat(stats_rows,ignore_index=True),out/"metrics.csv")
    save(pd.concat(daily_rows,ignore_index=True),out/"equity_curves.csv.gz")
    save(pd.concat([f for f in fills if len(f)],ignore_index=True),out/"trades.csv.gz")
    save(pd.concat([c for c in roundtrips if len(c)],ignore_index=True),out/"closed_lots.csv.gz")
    observed = returns_by_period["examined"]
    # Reuse Phase I bootstrap, with the equal-cohort portfolio as the reference series.
    comparison = observed[ACTIVE].assign(spy=observed.banks_equal)
    unc = uncertainty(comparison,ACTIVE,{"seed":712031,"block_sessions":20,"draws":2000})
    save(unc.rename(columns={"ann_arithmetic_excess_spy":"ann_arithmetic_excess_equal_banks"}),out/"uncertainty.csv")
    save(factor_attribution(observed,factors),out/"factor_attribution.csv")
    save(observed.corr(),out/"correlations.csv",True)
    cllz = pd.read_csv(HERE / "data/cllz.csv.gz",index_col="date",parse_dates=True)
    indices = option_refs.join(cllz,how="inner")
    close_wealth = observed[BENCHMARKS].add(1).cumprod()
    option_rows = []
    for label,start,end in [("examined",dates[1],dates[-1]),("covid_crash","2020-02-19","2020-03-23"),("2022","2021-12-31","2022-12-30")]:
        option_rows += matched_levels(close_wealth,indices,start,end,label)
    save(pd.DataFrame(option_rows),out/"cllz_comparison.csv")
    return out


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output",type=Path,default=HERE / "results")
    print(run(parser.parse_args().output))
