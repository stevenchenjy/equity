"""Combine the prior frozen controls and economic replays; evidence scopes stay explicit."""

import numpy as np
import pandas as pd
from paths import BASE, OUT, WIDE, csv
from model import bars
from competition import quantity, cost, settlement, settlement_index


def intraday(root):
    df = pd.read_csv(root / "intraday_ledger.csv")
    calendar = bars("SPY").index
    rows = []
    trades = []
    excess = {}
    for (interval, side), g in df.groupby(["monitor_minutes", "side"]):
        sources = {k: bars(k, "5m") for k in g.symbol.unique()}
        days = calendar[(calendar >= "2026-10-09") & (calendar <= "2026-11-30")]
        bspy = bars("SPY", "5m")
        capital = peak = 290.0
        dd = fees = held = 0.0
        matched = 290.0
        clear = 0
        name = f"intraday_{interval}m_{'long' if side == 1 else 'short'}"
        ledger = []
        excess[name] = np.zeros(len(days))
        for day in days:
            i = calendar.get_loc(day)
            if i < clear:
                continue
            for e in (
                g[g.day == str(day.date())]
                .sort_values(["decision", "symbol"])
                .itertuples()
            ):
                start = pd.Timestamp(e.entry) - pd.Timedelta(minutes=5)
                end = pd.Timestamp(e.exit) - pd.Timedelta(minutes=5)
                path = sources[e.symbol].loc[start:end].dropna(subset=["close"])
                qty = quantity(capital, e.price, False, True, sell=side < 0)
                if qty == 0:
                    continue
                stake = qty * e.price
                ec = cost(stake, qty, side < 0, True)
                xc = (
                    cost(qty * e.exit_price, qty, side > 0, True) if e.exit_price else 0
                )
                curve = capital - ec + side * qty * (path.close - e.price)
                curve.loc[end] = (
                    capital - ec + side * qty * (e.exit_price - e.price) - xc
                )
                marked = np.r_[peak, curve]
                dd = max(dd, float(np.max(1 - marked / np.maximum.accumulate(marked))))
                peak = max(peak, curve.max())
                new = curve.iloc[-1]
                fees += ec + xc
                ref = (
                    stake
                    / capital
                    * side
                    * (bspy.at[end, "close"] / bspy.at[start, "close"] - 1)
                )
                excess[name][days.get_loc(day)] = new / capital - 1 - ref
                matched *= 1 + ref
                held += stake / capital * (end - start).total_seconds() / (390 * 60)
                ledger.append(
                    dict(
                        strategy=name,
                        accession=e.accession,
                        symbol=e.symbol,
                        side=side,
                        entry=e.entry,
                        exit=e.exit,
                        entry_price=e.price,
                        exit_price=e.exit_price,
                        qty=qty,
                        cost=ec + xc,
                        net=new - capital,
                    )
                )
                capital = new
                clear = settlement_index(calendar, i, settlement(day))
                break
        ls = pd.DataFrame(ledger)
        n = len(ls)
        loss = -ls.loc[ls.net < 0, "net"].sum() if n else 0
        rows.append(
            dict(
                strategy=name,
                scope="earnings intraday matched-price subset",
                evidence="historical",
                mode="bar_close",
                stocks_evaluated=g.symbol.nunique(),
                stocks_funded=ls.symbol.nunique() if n else 0,
                start=290,
                ending=capital,
                net=capital - 290,
                compounded=capital / 290 - 1,
                trades=n,
                win_rate=(ls.net > 0).mean() if n else None,
                profit_factor=ls.loc[ls.net > 0, "net"].sum() / loss if loss else None,
                max_drawdown=dd,
                expectancy=ls.net.mean() if n else None,
                avg_hold=1 if n else None,
                trading_and_financing_cost=fees,
                utilization=held / len(days),
                matched_spy_net=matched - 290,
                window_start="2026-10-09",
                window_end="2026-11-30",
                calibration="fixed bar rule",
                feasibility="conditional locate" if side < 0 else "whole cash",
            )
        )
        trades += ledger
    csv(root / "intraday_portfolio_ledger.csv", pd.DataFrame(trades))
    from itertools import product
    from scipy.stats import t

    daily = pd.DataFrame(excess, index=days)
    weekly = daily.groupby(daily.index.to_period("W-FRI")).sum()
    a = weekly.to_numpy()
    n = len(a)
    sigma = a.std(axis=0, ddof=1) / np.sqrt(n)
    scores = a.mean(axis=0) / sigma
    # Preserve cross-strategy dependence by assigning one shared sign per calendar week.
    signs = np.asarray(list(product((-1.0, 1.0), repeat=n)))
    maxima = (np.einsum("bw,ws->bs", signs, a) / n / sigma).max(axis=1)
    critical = t.ppf(0.975, n - 1)
    csv(
        root / "intraday_family.csv",
        pd.DataFrame(
            dict(
                rule=daily.columns,
                sessions=len(days),
                weeks=n,
                mean_weekly_excess=a.mean(axis=0),
                corrected_p=(maxima[:, None] >= scores[None, :] - 1e-12).mean(axis=0),
                lower95=a.mean(axis=0) - critical * sigma,
                upper95=a.mean(axis=0) + critical * sigma,
            )
        ),
    )
    spy = bars("SPY").loc[days]
    for fractional in (False, True):
        raw = spy.raw_close.iloc[0]
        qty = quantity(290, raw, fractional, True)
        initial = qty * raw
        curve = initial * spy.close / spy.close.iloc[0]
        fees = (
            cost(initial, qty, False, True) + cost(curve.iloc[-1], qty, True, True)
            if qty
            else 0.0
        )
        nav = 290 - initial + curve - (cost(initial, qty, False, True) if qty else 0)
        nav.iloc[-1] -= cost(curve.iloc[-1], qty, True, True) if qty else 0
        rows.append(
            dict(
                strategy="SPY_fractional" if fractional else "SPY_whole",
                scope="intraday window passive index",
                mode="benchmark",
                evidence="historical",
                window_start=str(days[0].date()),
                window_end=str(days[-1].date()),
                stocks_evaluated=1,
                stocks_funded=int(qty > 0),
                start=290,
                ending=nav.iloc[-1],
                net=nav.iloc[-1] - 290,
                compounded=nav.iloc[-1] / 290 - 1,
                trades=int(qty > 0),
                win_rate=float(nav.iloc[-1] > 290) if qty else None,
                expectancy=nav.iloc[-1] - 290 if qty else None,
                avg_hold=len(days) - 1 if qty else None,
                trading_and_financing_cost=fees,
                max_drawdown=(
                    1 - nav / np.maximum.accumulate(np.r_[290, nav])[1:]
                ).max(),
                utilization=initial / 290,
                feasibility="fractional model" if fractional else "whole cash",
                calibration="passive benchmark",
            )
        )
    return rows


