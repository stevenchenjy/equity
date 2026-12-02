"""Paired formation-date stock opportunity experiments at observed open/close."""

import numpy as np
import pandas as pd

from inputs import RESULT, dump
from market import market, daily_scores, members
from statistics_tools import paired

RULES = [
    "immediate",
    "next_close",
    "delay_3",
    "staged",
    "trend",
    "pullback",
    "vol_entry",
    "valuation",
    "time_exit",
    "thesis_exit",
    "vol_stop",
    "trailing",
    "take_half",
]


def fill_clock(rule, adjusted, opens, decision, end, trend, vol, valuation, thesis):
    """Return (session, close_execution, fraction of starting budget) and locked exit."""
    first = decision + 1
    eligible = range(first, min(end, first + 5))
    if rule == "next_close":
        return [(first, True, 1.0)], end, 1.0
    if rule == "delay_3":
        return ([(first + 3, False, 1.0)] if first + 3 < end else []), end, 1.0
    if rule == "staged":
        return (
            [(j, False, 1 / 3) for j in [first, first + 2, first + 4] if j < end],
            end,
            1.0,
        )
    if rule in ("trend", "pullback"):
        previous = lambda j: (
            adjusted[j - 1] > trend[j - 1]
            if rule == "trend"
            else adjusted[j - 1] <= adjusted[decision] * 0.98
        )
        when = next((j for j in eligible if previous(j)), None)
        return ([] if when is None else [(when, False, 1.0)]), end, 1.0
    if rule == "valuation" and not valuation:
        return [], end, 1.0
    fraction = min(1.0, 0.20 / (vol * np.sqrt(252))) if rule == "vol_entry" else 1.0
    if rule == "time_exit":
        return [(first, False, fraction)], min(end, first + 10), 1.0
    peak = opens[first]
    for j in range(first, end - 1):
        peak = max(peak, adjusted[j])
        hit = (
            (rule == "thesis_exit" and thesis[j])
            or (
                rule == "vol_stop"
                and adjusted[j] <= opens[first] * (1 - 2 * vol * np.sqrt(5))
            )
            or (rule == "trailing" and adjusted[j] <= peak * 0.92)
            or (rule == "take_half" and adjusted[j] >= opens[first] * 1.08)
        )
        if hit:
            return (
                [(first, False, fraction)],
                j + 1,
                (0.5 if rule == "take_half" else 1.0),
            )
    return [(first, False, fraction)], end, 1.0


def slot(plan, close, op, raw, raw_open, rates, decision, end, cost):
    entries, exit_date, exit_fraction = plan
    buys = {d: (at_close, f) for d, at_close, f in entries}
    cash, units, fees, turnover = 1.0, 0.0, 0.0, 0.0
    gaps, adverse, delays = [], [], []
    exit_gap = np.nan
    navs = []
    earned_cash = 0.0
    for j in range(decision + 1, end + 1):
        interest = cash * rates[j]
        earned_cash += interest
        cash += interest
        if j in (exit_date, end) and units:
            price = op[j]
            if j < end:
                exit_gap = raw_open[j] / raw[j - 1] - 1
            qty = units * (exit_fraction if j < end else 1.0)
            value = qty * price
            cash += value * (1 - cost)
            units -= qty
            fees += cost * value
            turnover += value
        if j in buys:
            at_close, f = buys[j]
            price = close[j] if at_close else op[j]
            qty = min(f / close[j - 1], cash / (price * (1 + cost)))
            value = qty * price
            if value > 0:
                cash -= value * (1 + cost)
                units += qty
                fees += value * cost
                turnover += value
                gaps.append(raw_open[j] / raw[j - 1] - 1)
                adverse.append(
                    (op[j + 1] / price if at_close else close[j] / price) - 1
                )
                delays.append(j - decision)
        if j < end:
            navs.append(units * close[j] / (cash + units * close[j]))
    return dict(
        net_return=cash - 1,
        execution_cost=fees,
        turnover=turnover,
        mean_invested=np.mean(navs),
        missed=not bool(gaps),
        mean_entry_raw_gap=np.mean(gaps) if gaps else np.nan,
        mean_postfill_return=np.mean(adverse) if adverse else np.nan,
        first_fill_delay=min(delays, default=np.nan),
        cash_interest=earned_cash,
        early_exit=(exit_date < end),
        exit_gap=exit_gap,
    )


