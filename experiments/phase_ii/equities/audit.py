"""Independently reprice the exported stock accounts with the Phase I ledger verifier."""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from study import CONF, HERE, P1, BANKS
from audit_ledgers import account


def audit(out):
    daily = pd.read_csv(out/"equity_curves.csv.gz",parse_dates=["date"])
    fills = pd.read_csv(out/"trades.csv.gz",parse_dates=["date","signal_date"])
    lots = pd.read_csv(out/"closed_lots.csv.gz",parse_dates=["entry_date","exit_date"])
    stats = pd.read_csv(out/"metrics.csv")
    quotes = pd.read_csv(HERE/"data/prices.csv.gz",index_col="date",parse_dates=True)
    etfs = pd.read_csv(P1/"data/prices.csv.gz",index_col="date",parse_dates=True)
    quotes = quotes.join(etfs[["SPY","QQQ","TQQQ"]])
    rates = pd.read_csv(P1/"data/rates.csv.gz",index_col="date",parse_dates=True).annual_rate
    rates = rates.reindex(quotes.index - pd.Timedelta(days=7),method="ffill").set_axis(quotes.index)
    settings = {**CONF["execution_scenarios"]["base"],"starting_capital":100000}
    counts = np.zeros(3,dtype=int)
    for (period,name),d in daily.groupby(["period","strategy"]):
        f = fills.query("period==@period and strategy==@name")
        c = lots.query("period==@period and strategy==@name")
        metric = stats.query("period==@period and strategy==@name and scenario=='base'").iloc[0]
        counts += account(name,d.set_index("date"),f,c,quotes,rates,settings,metric)
    signals = pd.read_csv(out/"signal_sources.csv.gz",parse_dates=["decision","usable_on","fiscal_end","filed"])
    signals = signals[signals.decision >= "2015-12-01"]
    complete = signals.groupby("decision").symbol.nunique().eq(len(BANKS)).all()
    if not complete or signals.profit_to_equity.isna().any() or not (signals.usable_on <= signals.decision).all():
        raise ValueError("Missing bank or incomplete filing at a formation date")
    if not ((signals.decision-signals.fiscal_end).dt.days <= 500).all():
        raise ValueError("Expired financial statement at a formation date")
    neutral = pd.read_csv(out/"target_neutrality.csv",parse_dates=["decision","estimation_to"])
    if ((neutral.decision-neutral.estimation_to).dt.days < 45).any():
        raise ValueError("Risk-model publication lag missing")
    if neutral[["net","estimated_market","estimated_size","estimated_value"]].abs().max().max() > 1e-7:
        raise ValueError("Neutral projection outside tolerance")
    return dict(zip(["returns","fills","closed_lots"],counts.tolist()))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output",type=Path,default=HERE/"results")
    print(audit(parser.parse_args().output))
