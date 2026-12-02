"""An eight-way funded engineering comparison on the last five intervals of the frozen tape."""

import csv
import gzip
import hashlib
import itertools
import math
from datetime import date
from pathlib import Path

from experiments.phase_vi.execution import simulator as sim
from experiments.phase_vi.execution.comparison import euro
from experiments.phase_vi.risk.analytics import market_risk, portfolio_risk
from experiments.phase_vi.shadow.common import close

from .preflight import ROUTES

EXP = Path(__file__).resolve().parents[2]
PRICES = EXP / "phase_ii/data/prices.csv.gz"
RECEIPT = "ae75847252f21a8c12213c76acdd6dc4db6020704184625b3aed9f629e79b9de"
CAPITAL = 100_000
RATES = {"cash_rate": 0.03, "debit_spread": 0.035}
FUNDS = ("SPY", "QQQ", "SH", "TQQQ", "SQQQ")
OPTIONS = ("MODEL_QQQ_CALL_LO", "MODEL_QQQ_CALL_HI")
CONTROL_HORIZON = 5


def archive():
    if hashlib.sha256(PRICES.read_bytes()).hexdigest() != RECEIPT:
        raise ValueError("frozen price panel mismatch")
    with gzip.open(PRICES, "rt") as f:
        rows = [
            {**{s: float(r[s]) for s in FUNDS}, "date": r["date"]}
            for r in csv.DictReader(f)
            if "2025-01-01" <= r["date"] <= "2026-11-30"
        ]
    history = {
        b["date"]: {s: b[s] / a[s] - 1 for s in FUNDS}
        for a, b in itertools.pairwise(rows)
    }
    # Initial mark, seed fill / signal, overlay fill, then five subsequent closes.
    return rows[-(CONTROL_HORIZON + 3) :], history


def specifications(signal, expiry):
    lower = math.floor(signal["QQQ"] / 5) * 5
    return {
        s: {
            "kind": "call",
            "underlying": "QQQ",
            "strike": k,
            "multiplier": 100,
            "expiry": expiry,
            "settlement": "physical",
            "exercise_style": "american",
        }
        for s, k in zip(OPTIONS, (lower, lower + 10))
    }


def tape(row, contracts):
    day = date.fromisoformat(row["date"])
    at = close(day).isoformat()
    out = {}
    for symbol in FUNDS:
        price = row[symbol]
        i = sim.instrument(symbol)
        spot = row[i["underlying"]]
        q = {
            "asof": at,
            "mark": price,
            "bid": price * 0.9995,
            "ask": price * 1.0005,
            "spot": spot,
            "delta": i["leverage_multiple"] * price / spot,
            "depth": 100_000,
            "source": RECEIPT,
            "price_evidence": "observed adjusted close; synthetic spread, depth and clock",
        }
        if symbol == "QQQ":
            q.update(borrow_available=10_000, borrow_rate=0.02)
        out[symbol] = q
    spot = row["QQQ"]
    for name, i in contracts.items():
        days = (date.fromisoformat(i["expiry"]) - day).days
        if days < 0:
            continue
        if days == 0:
            value = max(0, spot - i["strike"])
            delta, gamma, vega, theta = float(spot > i["strike"]), 0, 0, 0
        else:
            value, delta, gamma, vega, theta = euro(
                "call", spot, i["strike"], days, 0.25, 0.03
            )
        gap = max(0.05, value * 0.01)
        out[name] = {
            "asof": at,
            "mark": value,
            "bid": max(0, value - gap),
            "ask": value + gap,
            "spot": spot,
            "delta": delta,
            "gamma": gamma,
            "vega": vega,
            "theta": theta,
            "depth": 100,
            "source": sim.fingerprint(
                ["theoretical", RECEIPT, i, at, spot, 0.25, 0.03]
            ),
        }
    return at, out


