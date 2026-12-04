"""Route comparisons on the same stock signals. Hypothetical premiums never enter stock results."""

import sys
import math
import pandas as pd
import numpy as np
from market import EX, OUT, PRODUCTS, bars
from study import CAPITAL, dump
from engine import quantity, cost, settlement, settlement_index

sys.path.insert(0, str(EX / "multi_strategy/options_model"))
from model import put, quote


def premium(spot, strike, days, iv, sign):
    value = put(spot, strike, days, iv, 0.04, 0)[0]
    if sign > 0:
        value += spot - strike * math.exp(-0.04 * days / 365)
    return max(0, value)


def option_value(s, k, days, iv, sign, spread, entry):
    leglist = [(k, 1)]
    if spread:
        leglist.append((max(1, k + sign * max(1, round(0.05 * k))), -1))
    price = 0
    for strike, direction in leglist:
        mid = premium(s, strike, days, iv, sign)
        bid, ask = quote(
            mid, dict(min_half_spread_points=0.05, half_spread_fraction=0.10)
        )
        value = (ask if (direction > 0) == entry else bid) if days else mid
        price += direction * value * 100
    return max(0, price + (0.65 if entry else -0.65) * len(leglist) * (days > 0))


def main():
    trades = pd.read_csv(OUT / "trades.csv.gz", parse_dates=["entry_date", "exit_date"])
    selected = trades[
        (trades.capital == 25000)
        & (trades.window == "holdout")
        & (
            trades.rule.isin(
                [
                    "gap_reverse",
                    "residual",
                    "deterioration_short",
                    "momentum",
                    "relative_volume",
                    "earnings",
                ]
            )
        )
        & (trades["mode"].isin(["cash", "model_1x"]))
    ].drop_duplicates(["universe", "rule", "entry_date", "symbol"])
    raw = {s: bars(s) for s in set(selected.symbol) | set(PRODUCTS) | {"SPY", "QQQ"}}
    calendar = raw["SPY"].index
    iv = {
        s: d.close.pct_change(fill_method=None).rolling(20).std().shift()
        * np.sqrt(252)
        * 1.25
        for s, d in raw.items()
    }
    records = []
    summary = []
    for (uni, rule), g in selected.groupby(["universe", "rule"]):
        for cap in CAPITAL:
            for mode in [
                "ordinary",
                "signed_1x",
                "actual_bull_ETF",
                "actual_inverse_ETF",
                "same_parent_bull_control",
                "same_parent_inverse_control",
                "long_option_30d",
                "vertical_30d",
                "long_option_7d",
                "vertical_7d",
            ]:
                cash = float(cap)
                block_until = -1
                for row in g.itertuples():
                    s = row.symbol
                    ent = row.entry_date
                    exit = row.exit_date
                    i = calendar.get_loc(ent)
                    j = calendar.get_loc(exit)
                    route = s
                    basis = "historical bar simulation"
                    status = "filled"
                    units = 0
                    pnl = 0
                    sp = raw[s].at[ent, "raw_open"]
                    xfield = "raw_open" if row.exit_clock == "open" else "raw_close"
                    sign = int(row.side)
                    if "ETF" in mode or "parent_" in mode:
                        mp = {"NVDA": ("NVDL", "NVDD"), "COIN": ("CONL", "CONI")}
                        product = mp.get(s, (None, None))[int("inverse" in mode)]
                        if (
                            product is None
                            or ent not in raw[product].index
                            or exit not in raw[product].index
                        ):
                            status = "no observed matching product"
                        elif "ETF" in mode:
                            route = product
                    if i < block_until:
                        status = "proceeds unsettled"
                    if status == "filled" and ("option" in mode or "vertical" in mode):
                        basis = "theoretical premium and cash-settled payoff"
                        term = 7 if "7d" in mode else 30
                        # Synthetic contract expires on the last regular session on or before the term.
                        expiry = calendar[
                            : calendar.searchsorted(
                                ent + pd.Timedelta(days=term), side="right"
                            )
                        ][-1]
                        effective_days = (
                            (expiry - ent).days if expiry < calendar[-1] else term
                        )
                        actual_exit = (
                            min(expiry, exit) if expiry < calendar[-1] else exit
                        )
                        dte = max(0, effective_days - (actual_exit - ent).days)
                        end_field = (
                            "raw_close" if actual_exit != exit or dte == 0 else xfield
                        )
                        spot = (
                            raw[s].at[actual_exit, end_field]
                            * raw[s].at[ent, "unit"]
                            / raw[s].at[actual_exit, "unit"]
                        )
                        strike = max(1, round(sp))
                        vol = max(0.25, min(2, iv[s].loc[ent]))
                        debit = option_value(
                            sp,
                            strike,
                            effective_days,
                            vol,
                            sign,
                            "vertical" in mode,
                            True,
                        )
                        credit = option_value(
                            spot, strike, dte, vol, sign, "vertical" in mode, False
                        )
                        units = math.floor(cash / debit) if debit > 0 else 0
                        pnl = units * (credit - debit)
                        if units:
                            block_until = settlement_index(
                                calendar, calendar.get_loc(actual_exit), 1
                            )
                    elif status == "filled":
                        d = raw[route]
                        px = d.at[ent, "raw_open"]
                        pxret = (
                            d.at[exit, "open" if row.exit_clock == "open" else "close"]
                            / d.at[ent, "open"]
                            - 1
                        )
                        direction = (
                            -1
                            if mode == "same_parent_inverse_control"
                            else (sign if mode == "signed_1x" else 1)
                        )
                        if direction < 0:
                            basis = "theoretical stock borrow at 10% annually"
                        units = quantity(cash, px, False, False)
                        stake = units * px
                        carry = (
                            stake * 0.10 * (exit - ent).days / 365
                            if direction < 0
                            else 0
                        )
                        pnl = (
                            stake * direction * pxret
                            - cost(stake, units, direction < 0, False)
                            - cost(
                                stake * (1 + pxret),
                                units * d.at[ent, "unit"] / d.at[exit, "unit"],
                                direction > 0,
                                False,
                            )
                            - carry
                            if units
                            else 0
                        )
                        if units:
                            block_until = settlement_index(
                                calendar, j, settlement(exit)
                            )
                    if status == "filled" and not units:
                        status = "unaffordable"
                    cash += pnl
                    records.append(
                        dict(
                            universe=uni,
                            rule=rule,
                            capital=cap,
                            mode=mode,
                            symbol=s,
                            route=route,
                            entry=ent,
                            underlying_exit=exit,
                            exit_date=actual_exit
                            if ("option" in mode or "vertical" in mode)
                            and status == "filled"
                            else exit,
                            status=status,
                            quantity=units,
                            pnl=pnl,
                            nav=cash,
                            basis=basis,
                        )
                    )
                summary.append(
                    dict(
                        universe=uni,
                        rule=rule,
                        capital=cap,
                        mode=mode,
                        ending=cash,
                        profit=cash - cap,
                    )
                )
    dump(pd.DataFrame(records), "instrument_tickets.csv.gz")
    dump(pd.DataFrame(summary), "instrument_results.csv")
    risk = []
    for cap in CAPITAL:
        for side in [1, -1]:
            for lev in [1, 1.5, 2]:
                for shock in [-1, -0.50, -0.25, 0.25, 0.50, 1, 2]:
                    equity = cap * (1 + side * lev * shock)
                    gross = cap * lev * (1 + shock)
                    risk.append(
                        dict(
                            capital=cap,
                            side=side,
                            leverage=lev,
                            underlying_gap=shock,
                            equity_after_gap=equity,
                            pnl=equity - cap,
                            maintenance_call=equity < 0.30 * gross,
                            deficit=max(0, -equity),
                        )
                    )
    dump(pd.DataFrame(risk), "liquidation_scenarios.csv")


if __name__ == "__main__":
    main()
