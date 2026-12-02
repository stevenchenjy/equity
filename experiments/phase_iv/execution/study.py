"""Run predetermined offline research scenarios, historical comparisons and funding controls."""

import argparse
from datetime import date
import hashlib
import json
import math
from pathlib import Path
import sys

import numpy as np
import pandas as pd

from ledger import Instrument, Leg, MockBroker, Order, Quote

HERE = Path(__file__).resolve().parent
EXP = HERE.parents[1]
sys.path.insert(0, str(EXP / "multi_strategy/options_model"))
from model import put, quote as option_quote

SPEC = json.loads((HERE / "protocol.json").read_text())
FROZEN = json.loads((EXP / "phase_iii/forward/specification.json").read_text())[
    "allocation"
]
BULL = 3 * FROZEN
BEAR = -FROZEN
# These are observed session dates used solely as a calendar for the hypothetical prices.
market_calendar = pd.read_csv(
    EXP / "phase_ii/data/prices.csv.gz", usecols=["date"], parse_dates=["date"]
).date
CAL = tuple(
    t.date()
    for t in market_calendar
    if pd.Timestamp("2025-03-03") <= t <= pd.Timestamp("2025-04-04")
)
EXPIRY = date(2025, 4, 3)
STOCK = Instrument("QQQ*", "NDX*")
SECOND = Instrument("VALUE*", "VALUE*")
BULL_FUND = Instrument("3X*", "NDX*", kind="fund", initial=1, maintenance=0.75)
BEAR_FUND = Instrument("-3X*", "NDX*", kind="fund", initial=1, maintenance=0.75)


def option(kind, k):
    return Instrument(
        kind[0].upper() + str(k),
        "NDX*",
        kind=kind,
        multiplier=100,
        strike=k,
        expiry=EXPIRY,
        fractions=False,
        initial=1,
        maintenance=1,
    )


INSTR = [
    STOCK,
    SECOND,
    BULL_FUND,
    BEAR_FUND,
    option("call", 100),
    option("call", 110),
    option("put", 100),
    option("put", 90),
]


def synth_quotes(day, spot, other, long_fund, inverse, iv, depth=100000, locate=100000):
    out = {}
    for i in INSTR:
        if i.option:
            days = max(0, (i.expiry - day).days)
            val, g = put(spot, i.strike, days, iv, 0.04, 0)
            delta, gamma, vega, theta, _ = g
            if days == 0:
                delta = -float(spot < i.strike)
                gamma = vega = theta = 0
            if i.kind == "call":
                val = max(0, val + spot - i.strike * math.exp(-0.04 * days / 365))
                delta += 1
                if days:
                    theta -= 0.04 * i.strike * math.exp(-0.04 * days / 365) / 365
            bid, ask = option_quote(
                val, {"min_half_spread_points": 0.05, "half_spread_fraction": 0.01}
            )
            out[i.symbol] = Quote(
                day, val, bid, ask, depth, spot, delta, 0, gamma, vega, theta
            )
        else:
            v, multiple = (
                {
                    "QQQ*": (spot, 1),
                    "VALUE*": (other, 1),
                    "3X*": (long_fund, 3),
                    "-3X*": (inverse, -3),
                }
            )[i.symbol]
            underlying = other if i == SECOND else spot
            out[i.symbol] = Quote(
                day,
                v,
                v * 0.9995,
                v * 1.0005,
                depth,
                underlying,
                multiple * v / underlying,
                locate,
            )
    return out


def panel(path):
    spots = np.full(len(CAL), 100.0)
    shocks = {"up20": 0.20, "down20": -0.20, "crash50": -0.50, "squeeze100": 1.0}
    if path in shocks:
        spots[2:] = 100 * (1 + shocks[path])
    if path == "whipsaw":
        spots[2:-1:2] = 110
    f = g = 100.0
    out = []
    for t, (d, s) in enumerate(zip(CAL, spots)):
        if t:
            move = s / spots[t - 1] - 1
            f *= max(0, 1 + 3 * move)
            g *= max(0, 1 - 3 * move)
        out.append(
            synth_quotes(
                d,
                s,
                100 * (1 + 0.35 * (s / 100 - 1)),
                f,
                g,
                0.65 if path == "iv_jump" and t >= 2 else 0.25,
                depth=1 if path == "thin_market" else 100000,
                locate=0 if path == "no_locate" else 100000,
            )
        )
    return out


def design(method):
    return {
        "ordinary_long": ({"QQQ*": 1}, BULL),
        "fund_3x": ({"3X*": 1}, BULL),
        "margin_long": ({"QQQ*": 1}, BULL),
        "ordinary_short": ({"QQQ*": -1}, BEAR),
        "inverse_3x": ({"-3X*": 1}, BEAR),
        "long_call": ({"C100": 1}, BULL),
        "long_put": ({"P100": 1}, BEAR),
        "call_vertical": ({"C100": 1, "C110": -1}, BULL),
        "put_vertical": ({"P100": 1, "P90": -1}, BEAR),
        "protective_put": ({"QQQ*": 100, "P90": 1}, BULL),
        "cash": ({}, 0),
        "margin_2x_stress": ({"QQQ*": 1}, 1.95),
        "two_asset_basket": ({"QQQ*": 1, "VALUE*": 1}, 0.80),
    }[method]


