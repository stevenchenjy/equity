"""Counterfactual instrument economics on the same underlying decisions, under separate accounts."""

import math
import numpy as np
import pandas as pd
from common import OUT
from replay import CAPITAL, Tape
from signals_wide import dump
from engine import quantity, cost, settlement_index, settlement
from instruments import option_value
from prices import bars


def run():
    trades = pd.read_csv(
        OUT / "trade_attribution.csv.gz", parse_dates=["entry", "exit"]
    )
    # Comparison calendar uses the same underlying entries/exits in every route and capital.
    # This deliberately holds the signal selection fixed and never invents an option-chain fill.
    intraday = pd.read_csv(OUT / "intraday.csv.gz").set_index(
        ["entry_day", "rule", "symbol"]
    )
    tape = Tape()
    products = {
        s: bars(s) for s in ("NVDL", "NVDD", "TQQQ", "SQQQ", "CONL", "CONI", "SPY")
    }
    links = {"NVDA": ("NVDL", "NVDD"), "COIN": ("CONL", "CONI")}
    output = []
    for (rule, mode), group in trades[trades.side == 1].groupby(["profile", "mode"]):
        if mode != "cash":
            continue
        group = group.sort_values("entry")
        for cap in CAPITAL:
            for instr in (
                "whole",
                "fractional",
                "margin_1_5x",
                "short_underlying",
                "issuer_2x",
                "issuer_inverse",
                "index_3x",
                "index_inverse",
                "long_call",
                "long_put",
                "call_vertical",
                "put_vertical",
                "hedged_stock",
                "cash",
            ):
                cash = float(cap)
                available = 0
                fits = 0
                missing = 0
                fees = 0.0
                default = False
                low_nav = cash
                marks = [cash]
                for row in group[group.capital == cap].itertuples():
                    i = tape.days.get_loc(row.entry)
                    j = tape.days.get_loc(row.exit)
                    if i < available or cash <= 0 or instr == "cash":
                        continue
                    s = row.symbol
                    m = tape.data(s)
                    if m is None:
                        missing += 1
                        continue
                    raw = m[i, 2]
                    close = m[j, 0 if row.reason == "next open stop" else 1]
                    if (
                        row.reason == "verified cash corporate action"
                        and s in tape.actions
                    ):
                        close = tape.actions[s][1] * m[i, 0] / raw
                    if rule in ("opening_range", "vwap_recovery"):
                        if instr in (
                            "issuer_2x",
                            "issuer_inverse",
                            "index_3x",
                            "index_inverse",
                            "hedged_stock",
                        ):
                            missing += 1
                            continue
                        point = intraday.loc[(str(row.entry.date()), rule, s)]
                        raw = point.entry
                        close = point.exit * m[i, 0] / raw
                    if not np.isfinite(raw + close) or raw <= 0:
                        missing += 1
                        continue
                    move = close / m[i, 0] - 1
                    days = (row.exit - row.entry).days
                    if instr in (
                        "long_call",
                        "long_put",
                        "call_vertical",
                        "put_vertical",
                    ):
                        if row.hold > 20 or days > 30:
                            missing += 1
                            continue
                        h = m[max(0, i - 22) : i, 1]
                        rr = h[1:] / h[:-1] - 1
                        if len(rr) < 20 or not np.isfinite(rr).all():
                            missing += 1
                            continue
                        iv = max(0.10, np.std(rr, ddof=1) * math.sqrt(252))
                        strike = max(1, round(raw))
                        sign = -1 if "put" in instr else 1
                        debit = option_value(
                            raw, strike, 30, iv, sign, "vertical" in instr, True
                        )
                        end = option_value(
                            raw * (1 + move),
                            strike,
                            max(0, 30 - days),
                            iv,
                            sign,
                            "vertical" in instr,
                            False,
                        )
                        if "vertical" in instr and (
                            debit >= max(1, round(0.05 * strike)) * 100 or debit <= 0
                        ):
                            continue
                        units = math.floor(cash / debit) if debit > 0 else 0
                        if not units:
                            continue
                        pnl = units * (end - debit)
                        charges = 0.0
                        lag = 1
                    else:
                        sign = -1 if instr == "short_underlying" else 1
                        lev = 1.5 if instr == "margin_1_5x" else 1.0
                        # Index products are overlay controls, not issuer substitutes.
                        ticker = None
                        if instr.startswith("issuer"):
                            if s not in links:
                                missing += 1
                                continue
                            ticker = links[s][int(instr == "issuer_inverse")]
                        if instr.startswith("index"):
                            ticker = "SQQQ" if instr == "index_inverse" else "TQQQ"
                        if ticker:
                            f = products[ticker]
                            if row.entry not in f.index or row.exit not in f.index:
                                missing += 1
                                continue
                            raw = f.at[row.entry, "raw_open"]
                            move = (
                                f.at[
                                    row.exit,
                                    "open"
                                    if row.reason == "next open stop"
                                    else "close",
                                ]
                                / f.at[row.entry, "open"]
                                - 1
                            )
                        if not np.isfinite(raw + move) or raw <= 0:
                            missing += 1
                            continue
                        q = quantity(
                            cash * lev * (0.75 if instr == "hedged_stock" else 1),
                            raw,
                            instr == "fractional",
                            False,
                        )
                        if not q:
                            continue
                        v = q * raw
                        charges = cost(v, q, sign < 0, False) + cost(
                            max(0, v * (1 + move)), q, sign > 0, False
                        )
                        interest = (
                            (max(0, v - cash) * 0.08 + (v * 0.10 if sign < 0 else 0))
                            * days
                            / 365
                        )
                        pnl = sign * v * move - charges - interest
                        if instr == "hedged_stock":
                            f = products["SQQQ"]
                            if row.entry not in f.index or row.exit not in f.index:
                                missing += 1
                                continue
                            hp = f.at[row.entry, "raw_open"]
                            qs = quantity(cash * 0.25, hp, False, False)
                            hedge = qs * hp
                            hm = f.at[row.exit, "close"] / f.at[row.entry, "open"] - 1
                            if qs:
                                hf = cost(hedge, qs, False, False) + cost(
                                    hedge * (1 + hm), qs, True, False
                                )
                                charges += hf
                                pnl += hedge * hm - hf
                        lag = settlement(row.exit)
                    cash += pnl
                    low_nav = min(low_nav, cash)
                    marks.append(cash)
                    fits += 1
                    fees += charges
                    default |= cash <= 0
                    available = settlement_index(tape.days, j, lag)
                a = np.array(marks)
                output.append(
                    dict(
                        strategy=rule,
                        capital=cap,
                        instrument=instr,
                        net_dollars=cash - cap,
                        trades=fits,
                        missing=missing,
                        fees_ex_option_embedded=fees,
                        drawdown=-min(a / np.maximum.accumulate(a) - 1),
                        capital_failure=default,
                    )
                )
    dump(pd.DataFrame(output), "instrument_routes.csv")


if __name__ == "__main__":
    run()
