"""Additional descriptive expanding-window selector, affordable controls, and attribution."""

import pandas as pd
from engine import Market, simulate, quantity, cost
from market import OUT, END, NAMES, THEMES, BENCH, PRODUCTS, bars
from signals import HOLDS, INTRA, SHORT
from study import dump, CAPITAL


def main():
    stream = pd.read_csv(
        OUT / "daily_signals.csv.gz", keep_default_na=False, parse_dates=["signal_date"]
    )
    mapping = {
        (r.signal_date, r.rule): (r.first, r.second)
        for r in stream[stream.universe == "dow"].itertuples()
    }
    stocks = {s: bars(s) for s in NAMES + THEMES + BENCH + PRODUCTS}
    market = Market(stocks)
    rows = []
    ctrl = []
    for cap in CAPITAL:
        for fees in (False, True):
            carry = cap
            for year in (2024, 2025, 2026):
                train_end = pd.Timestamp(f"{year}-01-01") - pd.Timedelta(days=1)
                cutoff = market.dates[market.dates <= train_end][-11]
                ranks = [(0.0, "cash")]
                for rule in sorted(HOLDS.keys() - INTRA - SHORT):
                    d, _, _ = simulate(
                        market,
                        mapping,
                        {},
                        rule,
                        cap,
                        "2021-01-01",
                        cutoff,
                        low_fee=fees,
                    )
                    ranks.append((d.nav.iloc[-1] / cap - 1, rule))
                best, r = max(ranks)
                before = carry
                if r != "cash":
                    d, _, _ = simulate(
                        market,
                        mapping,
                        {},
                        r,
                        carry,
                        f"{year}-01-01",
                        min(END, f"{year}-12-31"),
                        low_fee=fees,
                    )
                    carry = d.nav.iloc[-1]
                rows.append(
                    dict(
                        capital=cap,
                        low_fee=fees,
                        year=year,
                        last_training_close=cutoff,
                        winner=r,
                        past_return=best,
                        start_nav=before,
                        end_nav=carry,
                        forward_profit=carry - before,
                    )
                )
            for s in BENCH:
                d = stocks[s].loc["2024-01-01":END]
                for frac in (False, True):
                    p = d.raw_open.iloc[0]
                    q = quantity(cap, p, frac, fees)
                    stake = p * q
                    terminal = stake * d.close.iloc[-1] / d.open.iloc[0]
                    net = (
                        terminal
                        - stake
                        - cost(stake, q, False, fees)
                        - cost(
                            terminal, q * d.unit.iloc[0] / d.unit.iloc[-1], True, fees
                        )
                        if q
                        else 0
                    )
                    ctrl.append(
                        dict(
                            capital=cap,
                            symbol=s,
                            low_fee=fees,
                            fractional=frac,
                            initial_quantity=q,
                            profit=net,
                            end_nav=cap + net,
                        )
                    )
    dump(pd.DataFrame(rows), "walk_forward_selection.csv")
    dump(pd.DataFrame(ctrl), "funded_benchmarks.csv")


if __name__ == "__main__":
    main()
