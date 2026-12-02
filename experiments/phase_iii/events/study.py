"""Post-filing reaction in original Form 8-K item 2.02 filings."""

import argparse
from pathlib import Path
import sys

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from shared import (
    CFG,
    Market,
    block_test,
    fit_factors,
    references,
    return_panel,
    save,
    simulate,
)
from pairs.study import bank_metrics, bank_prices, terms
from sources import load


def score_events(filings, prices):
    dates = prices.index
    rows = []
    for r in filings.itertuples():
        filed = pd.Timestamp(r.filing_date)
        stamp = pd.to_datetime(r.accepted, utc=True)
        day = (
            max(
                filed,
                stamp.tz_convert("America/New_York").tz_localize(None).normalize(),
            )
            if pd.notna(stamp)
            else filed
        )
        i = dates.searchsorted(day, side="left") - 1
        j = dates.searchsorted(day, side="right")
        if i < 0 or j >= len(dates):
            continue
        relative = prices.iloc[j] / prices.iloc[i] - 1
        reaction = relative[r.symbol] - relative.drop(r.symbol).mean()
        sign = int(reaction > 0.01) - int(reaction < -0.01)
        rows.append(
            dict(
                symbol=r.symbol,
                accession=r.accession,
                public_day=day,
                pre_filing_close=dates[i],
                decision_close=dates[j],
                earliest_fill=dates[j + 1] if j + 1 < len(dates) else pd.NaT,
                reaction=reaction,
                sign=sign,
            )
        )
    return pd.DataFrame(rows)


def targets(events, prices, long_only):
    signals = pd.DataFrame(np.nan, index=prices.index, columns=prices.columns)
    expiries = {}
    live = pd.Series(0.0, index=prices.columns)
    groups = {d: g for d, g in events.groupby("decision_close")}
    for t, date in enumerate(prices.index):
        prior = live.copy()
        for symbol in list(expiries):
            if expiries[symbol] == t:
                live[symbol] = 0
                del expiries[symbol]
        if date in groups:
            for event in groups[date].itertuples():
                live[event.symbol] = (
                    max(0, event.sign) if long_only else event.sign
                ) / len(prices.columns)
                expiries[event.symbol] = t + 20
        if not live.equals(prior):
            signals.loc[date] = live
    return signals


def run(out):
    prices = bank_prices()
    market = Market(CFG["reserved"][1])
    index = market.index("2017-01-01", "2026-11-30")
    event = score_events(load(), prices)
    save(event, out / "scored_events.csv")
    returns = return_panel(
        {k: market.account(k, index) for k in ("cash", "spy", "qqq", "tqqq")}
    )
    targets_equal = pd.DataFrame(np.nan, index=index, columns=prices.columns)
    months = index.to_series().dt.to_period("M")
    targets_equal.loc[months.ne(months.shift())] = 1 / len(prices.columns)
    terms_base = terms(prices.columns, False)
    eq = simulate(prices.loc[index], targets_equal, market.rates.loc[index], terms_base)
    returns["banks_equal"] = eq[0].daily_return.iloc[1:]
    rows = []
    days = []
    fills = []
    lots = []
    for key in ("event_long", "event_spread"):
        weights = targets(event, prices, key == "event_long")
        target = weights.loc[index].copy()
        prior = weights.loc[: index[0]].dropna()
        target.iloc[0] = prior.iloc[-1] if len(prior) else 0
        for scenario in ("base", "adverse", "extra_delay"):
            fee = terms(prices.columns, scenario == "adverse")
            account = simulate(
                prices.loc[index],
                target.shift(1) if scenario == "extra_delay" else target,
                market.rates.loc[index],
                fee,
            )
            rows.append(
                dict(
                    strategy=key,
                    case=scenario,
                    **bank_metrics(account, references(returns), fee),
                )
            )
            if scenario == "base":
                d, f, c = account
                returns[key] = d.daily_return.iloc[1:]
                days.append(d.reset_index().assign(strategy=key))
                fills.append(f.assign(strategy=key))
                lots.append(c.assign(strategy=key))
    save(pd.DataFrame(rows), out / "metrics.csv")
    save(returns, out / "returns.csv.gz", index=True)
    save(pd.concat(days), out / "daily.csv.gz")
    save(pd.concat(fills), out / "executions.csv.gz")
    save(pd.concat(lots), out / "closed_lots.csv.gz")
    keys = ["event_long", "event_spread"]
    save(fit_factors(returns[keys]), out / "factor_attribution.csv")
    tests = [
        block_test(returns[keys].sub(returns[c], axis=0), 20).assign(comparator=c)
        for c in ("cash", "banks_equal")
    ]
    save(pd.concat(tests), out / "bootstrap.csv")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--out", type=Path, default=Path(__file__).resolve().parent / "results"
    )
    run(parser.parse_args().out)
