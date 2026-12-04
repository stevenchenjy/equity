"""Research simulator. No broker interface. Account cash and model routes are separate."""

import math
from collections import defaultdict
from dataclasses import dataclass
import numpy as np
import pandas as pd
from signals import HOLDS, SHORT, INTRA


@dataclass
class Leg:
    symbol: str
    side: int
    quantity: float
    raw: float
    basis: float
    stake: float
    entry_fee: float
    last: float


def cost(value, units, sell, low_fee, slippage=0.001, ticket=0.0):
    spread_slippage = value * slippage + ticket
    if low_fee:
        return (
            spread_slippage
            + 0.000003 * units
            + (max(0.01, 0.0000206 * value) if sell else 0.0)
        )
    return spread_slippage + 2.02 + 0.05 * math.ceil(units)


def quantity(budget, price, frac, low_fee, slippage=0.001, ticket=0.0, sell=False):
    if budget <= 0:
        return 0
    precision = 10000 if frac else 1
    lo, hi = 0, math.floor(budget / price * precision)
    while lo < hi:
        middle = (lo + hi + 1) // 2
        units = middle / precision
        value = units * price
        if value + cost(value, units, sell, low_fee, slippage, ticket) <= budget:
            lo = middle
        else:
            hi = middle - 1
    q = lo / precision
    if frac and q * price < 5:
        return 0
    return q


def settlement(day):
    return 1 if day >= pd.Timestamp("2024-05-28") else 2


def settlement_index(calendar, index, lag):
    # US equities can trade on Columbus Day and Veterans Day without dollar settlement.
    # DTC processed normally on 2023-11-10, when Veterans Day fell on Saturday.
    while lag:
        index += 1
        if index >= len(calendar):
            return index + lag - 1
        d = calendar[index]
        october = d.month == 10 and d.weekday() == 0 and 8 <= d.day <= 14
        veterans = d.month == 11 and (d.day == 11 or (d.day == 12 and d.weekday() == 0))
        if not (october or veterans):
            lag -= 1
    return index


class Market:
    def __init__(self, stocks):
        self.dates = stocks["SPY"].index
        self.pos = {d: i for i, d in enumerate(self.dates)}
        self.data = {
            s: f.reindex(self.dates).to_dict("list") for s, f in stocks.items()
        }

    def at(self, s, i, col):
        return self.data[s][col][i]


