"""Cash accounting and prospective measurements for the registered paper accounts."""

from datetime import timedelta
import math
import statistics
from .classifier import moment
from .instruments import charges
from experiments.phase_vi.execution.calendar_clock import (
    session,
    settlement_date,
    EARLY,
)


def regular(at):
    from experiments.phase_vi.execution.calendar_clock import NY

    d = at.astimezone(NY)
    m = 60 * d.hour + d.minute
    return session(d.date()) and 570 <= m < (780 if str(d.date()) in EARLY else 960)


def fresh(q, at, limit=120):
    if not q or not regular(at):
        return False
    try:
        t = moment(q["asof"])
        recv = moment(q["received_at"])
        return (
            regular(t)
            and 0 < q["bid"] <= q["ask"]
            and min(q["bid_size"], q["ask_size"]) > 0
            and 0 <= (at - t).total_seconds() <= limit
            and t <= recv <= at
            and q.get("tradable", True)
        )
    except (ValueError, KeyError, TypeError):
        return False


def elapsed(day, first):
    return sum(session(day - timedelta(days=n)) for n in range((day - first).days + 1))


def at_exit(day, opened, hold, at):
    from experiments.phase_vi.execution.calendar_clock import NY

    local = at.astimezone(NY)
    end = 780 if str(day) in EARLY else 960
    age = elapsed(day, opened)
    return age > hold or (age == hold and local.hour * 60 + local.minute >= end - 10)


def initial():
    return dict(
        cash=290.0,
        peak=290.0,
        drawdown=0.0,
        position=None,
        pending=None,
        costs=0.0,
        exits=[],
        retired=False,
        sessions=[],
        settles="",
        exposure_sum=0.0,
        observations=0,
        missed_gains=0,
        avoided_losses=0,
        missed_dollars=0.0,
        avoided_dollars=0.0,
    )


def mark(p, value):
    nav = p["cash"] + value
    p["peak"] = max(p["peak"], nav)
    p["drawdown"] = max(p["drawdown"], 1 - nav / p["peak"])
    return nav


def stats(p):
    pos = p["position"]
    exposure = pos["qty"] * pos["mark"] * pos["multiplier"] if pos else 0.0
    nav = p["cash"] + exposure
    xs = p["exits"]
    profit = sum(x for x in xs if x > 0)
    loss = -sum(x for x in xs if x < 0)
    return dict(
        nav=nav,
        pnl=nav - 290,
        compounded=nav / 290 - 1,
        exits=len(xs),
        win_rate=sum(x > 0 for x in xs) / len(xs) if xs else None,
        expectancy=statistics.mean(xs) if xs else None,
        profit_factor=profit / loss if loss else None,
        drawdown=p["drawdown"],
        costs=p["costs"],
        capital_utilization=p["exposure_sum"] / p["observations"]
        if p["observations"]
        else None,
        regular_sessions=len(p["sessions"]),
        pending=p["pending"],
        position=pos,
        retired=p["retired"],
        missed_gains=p["missed_gains"],
        avoided_losses=p["avoided_losses"],
        missed_dollars=p["missed_dollars"],
        avoided_dollars=p["avoided_dollars"],
    )


def fee(value, qty, sell, mult):
    if mult == 100:
        return 0.0375 * qty + (max(0.01, 0.0000206 * value) if sell else 0.0)
    return charges(value, qty, sell)


def fill_cost(q, qty, mult, sell):
    px = q["bid"] if sell else q["ask"]
    value = px * qty * mult
    # The spread is already paid. Budget 10 bp additional implementation shortfall.
    return value * 0.001 + fee(value, qty, sell, mult)


