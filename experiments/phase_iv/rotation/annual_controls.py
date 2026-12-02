"""Apply prior-calendar-year weights in a continuous, funded historical control."""

import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from study import (
    CFG,
    HERE,
    III,
    SCALE,
    Market,
    frozen_account,
    match_vol,
    portfolio_metrics,
    save,
    simulate,
)


def run(out, source):
    market = Market("2026-11-30")
    a = pd.read_csv(
        source / "daily_attribution.csv.gz", index_col="date", parse_dates=True
    )
    fitting = a.query("period=='history'")
    idx = market.index("2012-01-01", "2026-11-30")
    schedule = pd.DataFrame(index=idx, columns=["risk_qqq", "net_qqq"], dtype=float)
    # Make decisions at the prior close for a new year and at the first close of each week.
    changes = idx[:-1][idx[:-1].year != idx[1:].year]
    week = idx.to_period("W-FRI")
    eligible = idx[np.r_[True, week[1:] != week[:-1]]].union(changes)
    fits = []
    for year in range(2012, 2027):
        sample = fitting.loc[str(year - 1)]
        train_idx = market.index(str(year - 1) + "-01-01", str(year - 1) + "-12-31")
        vol = sample.frozen_return.std() * np.sqrt(252)
        risk = match_vol(market, train_idx, "QQQ", vol)
        net = sample.signed_exposure.mean()
        anchor = train_idx[-1]
        # Dec 31 is the next year's decision only after that close has been observed.
        dates = eligible[(eligible >= anchor) & (eligible.year <= year)].difference(
            changes[changes.year == year]
        )
        if dates[0] != anchor:
            raise ValueError("first trade target lacks prior year endpoint")
        schedule.loc[dates] = [risk, net]
        fits.append(
            dict(
                application_year=year,
                training_first=sample.index[0],
                training_last=sample.index[-1],
                first_signal=dates[0],
                first_fill=idx[idx.get_loc(dates[0]) + 1],
                fit_frozen_vol=vol,
                risk_qqq=risk,
                net_qqq=net,
            )
        )
    (book, _, _), _ = frozen_account(market, idx, 126, SCALE)
    accounts = {"frozen": book}
    for key in schedule:
        targets = schedule[[key]].rename(columns={key: "QQQ"})
        accounts[key] = simulate(
            market.prices.loc[idx, ["QQQ"]],
            targets,
            market.rates.loc[idx],
            {**CFG["engine"], "shortable": ["QQQ"] if key == "net_qqq" else []},
        )[0]
    for row in fits:
        year = str(row["application_year"])
        for key in schedule:
            account = accounts[key].loc[year]
            row[key + "_realized_weight"] = account.weight_QQQ.mean()
            row[key + "_borrow_usd"] = account.borrow_cost.sum()
            if row[key] < 0 and not account.weight_QQQ.lt(0).any():
                raise ValueError("negative fitted exposure was not implemented")
    returns = pd.DataFrame({k: b.daily_return.iloc[1:] for k, b in accounts.items()})
    records = []
    for period, subset in [
        ("all", returns),
        ("through_2025", returns.loc[:"2025"]),
        ("observed_2026", returns.loc["2026"]),
    ]:
        for key in subset:
            stats = portfolio_metrics(subset[key])
            stats["cagr_252"] = (1 + stats["total_return"]) ** (252 / len(subset)) - 1
            records.append(
                dict(
                    period=period,
                    portfolio=key,
                    **stats,
                    trading_cost_usd=accounts[key]
                    .loc[subset.index, "transaction_cost"]
                    .sum()
                )
            )
    effects = []
    for name, g in a.groupby("period", sort=False):
        price_dollars = g.prior_nav * g.qqq_return
        mean = g.signed_exposure.mean()
        average = (mean * price_dollars).sum()
        timing = ((g.signed_exposure - mean) * price_dollars).sum()
        gross = (g.signed_exposure * price_dollars).sum()
        if abs(average + timing - gross) > 1e-7:
            raise ValueError("signed exposure bridge mismatch")
        effects.append(
            dict(
                period=name,
                mean_signed=mean,
                mean_gross=g.gross_equivalent_exposure.mean(),
                constant_exposure_market_usd=average,
                time_varying_market_usd=timing,
                underlying_market_usd=gross,
                tracking_usd=g.fund_tracking.sum(),
                cash_usd=g.cash_yield.sum(),
                fees_usd=g.execution_cost.sum(),
                total_pnl=g.change_in_nav.sum(),
            )
        )
    save(pd.DataFrame(fits), out / "annual_fits.csv")
    save(returns, out / "annual_control_returns.csv.gz", index=True)
    save(pd.DataFrame(records), out / "annual_controls.csv")
    save(pd.DataFrame(effects), out / "exposure_timing.csv")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", type=Path, default=HERE / "results")
    p.add_argument("--source", type=Path, default=HERE / "results")
    args = p.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    run(args.out, args.source)