def run(out=RESULT):
    out.mkdir(exist_ok=True, parents=True)
    m = market()
    scoremaps = daily_scores(m)
    decisions = pd.DatetimeIndex(sorted(m.signals.decision.unique()))
    trend = m.adjusted.rolling(50).mean()
    vol = m.adjusted.pct_change(fill_method=None).rolling(63).std()
    medians = {}
    for cohort, score in scoremaps.items():
        medians[cohort] = pd.Series(
            {
                d: score.loc[d, list(members(d))].median()
                for d in m.dates[m.dates >= decisions[0]]
            }
        )
    rows = []
    for cohort, score in scoremaps.items():
        below = score.lt(medians[cohort], axis=0)
        for date, next_date in zip(decisions[:-1], decisions[1:]):
            i = m.dates.get_loc(date)
            e = m.dates.get_loc(next_date) + 1
            formation = m.signals[m.signals.decision == date].sort_values(
                [cohort, "symbol"], ascending=[False, True]
            )
            for sym in formation.head(6).symbol:
                close = m.adjusted[sym].to_numpy()
                op = m.adjopen[sym].to_numpy()
                raw = m.raw[sym].to_numpy()
                raw_open = m.open[sym].to_numpy()
                if not np.isfinite(op[i + 1 : e + 1]).all():
                    raise ValueError(f"missing matched open {date} {sym}")
                value_gate = (
                    m.valuation.loc[date, sym] >= m.valuation.loc[date].median()
                )
                for rule in RULES:
                    plan = fill_clock(
                        rule,
                        close,
                        op,
                        i,
                        e,
                        trend[sym].to_numpy(),
                        vol.loc[date, sym],
                        value_gate,
                        below[sym].to_numpy(),
                    )
                    for bps in [5, 20]:
                        row = slot(
                            plan, close, op, raw, raw_open, m.rate, i, e, bps / 10000
                        )
                        rows.append(
                            dict(
                                cohort=cohort,
                                decision=date,
                                window_end=m.dates[e],
                                symbol=sym,
                                rule=rule,
                                bps=bps,
                                cash_return=np.prod(1 + m.rate[i + 1 : e + 1]) - 1,
                                formation_raw_gap=raw_open[i + 1] / raw[i] - 1,
                                **row,
                            )
                        )
    slots = pd.DataFrame(rows)
    b = slots[slots.rule == "immediate"][
        ["cohort", "decision", "symbol", "bps", "net_return"]
    ].rename(columns={"net_return": "baseline"})
    slots = slots.merge(b, on=["cohort", "decision", "symbol", "bps"], validate="m:1")
    slots["opportunity_cost_vs_immediate"] = slots.baseline - slots.net_return
    slots["missed_immediate_excess"] = np.where(
        slots.missed, slots.baseline - slots.cash_return, np.nan
    )
    slots["entry_up_gap"] = slots.mean_entry_raw_gap > 0
    dump(slots, out / "opportunity_slots.csv.gz")
    summaries = []
    for period, sub in [
        ("all", slots),
        ("through_2023", slots[slots.window_end.dt.year <= 2023]),
        ("2024plus", slots[slots.decision.dt.year >= 2024]),
    ] + [(str(y), slots[slots.decision.dt.year == y]) for y in [2024, 2025, 2026]]:
        g = sub.groupby(["cohort", "rule", "bps"])
        summaries.append(
            g.agg(
                opportunities=("net_return", "size"),
                formation_dates=("decision", "nunique"),
                mean_return=("net_return", "mean"),
                mean_return_vs_immediate=(
                    "opportunity_cost_vs_immediate",
                    lambda s: -s.mean(),
                ),
                mean_cost=("execution_cost", "mean"),
                mean_turnover=("turnover", "mean"),
                mean_invested=("mean_invested", "mean"),
                missed_fraction=("missed", "mean"),
                mean_missed_excess=("missed_immediate_excess", "mean"),
                mean_entry_gap=("mean_entry_raw_gap", "mean"),
                entry_gap_p05=("mean_entry_raw_gap", lambda s: s.quantile(0.05)),
                entry_gap_p95=("mean_entry_raw_gap", lambda s: s.quantile(0.95)),
                mean_postfill_return=("mean_postfill_return", "mean"),
                early_exits=("early_exit", "sum"),
                mean_early_exit_gap=("exit_gap", "mean"),
                mean_first_fill_delay=("first_fill_delay", "mean"),
            )
            .reset_index()
            .assign(period=period)
        )
    dump(pd.concat(summaries), out / "entry_summary.csv")
    subset = slots[(slots.bps == 5) & (slots.rule != "immediate")]
    tests = []
    for period, sub in [
        ("all", subset),
        ("2024plus", subset[subset.decision.dt.year >= 2024]),
    ]:
        panel = -sub.pivot_table(
            index="decision",
            columns=["cohort", "rule"],
            values="opportunity_cost_vs_immediate",
            aggfunc="mean",
        )
        stats = paired(panel.to_numpy(), 3)
        for col, *numbers in zip(panel.columns, *stats):
            tests.append([period, *col, len(panel), *numbers])
    dump(
        pd.DataFrame(
            tests,
            columns=[
                "period",
                "cohort",
                "rule",
                "formation_dates",
                "mean_difference",
                "lower",
                "upper",
                "p",
                "holm_p",
            ],
        ),
        out / "entry_inference.csv",
    )


if __name__ == "__main__":
    import argparse
    from pathlib import Path

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=RESULT)
    run(parser.parse_args().out)