def instruction(route, role, created, eligible, legs):
    return {
        "id": route + "/" + role,
        "decision_id": "matched/" + role,
        "opportunity_id": "diagnostic/QQQ/2026-11-19",
        "information_cutoff": created,
        "created_at": created,
        "eligible_at": eligible,
        "expires_at": eligible,
        "type": "market",
        "tif": "DAY",
        "partial": False,
        "legs": [{"symbol": s, "quantity": q} for s, q in legs],
    }


def target_legs(route, quotes, beta, holdings, share_step=1):
    target = 30 * quotes["QQQ"]["mark"]
    venues = {
        "ordinary": ("QQQ", 1),
        "margin": ("QQQ", 1),
        "short": ("QQQ", -1),
        "leveraged_etf": ("TQQQ", 1),
        "inverse_etf": ("SQQQ", 1),
        "hedge": ("SH", 1),
    }
    if route == "no_trade":
        return [], 0.0
    if route == "defined_risk_option":
        unit = (
            100
            * (quotes[OPTIONS[0]]["delta"] - quotes[OPTIONS[1]]["delta"])
            * quotes["QQQ"]["mark"]
        )
        quantity = math.floor(target / unit)
        return [
            (OPTIONS[0], quantity),
            (OPTIONS[1], -quantity),
        ] if quantity else [], quantity * unit
    symbol, side = venues[route]
    q = quotes[symbol]
    dollar_delta = q["delta"] * q["spot"]
    if route == "hedge":
        # SH hedges SPY inventory; translate SPY dollars into QQQ beta dollars.
        if not sim.finite(beta) or beta <= 0:
            return [], 0.0
        dollar_delta *= beta
        target = min(target, holdings * quotes["SPY"]["mark"] * beta)
    quantity = (
        side * math.floor(target / abs(dollar_delta) / share_step + 1e-9) * share_step
    )
    return [(symbol, quantity)] if quantity else [], quantity * dollar_delta


def row_state(state, history, day):
    account = state["metrics"]
    r = portfolio_risk(state, history=history, cutoff=day)
    measured_beta = market_risk(
        r["economic_exposure_by_underlying"], history, benchmark="QQQ", cutoff=day
    )["beta"]
    if measured_beta is None:
        raise ValueError("insufficient synchronous benchmark evidence")
    return dict(
        date=day,
        positions={s: n for s, n in sorted(state["positions"].items()) if n},
        **{
            k: account[k]
            for k in (
                "nav",
                "spendable",
                "net_delta",
                "gross_leg_delta",
                "effective_leverage",
                "cash",
                "margin_utilization",
                "maintenance_required",
                "unrealized_pnl",
                "fees",
                "financing",
                "borrow",
                "cash_interest",
                "spread_cost",
                "slippage",
                "margin_call",
                "insolvent",
            )
        },
        funded_hhi=r["funded_hhi"],
        beta_to_spy=r["market_risk"]["beta"],
        linear_var95=r["market_risk"]["var"],
        linear_es95=r["market_risk"]["cvar"],
        economic_exposure=r["economic_exposure_by_underlying"],
        qqq_beta_dollars=measured_beta * account["nav"],
    )