def simulate(
    m,
    signals,
    intr,
    rule,
    capital,
    start,
    end,
    *,
    leverage=1.0,
    frac=False,
    low_fee=False,
    unavailable=False,
    borrow_rate=0.10,
    slippage=0.001,
    ticket=0.0,
):
    first = m.dates.searchsorted(pd.Timestamp(start))
    last = m.dates.searchsorted(pd.Timestamp(end), side="right") - 1
    daily = []
    trades = []
    rejects = defaultdict(int)
    cash = float(capital)
    pending = defaultdict(float)
    legs = []
    start_i = due = -1
    stop = False
    carry = 0.0
    loan = 0.0
    prev_nav = cash
    capped = False
    is_margin = rule in SHORT or leverage > 1
    for i in range(first, last + 1):
        day = m.dates[i]
        pending.pop(i, None)
        day_exposure = 0.0
        matched_pnl = 0.0
        turn = 0.0
        day_fees = 0.0
        reason = ""
        if legs:
            days = (day - m.dates[i - 1]).days
            debit = (
                days
                / 365
                * (loan * 0.09 + sum(x.last for x in legs if x.side < 0) * borrow_rate)
            )
            carry += debit
            cash -= debit
            ref0 = m.at("SPY", i - 1, "close")
            ref1 = m.at("SPY", i, "open" if stop else "close")
            matched_pnl = sum(x.side * x.last for x in legs) * (ref1 / ref0 - 1)
            day_exposure = sum(x.last for x in legs)
        elif not capped:
            item = intr.get((day, rule)) if rule in INTRA else None
            sympair = signals.get((m.dates[i - 1], rule)) if i > 0 else None
            if rule in INTRA:
                sympair = (item[2], "") if item else None
            if sympair:
                if unavailable and rule in SHORT:
                    rejects["no verified short locate"] += 1
                    sympair = None
            if sympair:
                a, b = sympair
                spec = [(a, -1 if b == "short" else 1)]
                if b and b != "short":
                    spec.append((b, -1))
                liquid = max(0, cash - sum(pending.values()))
                budget = (
                    (cash * leverage if is_margin else liquid) / len(spec)
                    if spec
                    else 0
                )
                trial = []
                for s, side in spec:
                    raw = item[3] if item else m.at(s, i, "raw_open")
                    op = m.at(s, i, "open")
                    if not np.isfinite(raw) or raw <= 0:
                        rejects["missing live product or bar"] += 1
                        break
                    q = quantity(
                        budget, raw, frac, low_fee, slippage, ticket, sell=side < 0
                    )
                    if not q:
                        rejects["cash or lot size"] += 1
                        break
                    # Prior known ADV limits the ticket to 0.1% of one day’s turnover.
                    if q * raw > m.at(s, i - 1, "dollar_vol") * 0.001:
                        break
                    stake = q * raw
                    trial.append(
                        Leg(
                            s,
                            side,
                            q,
                            raw,
                            op if not item else raw,
                            stake,
                            cost(stake, q, side < 0, low_fee, slippage, ticket),
                            stake,
                        )
                    )
                if trial and len(trial) == len(spec):
                    legs = trial
                    start_i = i
                    due = min(last, i + HOLDS[rule] - 1)
                    open_clock = str(item[0]) if item else str(day.date()) + " 09:30 ET"
                    sig_day = str(day.date() if item else m.dates[i - 1].date())
                    if item:
                        sig_day = (
                            str(item[0] - pd.Timedelta(minutes=5))
                            + " bar, completed before entry"
                        )
                    carry = 0.0
                    loan = max(0.0, sum(x.stake for x in legs if x.side > 0) - cash)
                    for x in legs:
                        cash -= x.side * x.stake + x.entry_fee
                        day_fees += x.entry_fee
                        turn += x.stake
                    ref0 = item[5] if item else m.at("SPY", i, "open")
                    ref1 = item[6] if item else m.at("SPY", i, "close")
                    if not np.isfinite(ref0 + ref1):
                        raise ValueError(("missing benchmark", day, rule))
                    matched_pnl = sum(x.stake * x.side for x in legs) * (
                        ref1 / ref0 - 1
                    )
                    day_exposure = sum(x.stake for x in legs)
        if legs:
            for x in legs:
                if rule in INTRA:
                    close = intr[day, rule][4]
                    mark = close
                else:
                    mark = m.at(x.symbol, i, "open" if stop else "close")
                if not np.isfinite(mark):
                    raise ValueError(("missing held mark", day, x.symbol, rule))
                x.last = x.stake * mark / x.basis
            nav = cash + sum(x.side * x.last for x in legs)
            maintenance = is_margin and nav < 0.30 * sum(x.last for x in legs)
            if stop or i >= due:
                reason = (
                    "next open risk exit"
                    if stop
                    else ("sample end" if i == last else "time exit")
                )
                group_pnl = -carry
                for x in legs:
                    exit_raw = (
                        intr[day, rule][4]
                        if rule in INTRA
                        else m.at(x.symbol, i, "raw_open" if stop else "raw_close")
                    )
                    # Adjust closing units for splits. Total-return adjustment also credits distributions.
                    split = m.at(x.symbol, start_i, "unit") / m.at(x.symbol, i, "unit")
                    fee = cost(
                        x.last,
                        x.quantity * split,
                        x.side > 0,
                        low_fee,
                        slippage,
                        ticket,
                    )
                    pnl = x.side * (x.last - x.stake) - fee - x.entry_fee
                    group_pnl += pnl
                    day_fees += fee
                    turn += x.last
                    cash += x.side * x.last - fee
                    if not is_margin and x.side > 0:
                        pending[settlement_index(m.dates, i, settlement(day))] += max(
                            0, x.last - fee
                        )
                    trades.append(
                        dict(
                            signal_time=sig_day,
                            entry_time=open_clock,
                            entry_date=m.dates[start_i],
                            exit_date=day,
                            exit_clock="open" if stop else "close",
                            symbol=x.symbol,
                            side=x.side,
                            entry_qty=x.quantity,
                            raw_entry=x.raw,
                            raw_exit=exit_raw,
                            notional=x.stake,
                            net_leg_before_carry=pnl,
                            entry_cost=x.entry_fee,
                            exit_cost=fee,
                            days=(day - m.dates[start_i]).days,
                            reason=reason,
                        )
                    )
                trades[-1]["basket_net"] = group_pnl
                trades[-1]["carry"] = carry
                legs = []
                stop = False
                if cash <= 0:
                    capped = True
            elif maintenance or any(
                x.side * (x.last / x.stake - 1) <= -0.08 for x in legs
            ):
                stop = True
                if maintenance:
                    rejects["maintenance trigger"] += 1
        nav = cash + sum(x.side * x.last for x in legs)
        daily.append(
            dict(
                date=day,
                nav=nav,
                net_return=nav / prev_nav - 1 if prev_nav > 0 else 0,
                gross_exposure=day_exposure / prev_nav if prev_nav > 0 else 0,
                exposure_matched_spy=matched_pnl / prev_nav if prev_nav > 0 else 0,
                cost=day_fees,
                turnover=turn,
            )
        )
        prev_nav = nav
    return pd.DataFrame(daily), pd.DataFrame(trades), dict(rejects)
