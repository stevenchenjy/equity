"""Choose signal, size and instrument ex ante. Unverified routes are separate sensitivities."""

from collections import defaultdict
import json
import numpy as np
import pandas as pd
from replay import Tape, load_signals, START, END, CAPITAL
from engine import quantity, cost, settlement, settlement_index
from signals_wide import HOLDS, dump
from common import OUT


def run():
    tape = Tape()
    events, known, _ = load_signals(tape)
    lookup = {(e.i, e.rule, e.s): e for e in events if e.rank == 1}
    configs = json.loads((OUT / "annual_models.json").read_text())
    raw = pd.read_csv(OUT / "signals.csv.gz", parse_dates=["day"])
    px = {
        (tape.days.get_loc(x.day) + 1, x.rule, x.symbol): x.raw
        for x in raw[raw["rank"] == 1].itertuples()
    }
    days = defaultdict(list)
    for row in known:
        cfg = configs.get(str(row["year"]), {})
        key = "|".join(row[c] for c in cfg.get("columns", []))
        p = cfg.get("cells", {}).get(key)
        if p and p["lower"] > 0 and p.get("gross_mean", 0) > 0:
            days[row["i"]].append((row, p))
    sums = []
    log = []
    for capital in CAPITAL:
        for profile in ("whole_cash", "fractional_research", "aggressive_research"):
            cash = float(capital)
            busy = 0
            marks = [cash]
            picks = 0
            liqs = 0
            for i in sorted(days):
                if (
                    tape.days[i] < pd.Timestamp(START)
                    or tape.days[i] > pd.Timestamp(END)
                    or i < busy
                    or cash <= 0
                ):
                    continue
                choices = []
                for x, p in days[i]:
                    if (i, x["rule"], x["symbol"]) not in px:
                        continue
                    price = px[i, x["rule"], x["symbol"]]
                    for instr, lev, frac in [
                        ("shares", 1, False),
                        ("fractional", 1, True),
                        ("margin", 1.5, False),
                    ]:
                        if (
                            instr == "fractional"
                            and profile == "whole_cash"
                            or instr == "margin"
                            and profile != "aggressive_research"
                        ):
                            continue
                        # Prior-tail budget limits single-ticket loss to 10% or 20% of capital in this model.
                        budget = min(
                            cash * lev,
                            cash
                            * (0.20 if profile == "aggressive_research" else 0.10)
                            / max(0.01, -p["gross_q05"]),
                        )
                        q = quantity(budget, price, frac, False)
                        if not q:
                            continue
                        v = q * price
                        fees = cost(v, q, False, False) + cost(
                            v * (1 + p["gross_mean"]), q, True, False
                        )
                        finance = max(0, v - cash) * 0.08 * HOLDS[x["rule"]] * 1.5 / 365
                        floor = v * p["gross_lower"] - fees - finance
                        expected = v * p["gross_mean"] - fees - finance
                        if floor > 0:
                            choices.append(
                                (
                                    expected / HOLDS[x["rule"]],
                                    instr,
                                    x["rule"],
                                    x["symbol"],
                                    budget,
                                    frac,
                                    lev,
                                    expected,
                                    p["n"],
                                )
                            )
                if not choices:
                    continue
                _, instr, rule, s, budget, frac, lev, expected, n = max(choices)
                e = lookup.get((i, rule, s))
                if (
                    not e
                    or e.end >= len(tape.days)
                    or tape.days[e.end] > pd.Timestamp(END)
                ):
                    continue
                l = e.legs[0]
                q = quantity(budget, l.raw, frac, False)
                if not q:
                    continue
                v = q * l.raw
                start_cash = cash
                open_fee = cost(v, q, False, False)
                for k, m in enumerate(l.marks):
                    j = i + k
                    interest = (
                        max(0, v - start_cash)
                        * 0.08
                        * (tape.days[j] - tape.days[i]).days
                        / 365
                    )
                    net = start_cash + v * (m - 1) - open_fee - interest
                    liquidation = lev > 1 and net < 0.30 * v * m
                    if liquidation or j == e.end:
                        cash = net - cost(v * m, q * l.units[k], True, False)
                        marks.append(cash)
                        liqs += liquidation
                        break
                    marks.append(net)
                log.append(
                    dict(
                        capital=capital,
                        profile=profile,
                        decision=tape.days[i - 1],
                        entry=tape.days[i],
                        exit=tape.days[j],
                        symbol=s,
                        rule=rule,
                        instrument=instr,
                        quantity=q,
                        predicted_dollars=expected,
                        pnl=cash - start_cash,
                        comparables=n,
                        liquidation=liquidation,
                    )
                )
                picks += 1
                busy = (
                    settlement_index(tape.days, j, settlement(tape.days[j]))
                    if instr != "margin"
                    else j + 1
                )
            eq = np.array(marks)
            sums.append(
                dict(
                    capital=capital,
                    profile=profile,
                    pnl=cash - capital,
                    ending=cash,
                    trades=picks,
                    drawdown=-min(eq / np.maximum.accumulate(eq) - 1),
                    liquidations=liqs,
                )
            )
    dump(pd.DataFrame(sums), "allocation_profiles.csv")
    dump(
        pd.DataFrame(
            log,
            columns=[
                "capital",
                "profile",
                "decision",
                "entry",
                "exit",
                "symbol",
                "rule",
                "instrument",
                "quantity",
                "predicted_dollars",
                "pnl",
                "comparables",
                "liquidation",
            ],
        ),
        "allocation_tickets.csv",
    )


if __name__ == "__main__":
    run()