def route_path(route, dates, history, *, holdings):
    signal = dates[1]
    ix = {
        i: close(date.fromisoformat(row["date"])).isoformat()
        for i, row in enumerate(dates)
    }
    # The seed order precedes the option selection. Strikes enter the model only at the signal close.
    specs = specifications(signal, dates[-2]["date"])
    margin = route in ("margin", "short")
    state = sim.initial_state(
        CAPITAL, margin=margin, fractional=False, max_leverage=3.0
    )
    at, quotes = tape(dates[0], {})
    state = sim.advance(
        state,
        at=at,
        quotes=quotes,
        rates=RATES,
        instruments={symbol: {"price_basis": "total_return"} for symbol in FUNDS},
    )
    state = sim.submit(
        state, instruction(route, "common_inventory", at, ix[1], [("SPY", holdings)])
    )
    at, quotes = tape(signal, specs)
    state = sim.advance(state, at=at, quotes=quotes, instruments=specs)
    if state["positions"].get("SPY") != holdings:
        raise ArithmeticError("common starting inventory not funded")
    start_nav = state["metrics"]["nav"]
    start_cash = state["metrics"]["cash"]
    beta = market_risk({"SPY": 1}, history, benchmark="QQQ", cutoff=at)["beta"]
    legs, signed_delta = target_legs(route, quotes, beta, holdings)
    fine_legs, fine_delta = target_legs(route, quotes, beta, holdings, share_step=0.001)
    if legs:
        state = sim.submit(state, instruction(route, "entry", at, ix[2], legs))
    rows = [row_state(state, history, signal["date"])]
    for i, row in enumerate(dates[2:], 2):
        if i == len(dates) - 1:
            # The previous close has already processed contract exercise/assignment.
            closes = [
                (s, -n) for s, n in state["positions"].items() if n and s != "SPY"
            ]
            if closes and not state["force_symbols"]:
                state = sim.submit(
                    state, instruction(route, "horizon_exit", ix[i - 1], ix[i], closes)
                )
        at, quotes = tape(row, specs)
        state = sim.advance(state, at=at, quotes=quotes)
        rows.append(row_state(state, history, row["date"]))
    outcome = state["orders"].get(route + "/entry", {})
    state_events = [
        e
        for e in state["events"]
        if e["kind"] in ("contract_expiry", "contract_assignment", "reduction_due")
    ]
    return {
        "route": route,
        "inventory": holdings,
        "source_cutoff": ix[1],
        "eligible": ix[2],
        "target_qqq_beta_dollars": 30 * signal["QQQ"],
        "requested_signed_qqq_beta_dollars": signed_delta,
        "realized_signal_hedge_beta_spy_to_qqq": beta,
        "requested_legs": legs,
        "start_nav": start_nav,
        "sizing_only_thousandth_share_control": {
            "units": fine_legs,
            "signed_qqq_beta_dollars": fine_delta,
            "modeled_unit_precision": "whole contracts"
            if route == "defined_risk_option"
            else "0.001 shares",
        },
        "start_cash": start_cash,
        "model": "funded simulated overlay on observed adjusted closes",
        "entry_status": outcome.get(
            "status", "no_trade" if route == "no_trade" else "unavailable"
        ),
        "entry_reason": outcome.get("reason", ""),
        "orders": [
            {"id": k, "status": v["status"], "reason": v["reason"]}
            for k, v in state["orders"].items()
        ],
        "horizon_nav": rows[-1]["nav"],
        "total_return_from_signal": rows[-1]["nav"] / start_nav - 1,
        "monitored": rows,
        "settlement_or_forced_events": state_events,
        "fills": [
            {
                k: f[k]
                for k in (
                    "order_id",
                    "at",
                    "symbol",
                    "quantity",
                    "price",
                    "fee",
                    "settlement_date",
                )
            }
            for f in state["fills"]
        ],
    }


def compare():
    dates, history = archive()
    output = []
    for inventory in (80, 126):
        rows = [route_path(k, dates, history, holdings=inventory) for k in ROUTES]
        base = next(r for r in rows if r["route"] == "no_trade")
        for row in rows:
            row["nav_difference_vs_no_trade"] = row["horizon_nav"] - base["horizon_nav"]
            row["return_difference_vs_no_trade"] = (
                row["nav_difference_vs_no_trade"] / row["start_nav"]
            )
            row["entry_incremental_qqq_beta_dollars"] = (
                row["monitored"][1]["qqq_beta_dollars"]
                - base["monitored"][1]["qqq_beta_dollars"]
            )
            row["entry_incremental_net_delta_dollars"] = (
                row["monitored"][1]["net_delta"] * row["monitored"][1]["nav"]
                - base["monitored"][1]["net_delta"] * base["monitored"][1]["nav"]
            )
        output.extend(rows)
    return output
