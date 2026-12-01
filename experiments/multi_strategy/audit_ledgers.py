"""Independently reconstruct published account ledgers from fills and source prices."""
import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent


def check(actual, expected, label, tolerance=2e-5):
    try:
        np.testing.assert_allclose(actual, expected, rtol=5e-9, atol=tolerance, equal_nan=False)
    except AssertionError as exc:
        raise ValueError(f'{label}: {exc}') from exc


def account(name, daily, fills, closed, prices, rates, settings, metric):
    dates = daily.index
    panel = prices.loc[dates]
    symbols = prices.columns
    if not fills.empty:
        indices = panel.index.get_indexer(fills.date)
        if min(indices) <= 0 or not (panel.index[indices-1] == fills.signal_date).all():
            raise ValueError(f'{name}: fill without prior-session signal')
        observed = panel.to_numpy()[indices, symbols.get_indexer(fills.symbol)]
        check(fills.mark, observed, name+' fill marks')
        check(fills.notional, fills.units*observed, name+' fill notional')
        sign = fills.side.map({'buy':1,'sell':-1})
        impact = (settings['half_spread_bps'] + settings['slippage_bps']) / 10000
        check(fills.execution_price, observed*(1 + sign*impact), name+' effective execution prices')
        check(fills.commission, fills.notional * settings['commission_bps']/10000, name+' commissions')
        check(fills.transaction_cost, fills.commission + fills.spread_cost + fills.slippage_cost, name+' total fill costs')
        deltas = fills.assign(quantity=fills.units*sign).pivot_table(index='date', columns='symbol',
                                                                    values='quantity', aggfunc='sum')
        settlement = (fills.notional * sign + fills.transaction_cost).groupby(fills.date).sum()
        fees = fills.groupby('date').transaction_cost.sum()
        turn_notional = fills.groupby('date').notional.sum()
    else:
        deltas = pd.DataFrame()
        settlement = fees = turn_notional = pd.Series(dtype=float)
    if name in {'spy','qqq','tqqq','value','growth'} and (len(fills)!=1 or fills.iloc[0].date!=dates[1]):
        raise ValueError(f'{name}: passive benchmark should hold its initial lot')
    holdings = deltas.reindex(index=dates,columns=symbols).fillna(0).cumsum()
    if ((holdings.abs() > 1e-8) & panel.isna()).any().any():
        raise ValueError(f'{name}: missing held price')
    marked = holdings * panel.fillna(0.0)
    short = -marked.clip(upper=0).sum(axis=1)
    capital = settings['starting_capital']
    prior_cash = daily.cash.shift(1).fillna(capital)
    free_cash = prior_cash - short.shift(1,fill_value=0)
    yr = dates.to_series().diff().dt.days.fillna(0) / 365
    rate = rates.reindex(dates)
    lend = free_cash.clip(lower=0) * rate * yr
    debit = (-free_cash).clip(lower=0) * (rate + settings['financing_spread_bps']/10000).clip(lower=0) * yr
    borrow = short.shift(1,fill_value=0) * settings['short_borrow_bps']/10000 * yr
    for column, values in [('cash_interest',lend),('financing_cost',debit),('borrow_cost',borrow),('transaction_cost',fees.reindex(dates,fill_value=0))]:
        check(daily[column],values,f'{name} {column}')
    cash = capital + (lend - debit - borrow - settlement.reindex(dates,fill_value=0)).cumsum()
    equity = cash + marked.sum(axis=1)
    check(daily.cash, cash, name+' cash balance')
    check(daily.equity, equity, name+' marked equity')
    check(daily.turnover, turn_notional.reindex(dates,fill_value=0)/equity.shift(1,fill_value=capital),name+' turnover')
    check(daily.net_exposure, marked.sum(axis=1)/equity,name+' net')
    check(daily.gross_exposure, marked.abs().sum(axis=1)/equity,name+' gross')
    check(daily.daily_return.iloc[1:],equity.pct_change().iloc[1:],name+' returns',1e-9)
    check(metric.total_return,equity.iloc[-1]/capital-1,name+' reported total return',1e-9)
    check(metric.max_drawdown,(1-equity/equity.cummax()).max(),name+' reported drawdown',1e-9)
    if not closed.empty:
        gross = closed.direction.map({'long':1,'short':-1}) * closed.units * (closed.exit_mark-closed.entry_mark)
        check(closed.gross_pnl,gross,name+' matched profit')
        check(closed.net_pnl,gross-closed.transaction_cost-closed.borrow_cost,name+' matched net profit')
        if not ((closed.exit_date - closed.entry_date).dt.days == closed.holding_days).all():
            raise ValueError(name+' matched duration failed')
    return len(daily)-1, len(fills), len(closed)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--results', type=Path, default=HERE/'results')
    args = ap.parse_args()
    prices = pd.read_csv(HERE/'data/prices.csv.gz',index_col='date',parse_dates=True)
    treasury = pd.read_csv(HERE/'data/rates.csv.gz',index_col='date',parse_dates=True).annual_rate
    # Protocol uses the last released observation at least seven days before each accrual endpoint.
    rates = treasury.reindex(prices.index - pd.Timedelta(days=7), method='ffill').set_axis(prices.index)
    settings = json.loads((HERE/'protocol.json').read_text())['engine']
    for period in ['train','validation','walk_forward','test']:
        path = args.results / period
        ledgers = pd.read_csv(path/'daily.csv.gz',parse_dates=['date'])
        fills = pd.read_csv(path/'executions.csv.gz',parse_dates=['date','signal_date'])
        trades = pd.read_csv(path/'closed_trades.csv.gz',parse_dates=['entry_date','exit_date'])
        metrics = pd.read_csv(path/'metrics.csv',index_col='strategy')
        totals = np.zeros(3,dtype=int)
        for name,daily in ledgers.groupby('strategy'):
            totals += account(name,daily.set_index('date'),fills[fills.strategy==name],
                              trades[trades.strategy==name],prices,rates,settings,metrics.loc[name])
        print(f'{period}: {ledgers.strategy.nunique()} accounts, {totals[0]} session returns, {totals[1]} fills, {totals[2]} matched lots verified')


if __name__ == '__main__':
    main()
