"""Offline, next-session close simulator for total-return ETF price series."""
from collections import deque
from dataclasses import dataclass

import numpy as np
import pandas as pd


DEFAULTS = {
    "starting_capital": 100_000.0,
    "commission_bps": 0.5,
    "half_spread_bps": 1.0,
    "slippage_bps": 1.0,
    "financing_spread_bps": 150.0,
    "short_borrow_bps": 50.0,
    "initial_margin": 0.5,
    "maintenance_margin": 0.25,
    "max_gross": 2.0,
    "shortable": (),
    "short_availability": None,
}
FILL_COLUMNS = ["date", "signal_date", "symbol", "side", "units", "mark", "execution_price",
                "notional", "commission", "spread_cost", "slippage_cost", "transaction_cost", "reason"]
MATCH_COLUMNS = ["symbol", "direction", "entry_date", "exit_date", "units", "entry_mark", "exit_mark",
                 "gross_pnl", "transaction_cost", "borrow_cost", "net_pnl", "holding_days"]
ACCOUNT_COLUMNS = ["equity", "daily_return", "cash", "gross_exposure", "net_exposure", "long_exposure",
                   "short_exposure", "max_weight", "margin_utilization", "turnover", "transaction_cost",
                   "financing_cost", "borrow_cost", "cash_interest", "margin_breach", "liquidation",
                   "insolvent", "short_restricted", "order_scaled"]


@dataclass
class Lot:
    side: int
    units: float
    mark: float
    fee_per_unit: float
    date: pd.Timestamp
    borrow_meter: float


def _match(lots, symbol, date, change, mark, unit_fee, borrow_meter, closed):
    """FIFO in adjusted-price units. Each side's actual friction is charged once."""
    side = 1 if change > 0 else -1
    remaining = abs(change)
    while remaining > 0 and lots and lots[0].side != side:
        lot = lots[0]
        size = min(remaining, lot.units)
        gross = lot.side * size * (mark - lot.mark)
        fees = size * (unit_fee + lot.fee_per_unit)
        borrow = size * (borrow_meter - lot.borrow_meter) if lot.side < 0 else 0.0
        closed.append((symbol, "long" if lot.side > 0 else "short", lot.date, date, size,
                       lot.mark, mark, gross, fees, borrow, gross - fees - borrow, (date - lot.date).days))
        remaining -= size
        lot.units -= size
        if lot.units == 0:
            lots.popleft()
    if remaining > 0:
        lots.append(Lot(side, remaining, mark, unit_fee, date, borrow_meter))


def _dated(obj, name):
    if not isinstance(obj.index, pd.DatetimeIndex) or obj.index.tz is not None:
        raise ValueError(f"{name} needs a timezone-naive DatetimeIndex")
    index = obj.index
    if index.has_duplicates or not index.is_monotonic_increasing or index.hasnans or not index.equals(index.normalize()):
        raise ValueError(f"{name} dates must be unique, increasing session dates")


def _inputs(prices, targets, rates, config):
    unknown = set(config) - DEFAULTS.keys()
    if unknown:
        raise ValueError(f"unknown engine settings: {sorted(unknown)}")
    settings = {**DEFAULTS, **config}
    for key in DEFAULTS.keys() - {"shortable", "short_availability"}:
        value = settings[key]
        if not np.isfinite(value) or value < 0:
            raise ValueError(f"invalid {key}")
    if settings["starting_capital"] <= 0 or not 0 < settings["maintenance_margin"] <= settings["initial_margin"] <= 1:
        raise ValueError("positive capital and 0 < maintenance_margin <= initial_margin <= 1 required")
    if settings["max_gross"] <= 0:
        raise ValueError("max_gross must be positive")
    for obj, name in [(prices, "prices"), (targets, "targets"), (rates, "rates")]:
        _dated(obj, name)
    if prices.empty or prices.columns.has_duplicates or targets.columns.has_duplicates:
        raise ValueError("empty price panel or duplicate symbols")
    symbols = list(prices.columns)
    if set(symbols) != set(targets.columns):
        raise ValueError("target columns must match price symbols")
    if len(targets.index.difference(prices.index)):
        raise ValueError("target dates outside the simulation panel")
    marks = prices.to_numpy(dtype=float)
    if (marks <= 0).any() or np.isinf(marks).any():
        raise ValueError("available price marks must be positive finite values")
    weights = targets.reindex(index=prices.index, columns=symbols).to_numpy(dtype=float)
    absent = np.isnan(weights)
    if np.isinf(weights).any() or (absent.any(axis=1) != absent.all(axis=1)).any():
        raise ValueError("each target vector must be complete and finite or entirely missing")
    if ((weights != 0) & ~absent & np.isnan(marks)).any():
        raise ValueError("nonzero target on a missing signal mark")
    annual = rates.reindex(prices.index).to_numpy(dtype=float)
    if not np.isfinite(annual[1:]).all():
        raise ValueError("missing/nonfinite rate for an accrual interval")
    eligible = set(settings["shortable"])
    if eligible - set(symbols):
        raise ValueError("shortable includes unknown symbol")
    availability = np.tile([symbol in eligible for symbol in symbols], (len(prices), 1))
    history = settings["short_availability"]
    if history is not None:
        _dated(history, "short availability")
        if set(history.columns) != set(symbols) or history.columns.has_duplicates:
            raise ValueError("short availability columns must match prices")
        aligned = history.reindex(index=prices.index, columns=symbols)
        if not all(pd.api.types.is_bool_dtype(t) for t in aligned.dtypes) or aligned.isna().any().any():
            raise ValueError("short availability must explicitly cover every date and symbol with booleans")
        availability &= aligned.to_numpy(dtype=bool)
    return settings, symbols, marks, weights, annual, availability