def size_legs(method, nav, quotes, basis):
    package, target = design(method)
    if not package:
        return [], 0.0
    instruments = {i.symbol: i for i in INSTR}
    delta = sum(
        n * instruments[s].multiplier * quotes[s].spot * quotes[s].delta
        for s, n in package.items()
    )
    if basis == "delta":
        size = abs(nav * target / delta)
    else:
        # At identical +/-20% adverse terminal spot; one overnight jump, then flat.
        shocked = panel("down20" if target > 0 else "up20")[-1]
        pnl = sum(
            n * instruments[s].multiplier * (shocked[s].mark - quotes[s].mark)
            for s, n in package.items()
        )
        if pnl >= 0:
            raise ValueError("loss benchmark requires economic downside")
        size = nav * 0.05 / -pnl
    if any(instruments[s].option for s in package):
        size = math.floor(size)
    else:
        size = math.floor(size * 1000) / 1000
    return [Leg(s, n * size) for s, n in package.items() if n * size], target


def simulate_case(capital, method, path, quotes, basis="delta"):
    margin = method in ("margin_long", "margin_2x_stress", "ordinary_short")
    b = MockBroker(INSTR, CAL, capital, margin=margin)
    b.advance(CAL[0], quotes[0])
    legs, target = size_legs(method, capital, quotes[0], basis)
    if legs:
        b.submit(Order("entry", CAL[0], tuple(legs)))
    for d, book in zip(CAL[1:], quotes[1:]):
        b.advance(d, book)
    first = b.daily[1]
    final = b.daily[-1]
    reject = "|".join(
        dict.fromkeys(e["reason"] for e in b.events if e["state"] == "rejected")
    )
    entry_status = (
        "filled"
        if any(e["state"] == "filled" for e in b.events)
        else (reject or ("cash control" if method == "cash" else "zero feasible lots"))
    )
    nav = np.array([d["nav"] for d in b.daily])
    row = dict(
        capital=capital,
        method=method,
        path=path,
        basis=basis,
        entry_status=entry_status,
        target_delta=target if basis == "delta" else np.nan,
        stressed_loss_target=0.05 if basis != "delta" else np.nan,
        entry_net_delta=first["net_delta"],
        entry_delta_error=first["net_delta"] - target if basis == "delta" else np.nan,
        entry_cash_committed=capital
        + first["cash_interest"]
        - first["financing"]
        - first["borrow"]
        - first["cash"],
        entry_initial_margin=first["initial_required"],
        entry_buying_power=first["buying_power_stock"],
        entry_option_contracts=sum(abs(x.qty) for x in legs if x.symbol[0] in "CP")
        if entry_status == "filled"
        else 0,
        terminal_return=nav[-1] / capital - 1,
        max_drawdown=max(1 - nav / np.maximum.accumulate(nav)),
        peak_margin_utilization=max(d["margin_utilization"] for d in b.daily),
        peak_underlying_concentration=max(
            d["largest_underlying_delta"] for d in b.daily
        ),
        called_sessions=sum(d["margin_call"] for d in b.daily),
        liquidated_legs=sum(e["state"] == "liquidated" for e in b.events),
        insolvent=final["insolvent"],
        **b.totals,
    )
    return row, b


def dump(df, path, index=False):
    path.parent.mkdir(exist_ok=True, parents=True)
    df.to_csv(
        path,
        index=index,
        float_format="%.12g",
        lineterminator="\n",
        compression={"method": "gzip", "mtime": 0} if path.suffix == ".gz" else None,
    )


def historical(out):
    parent = EXP / "phase_iii"
    rotation = pd.read_csv(parent / "rotation/results/accounts.csv")
    keep = [
        "base",
        "directional_qqq",
        "matched_weekly_direct",
        "matched_daily_reset_direct",
        "no_locates",
        "direct_adverse",
        "inverse_disabled",
    ]
    r = rotation.query('window==126 and period=="recent" and case in @keep').copy()
    r["implementation"] = r["case"]
    r["signal"] = "nasdaq_126"
    r["exposure_case"] = np.where(r.allocation < 1, "frozen sleeve", "full sleeve")
    stock = pd.read_csv(parent / "implementation/results/comparison.csv")
    stock["implementation"] = stock.strategy
    stock["signal"] = "stock_distribution_yield"
    stock["exposure_case"] = "see implementation"
    cols = [
        "signal",
        "implementation",
        "exposure_case",
        "start",
        "end",
        "total_return",
        "cagr",
        "max_drawdown",
        "volatility",
        "beta_spy",
        "execution_cost_usd",
        "financing_usd",
        "borrow_usd",
        "mean_lookthrough_gross",
        "margin_breach_days",
    ]
    dump(
        pd.concat([r[cols], stock[cols]], ignore_index=True),
        out / "observed_implementations.csv",
    )
    src = [
        parent / "rotation/results/accounts.csv",
        parent / "implementation/results/comparison.csv",
        EXP / "phase_ii/data/prices.csv.gz",
        EXP / "phase_ii/data/rates.csv.gz",
        parent / "forward/specification.json",
    ]
    m = {
        str(p.relative_to(EXP)): hashlib.sha256(p.read_bytes()).hexdigest() for p in src
    }
    (out / "historical_inputs.json").write_text(json.dumps(m, indent=2) + "\n")