def advance(p, day, at, quotes, events, emit):
    from datetime import date

    live = regular(at)
    if not live:
        return
    if any(fresh(q, at) for q in quotes.values()) and str(day) not in p["sessions"]:
        p["sessions"].append(str(day))
    pos = p["position"]
    if pos:
        q = quotes.get(pos["ticker"])
        if (
            fresh(q, at)
            and q.get("venue")
            and moment(q["asof"]) >= moment(pos["entry_asof"])
        ):
            pos["mark"] = q["bid"]
            v = q["bid"] * pos["qty"] * pos["multiplier"]
            mark(p, v)
            due = at_exit(
                day, date.fromisoformat(pos["opened"]), pos["decision"]["hold"], at
            )
            if (
                (due or p["drawdown"] >= 0.25)
                and q["bid_size"] >= pos["qty"]
                and moment(q["asof"]) > moment(pos["entry_asof"])
            ):
                cost = fill_cost(q, pos["qty"], pos["multiplier"], True)
                pnl = v - pos["stake"] - pos["cost"] - cost
                p["cash"] += v - cost
                p["costs"] += cost
                p["exits"].append(pnl)
                p["settles"] = settlement_date(day)
                emit(
                    "exit",
                    dict(
                        position=pos,
                        quote=q,
                        net_pnl=pnl,
                        cost=cost,
                        actual_hold=elapsed(day, date.fromisoformat(pos["opened"])),
                    ),
                )
                p["position"] = None
                mark(p, 0.0)
    d = p["pending"]
    if d:
        expired = str(day) > d["valid_day"]
        changed = events.get(d["symbol"], {}).get("category") in {
            "acquisition",
            "deal_status_changed",
        } and d["category"] not in {"acquisition", "deal_status_changed"}
        if expired or changed or p["drawdown"] >= 0.25:
            emit(
                "cancel",
                dict(
                    decision=d,
                    reason="expired" if expired else "event changed or risk suspension",
                ),
            )
            p["pending"] = None
        elif (
            d["valid_day"] == str(day)
            and p["settles"] <= str(day)
            and not p["position"]
        ):
            q = quotes.get(d["ticker"])
            if (
                fresh(q, at)
                and q.get("venue")
                and "capacity" in q
                and moment(q["asof"]) > moment(d["sealed"])
            ):
                reason = None
                spread = (q["ask"] - q["bid"]) / q["ask"]
                mult = d["multiplier"]
                unit = q["ask"] * mult
                qty = min(math.floor(p["cash"] / unit), int(q["ask_size"]))
                qty = min(qty, int(q.get("capacity", 0)))
                if mult == 100 and not (
                    q.get("option")
                    and q.get("contract_size") == q.get("multiplier") == 100
                ):
                    qty = 0
                while (
                    qty > 0 and qty * unit + fill_cost(q, qty, mult, False) > p["cash"]
                ):
                    qty -= 1
                if spread > 0.01:
                    reason = "spread above 1%"
                elif not qty:
                    reason = "insufficient cash, capacity or displayed size"
                if reason:
                    emit("reject_entry", dict(decision=d, reason=reason, quote=q))
                else:
                    cost = fill_cost(q, qty, mult, False)
                    stake = qty * unit
                    p["cash"] -= stake + cost
                    p["costs"] += cost
                    p["position"] = dict(
                        ticker=d["ticker"],
                        instrument=d["instrument"],
                        qty=qty,
                        multiplier=mult,
                        entry_asof=q["asof"],
                        entry=q["ask"],
                        mark=q["bid"],
                        stake=stake,
                        cost=cost,
                        opened=str(day),
                        decision=d,
                    )
                    emit("entry", dict(position=p["position"], quote=q))
                    mark(p, qty * mult * q["bid"])
                p["pending"] = None
    pos = p["position"]
    q = quotes.get(pos["ticker"]) if pos else None
    if (not pos and any(fresh(v, at) for v in quotes.values())) or fresh(q, at):
        exp = pos["qty"] * pos["multiplier"] * pos["mark"] if pos else 0.0
        p["observations"] += 1
        p["exposure_sum"] += exp / max(0.01, p["cash"] + exp)
    if (
        len(p["sessions"]) >= 126
        and len(p["exits"]) >= 30
        and statistics.mean(p["exits"])
        + 1.96 * statistics.stdev(p["exits"]) / math.sqrt(len(p["exits"]))
        < 0
    ):
        p["retired"] = True
