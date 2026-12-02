"""Additive prior-holdings attribution and preregistered paired return evaluation."""

import math
import random
from statistics import mean
from .common import POLICY


def components(before, after, market, sectors):
    nav = before["metrics"]["nav"]
    spy = market["SPY"]["daily_return"]
    parts = dict(
        market=nav * spy,
        sector=0.0,
        stock_selection=0.0,
        index_mix=0.0,
        timing=0.0,
        instrument=0.0,
        leverage=0.0,
        sizing=0.0,
        hedging=0.0,
        cash_interest=0.0,
        financing=0.0,
        borrow=0.0,
        execution=0.0,
        residual=0.0,
    )
    longs = []
    unknown = []
    for sym, n in before["positions"].items():
        if not n:
            continue
        i = before["instruments"][sym]
        value = n * i["multiplier"] * before["quotes"][sym]["mark"]
        r = market[sym]["daily_return"]
        if sym in {"SH", "SQQQ"}:
            parts["hedging"] += value * r
            continue
        longs.append((sym, value, r, i))
    total = sum(x[1] for x in longs)
    parts["timing"] = (total - nav) * spy
    for sym, value, r, i in longs:
        equal = total / len(longs)
        base = i["underlying"]
        if base not in market:
            unknown.append(sym)
            continue
        u = market[base]["daily_return"]
        sector = sectors.get(base)
        if sector in market:
            rs = market[sector]["daily_return"]
            parts["sector"] += equal * (rs - spy)
            parts["stock_selection"] += equal * (u - rs)
        elif base in POLICY["universe"]:
            parts["index_mix"] += equal * (u - spy)
        else:
            unknown.append(sym)
        parts["sizing"] += (value - equal) * (u - spy)
        k = i["leverage_multiple"]
        parts["leverage"] += value * (k - 1) * u
        parts["instrument"] += value * (r - k * u)
    diff = {k: v - before["totals"][k] for k, v in after["totals"].items()}
    for name in ("cash_interest", "financing", "borrow"):
        parts[name] = diff[name] * (1 if name == "cash_interest" else -1)
    parts["execution"] = -sum(diff[k] for k in ("fees", "spread_cost", "slippage"))
    change = after["metrics"]["nav"] - nav
    parts["residual"] = change - sum(parts.values())
    return dict(
        dollars=parts,
        net_change=change,
        unclassified=unknown,
        identity_error=change - sum(parts.values()),
        method="lagged holdings, equal-dollar active reference, SPY; residual includes corporate-action basis and unavailable decompositions",
    )


def sleeve_contributions(before, after, prior_inventory, market):
    """Lagged, separately owned units and their execution costs; cash belongs to the whole book."""
    gains = {k: 0.0 for k in ("A", "B", "C", "D")}
    for engine, lots in prior_inventory.items():
        for symbol, units in lots.items():
            if units:
                value = (
                    units
                    * before["instruments"][symbol]["multiplier"]
                    * before["quotes"][symbol]["mark"]
                )
                gains[engine] += value * market[symbol]["daily_return"]
    for fill in after["fills"][len(before["fills"]) :]:
        owner = (
            after["orders"].get(fill["order_id"], {}).get("request", {}).get("engine")
        )
        if owner in gains:
            gains[owner] -= sum(fill[k] for k in ("fee", "slippage", "spread_cost"))
    gains["cash_and_funding"] = sum(
        (after["totals"][k] - before["totals"][k]) * sign
        for k, sign in (("cash_interest", 1), ("borrow", -1), ("financing", -1))
    )
    delta = after["metrics"]["nav"] - before["metrics"]["nav"]
    gains["residual"] = delta - sum(gains.values())
    return gains


def benchmarks(prev, market, days, beta):
    rate = POLICY["cash_rate_annual"] * days / 365
    result = {s: market[s]["daily_return"] for s in ("SPY", "QQQ", "TQQQ")}
    result.update(
        cash=rate,
        equal_SPY_IEF_GLD=mean(
            market[s]["daily_return"] for s in ("SPY", "IEF", "GLD")
        ),
    )
    for b, k in beta.items():
        ceiling = {"A": 1, "B": 1, "C": 1, "D": 1.5, "E": 1.25}[b]
        w = min(ceiling, max(-ceiling, k)) if k is not None else None
        carry = (
            rate
            if w is None or w <= 1
            else POLICY["financing_rate_annual"] * days / 365
        )
        result["matched_" + b] = (
            w * result["SPY"] + (1 - w) * carry if w is not None else None
        )
    return {
        s: dict(
            daily=r,
            nav=(
                prev.get(s, {}).get("nav", POLICY["capital"]) * (1 + r)
                if r is not None and prev.get(s, {}).get("nav", 1) is not None
                else None
            ),
        )
        for s, r in result.items()
    }


def checkpoint(rows):
    n = len(rows)
    out = {
        "sessions": n,
        "late_sessions": sum(not r["timely"] for r in rows),
        "comparisons": [],
    }
    for name, x, y in [
        ("B vs A", "B", "A"),
        ("C vs A", "C", "A"),
        ("D vs C", "D", "C"),
        ("E vs QQQ", "E", "QQQ"),
    ]:
        pairs = [
            (
                r["performance"][x]["daily"],
                r["performance"][y]["daily"]
                if y in r["performance"]
                else r["benchmarks"][y]["daily"],
            )
            for r in rows
        ]
        valid = all(
            a is not None and b is not None and min(a, b) > -1 for a, b in pairs
        )
        d = [math.log1p(a) - math.log1p(b) for a, b in pairs] if valid else []
        row = dict(
            comparison=name,
            mean_daily_log_difference=mean(d) if d else None,
            holm_p=None,
            p=None,
            interval=None,
            status="descriptive" if n < 756 else "incomplete_or_late",
        )
        if n == 756 and d and not out["late_sessions"]:
            # Circular blocks, paired process, centered null, two-sided family.
            obs = mean(d)
            rng = random.Random(62026)
            ds = d + d
            prefix = [0.0]
            for v in ds:
                prefix.append(prefix[-1] + v)
            draws = []
            for _ in range(4999):
                total = 0.0
                for i in range(0, n, 20):
                    j = rng.randrange(n)
                    k = min(20, n - i)
                    total += prefix[j + k] - prefix[j]
                draws.append(total / n)
            ordered = sorted(draws)
            row.update(
                p=(1 + sum(abs(v - obs) >= abs(obs) for v in draws)) / (len(draws) + 1),
                interval=[ordered[124], ordered[-125]],
                status="primary_exploratory_family",
            )
        out["comparisons"].append(row)
    if all(r["p"] is not None for r in out["comparisons"]):
        adjusted = 0.0
        for j, r in enumerate(sorted(out["comparisons"], key=lambda r: r["p"])):
            adjusted = max(adjusted, min(1.0, (4 - j) * r["p"]))
            r["holm_p"] = adjusted
    return out