def main(root):
    df = pd.read_csv(root / "profitability_leaderboard.csv")
    df["scope"] = "dated SEC earnings"
    df["window_start"] = "2024-01-02"
    df["window_end"] = "2026-11-30"
    df["calibration"] = np.where(
        df.calibrated_funded_n.fillna(0) > 0,
        "annual calibrated model, funded Brier supplied",
        "fixed rule or no matured forecasts",
    )
    directory = BASE / "event-aware-20261203/results"
    old = pd.read_csv(directory / "leaderboard.csv")
    old = old[old["mode"] == "representative"]
    ledger = pd.read_csv(directory / "trades.csv")
    signals = pd.concat(
        [pd.read_csv(WIDE / n) for n in ("signals.csv.gz", "intraday.csv.gz")]
    )
    controls = {"volume_one": "relative_volume"}
    adaptive = {
        "conditional_mean",
        "conditional_uncertainty",
        "conditional_instrument",
        "original_rule_repriced",
        "frozen_adaptive",
    }
    rows = []
    for x in old.itertuples():
        g = ledger[ledger.profile == x.rule]
        s = signals[(signals.day >= x.start) & (signals.day <= x.end)]
        pool = s if x.rule in adaptive else s[s.rule == controls.get(x.rule, x.rule)]
        years = (pd.Timestamp(x.end) - pd.Timestamp(x.start)).days / 365.25
        rows.append(
            dict(
                strategy=x.rule,
                mode=x.mode,
                scope="frozen event-aware shortlist",
                evidence="historical",
                stocks_evaluated=pool.symbol.nunique(),
                stocks_funded=g.symbol.nunique(),
                start=290,
                ending=x.ending,
                net=x.pnl,
                compounded=x.compounded,
                trades=x.trades,
                win_rate=x.win_rate,
                expectancy=x.expectancy,
                profit_factor=x.profit_factor,
                max_drawdown=x.drawdown,
                cagr=(x.ending / 290) ** (1 / years) - 1
                if years >= 1 and x.ending > 0
                else None,
                avg_hold=g.hold.mean(),
                trading_and_financing_cost=x.cost,
                utilization=x.gross,
                window_start=x.start,
                window_end=x.end,
                calibration="frozen conditional forecast; see event-aware calibration"
                if x.rule in adaptive
                else "fixed rule",
                feasibility="conditional short/borrow"
                if x.rule in {"sector_pair", "deterioration_short", "long_short"}
                else "cash model; instrument adaptation conditional"
                if x.rule == "conditional_instrument"
                else "whole cash",
            )
        )
    rows += intraday(root)
    csv(
        root / "profitability_leaderboard.csv",
        pd.concat([df, pd.DataFrame(rows)], ignore_index=True),
    )


if __name__ == "__main__":
    main(OUT)