def _orders(weights, prior_units, prior_marks, equity, available, gross_limit):
    """Unit redemptions and fixed-dollar increases, decided at the signal close."""
    desired = weights.copy()
    short_restricted = ((desired < 0) & ~available).any()
    desired[~available] = np.maximum(desired[~available], 0)
    gross = np.abs(desired).sum()
    scaled = gross > gross_limit + 1e-12
    if scaled:
        desired *= gross_limit / gross
    values = prior_units * prior_marks
    target = desired * max(equity, 0)
    same_side = np.sign(target) == np.sign(values)
    retained = np.where(same_side, np.sign(values) * np.minimum(abs(values), abs(target)), 0.0)
    reductions = np.divide(retained, prior_marks, out=np.zeros_like(retained), where=prior_marks > 0) - prior_units
    reductions[same_side & (abs(target) >= abs(values))] = 0.0
    additions = target - retained
    # Reserve the initial-margin limit and prevent unintended borrowing on unlevered targets.
    fill_limit = min(gross_limit, max(1.0, np.abs(desired).sum()))
    return reductions, additions, fill_limit, short_restricted, scaled


def simulate(prices, targets, rates, config=None):
    """Return daily account states, simulated fills, and FIFO matched closed trades.

    Input weights are decisions at a session close. The first price row is a pure
    cash anchor. Rates on each later row apply to the interval ending that day.
    Leading missing marks are permitted for pre-inception inactive instruments.
    """
    settings, symbols, marks, targets_array, annual, availability = _inputs(prices, targets, rates, config or {})
    date_index = prices.index.rename("date")
    n_days, n_symbols = marks.shape
    valid = np.isfinite(marks)
    marks = np.nan_to_num(marks, nan=0.0)
    commission, spread, slip = [settings[k] / 10_000 for k in ("commission_bps", "half_spread_bps", "slippage_bps")]
    friction = commission + spread + slip
    if friction >= 1:
        raise ValueError("one-way execution costs must be below 100%")
    borrow_rate = settings["short_borrow_bps"] / 10_000
    financing_spread = settings["financing_spread_bps"] / 10_000
    initial_cap = min(settings["max_gross"], 1 / settings["initial_margin"])
    maintenance = settings["maintenance_margin"]
    day_lengths = np.diff(date_index.to_numpy(dtype="datetime64[D]")).astype(float) / 365.0
    rows = np.zeros((n_days, len(ACCOUNT_COLUMNS) + n_symbols))
    cash = prior_equity = settings["starting_capital"]
    units = np.zeros(n_symbols)
    borrow_meter = np.zeros(n_symbols)
    lots = [deque() for _ in symbols]
    fills, closed = [], []
    pending = None
    defaulted = False
    previous_short = previous_gross = 0.0
    for i, date in enumerate(date_index):
        mark = marks[i]
        if ((units != 0) & ~valid[i]).any():
            raise ValueError(f"missing held mark on {date.date()}")
        interest = financing = borrow = fee = traded = 0.0
        scaled = restricted = forced = False
        if i and (not defaulted or previous_gross > 0):
            fraction = day_lengths[i - 1]
            free_cash = cash - previous_short
            interest = max(free_cash, 0) * annual[i] * fraction
            financing = max(-free_cash, 0) * max(annual[i] + financing_spread, 0) * fraction
            borrow = previous_short * borrow_rate * fraction
            borrow_meter += marks[i - 1] * borrow_rate * fraction
            cash += interest - financing - borrow
        if pending is not None:
            reductions, additions, limit, restricted, scaled, reason = pending
            denied_short = (additions < 0) & ~availability[i]
            if denied_short.any():
                additions[denied_short] = 0.0
                restricted = True
            if ((additions != 0) & ~valid[i]).any():
                raise ValueError(f"missing execution mark on {date.date()}")
            value = units * mark
            equity_before = cash + value.sum()
            reduced_notional = np.abs(reductions * mark).sum()
            gross_after_reduction = np.abs((units + reductions) * mark).sum()
            add_notional = np.abs(additions).sum()
            if add_notional:
                # gross_after + f*adds <= limit * (NAV - all execution costs)
                room = limit * (equity_before - friction * reduced_notional) - gross_after_reduction
                fraction = np.clip(room / ((1 + limit * friction) * add_notional), 0, 1)
                scaled = scaled or fraction < 1 - 1e-12
                additions = additions * fraction
            change = reductions + np.divide(additions, mark, out=np.zeros(n_symbols), where=mark > 0)
            for j in np.flatnonzero(change != 0):
                delta = change[j]
                notional = abs(delta) * mark[j]
                if notional < 1e-9 and reductions[j] != -units[j]:
                    continue
                unit_fee = friction * mark[j]
                _match(lots[j], symbols[j], date, delta, mark[j], unit_fee, borrow_meter[j], closed)
                cash -= delta * mark[j] + notional * friction
                units[j] += delta
                traded += notional
                fee += notional * friction
                execution_price = mark[j] * (1 + np.sign(delta) * (spread + slip))
                fills.append((date, date_index[i - 1], symbols[j], "buy" if delta > 0 else "sell",
                              abs(delta), mark[j], execution_price, notional, notional * commission,
                              notional * spread, notional * slip, notional * friction, reason))
            forced = reason == "margin_liquidation" and traded > 0
        value = units * mark
        equity = cash + value.sum()
        gross = np.abs(value).sum()
        short = -np.minimum(value, 0).sum()
        long = gross - short
        breach = bool(gross > 0 and maintenance * gross > equity + 1e-8)
        defaulted = defaulted or equity <= 0
        ratio = 1 / equity if equity > 0 else np.nan
        ret = equity / prior_equity - 1 if prior_equity > 0 else np.nan
        turnover = traded / prior_equity if prior_equity > 0 else np.nan
        rows[i, :len(ACCOUNT_COLUMNS)] = (equity, ret, cash, gross * ratio, (long - short) * ratio,
            long * ratio, short * ratio, np.max(np.abs(value)) * ratio, maintenance * gross * ratio,
            turnover, fee, financing, borrow, interest, breach, forced, defaulted, restricted, scaled)
        rows[i, len(ACCOUNT_COLUMNS):] = value * ratio
        pending = None
        if (breach or defaulted) and gross > 0:
            pending = (-units.copy(), np.zeros(n_symbols), initial_cap, False, False, "margin_liquidation")
        elif not defaulted:
            desired = targets_array[i]
            if not np.isnan(desired[0]):
                order = _orders(desired, units, mark, equity, availability[i], initial_cap)
                pending = (*order, "rebalance")
            else:
                recall = (units < 0) & ~availability[i]
                if recall.any():
                    pending = (np.where(recall, -units, 0.0), np.zeros(n_symbols), initial_cap, True, False, "borrow_recall")
        previous_short, previous_gross, prior_equity = short, gross, equity
    daily = pd.DataFrame(rows, columns=ACCOUNT_COLUMNS + [f"weight_{s}" for s in symbols], index=date_index)
    for name in ["margin_breach", "liquidation", "insolvent", "short_restricted", "order_scaled"]:
        daily[name] = daily[name].astype(bool)
    return daily, pd.DataFrame(fills, columns=FILL_COLUMNS), pd.DataFrame(closed, columns=MATCH_COLUMNS)