def replay_observed(out):
    # A fresh causal share-quantity workflow against the genuine adjusted ETF marks.
    # Fractional normalized shares are used because vendor units may incorporate later splits.
    sys.path.insert(0, str(EXP / "phase_ii"))
    from core import Market
    from strategies import targets_for_period

    market = Market("2026-11-30")
    ix = market.index("2026-01-01", "2026-11-30")
    spec = market.specs["nasdaq_126"]
    targets = targets_for_period(market.signals["nasdaq_126"], spec, ix) * FROZEN
    prices = market.prices.loc[ix, spec["symbols"]]
    instruments = [
        Instrument(
            s, "NDX", kind="fund", initial=1, maintenance=0.75 if s != "QQQ" else 0.30
        )
        for s in prices
    ]
    output = []
    tickets = []
    detailed = []
    for initial in SPEC["sizes"]:
        b = MockBroker(instruments, [t.date() for t in ix], initial, fractional=True)
        for stamp, marks in prices.iterrows():
            day = stamp.date()
            q = {}
            for s, v in marks.items():
                multiple = {"QQQ": 1, "TQQQ": 3, "SQQQ": -3}[s]
                q[s] = Quote(
                    day,
                    v,
                    v * 0.9995,
                    v * 1.0005,
                    1e12,
                    marks.QQQ,
                    multiple * v / marks.QQQ,
                )
            b.rate = market.rates.at[stamp]
            state = b.advance(day, q)
            w = targets.loc[stamp]
            if w.notna().all() and stamp != ix[-1]:
                legs = tuple(
                    Leg(s, float(w[s] * state["nav"] / marks[s] - b.positions[s]))
                    for s in prices
                    if abs(w[s] * state["nav"] / marks[s] - b.positions[s]) * marks[s]
                    > 0.02
                )
                if legs:
                    b.submit(Order(str(day), day, legs))
        d = pd.DataFrame(b.daily)
        detailed.append(d.assign(capital=initial))
        tickets.extend(dict(**x, capital=initial) for x in b.events)
        equity = d.nav / initial
        output.append(
            dict(
                capital=initial,
                sessions=len(d) - 1,
                terminal_nav=d.nav.iloc[-1],
                return_net=equity.iloc[-1] - 1,
                max_drawdown=(1 - equity / equity.cummax()).max(),
                fills=sum(e["state"] == "filled" for e in b.events),
                rejected=sum(e["state"] == "rejected" for e in b.events),
                **b.totals,
            )
        )
    dump(pd.DataFrame(output), out / "observed_replay.csv")
    dump(pd.DataFrame(tickets), out / "observed_replay_orders.csv.gz")
    dump(pd.concat(detailed), out / "observed_replay_daily.csv.gz")


def run(out):
    out.mkdir(exist_ok=True, parents=True)
    summary = []
    daily = []
    events = []
    risk = []
    paths = {p: panel(p) for p in SPEC["scenarios"]}
    for size in SPEC["sizes"]:
        for method in SPEC["methods"]:
            for path, quotes in paths.items():
                row, b = simulate_case(size, method, path, quotes)
                summary.append(row)
                daily.extend(
                    dict(**x, capital=size, method=method, path=path) for x in b.daily
                )
                events.extend(
                    dict(**x, capital=size, method=method, path=path) for x in b.events
                )
            if method in ("cash", "margin_2x_stress", "two_asset_basket"):
                continue
            adverse = "down20" if design(method)[1] > 0 else "up20"
            for p in ("flat", adverse, "crash50", "squeeze100"):
                row, _ = simulate_case(
                    size, method, p, paths[p], basis="five_percent_stressed_loss"
                )
                risk.append(row)
    dump(pd.DataFrame(summary), out / "scenarios.csv")
    dump(pd.DataFrame(risk), out / "loss_matched.csv")
    dump(pd.DataFrame(daily), out / "daily.csv.gz")
    dump(pd.DataFrame(events), out / "orders.csv.gz")
    historical(out)
    replay_observed(out)
    print(
        f"{len(summary)} delta-scenario rows; {len(risk)} equal-stress-budget rows; four observed-market replays"
    )


if __name__ == "__main__":
    a = argparse.ArgumentParser(description=__doc__)
    a.add_argument("--out", type=Path, default=HERE / "results")
    run(a.parse_args().out)
