"""Cash-account position ledger using dated denominations and prior-close sizing."""

import numpy as np
import pandas as pd


def round_down(a, step):
    return np.floor(np.maximum(0, a) / step + 1e-9) * step


def affordable(buys, prices, fee, cash, step):
    """Pro-rata funded orders, distributing at most one residual unit per name."""
    unit_cost = prices * (1 + fee)
    bids = buys * unit_cost
    if bids.sum() <= cash + 1e-9:
        return buys.copy()
    ratio = np.clip(cash / max(bids.sum(), 1e-12), 0, 1)
    ideal = buys * ratio
    actual = round_down(ideal, step)
    spare = max(0.0, cash - actual @ unit_cost)
    # Stable order by largest remaining proportion of a unit, tie by symbol.
    for j in np.argsort(-(ideal - actual), kind="stable"):
        if actual[j] + step <= buys[j] + 1e-8 and step * unit_cost[j] <= spare + 1e-10:
            actual[j] += step
            spare -= step * unit_cost[j]
    return actual


def arrays(m):
    symbols = sorted(set(m.signals.symbol) | {"SH", "SPY"})
    unit = m.unit[symbols].to_numpy()
    return dict(
        names=symbols,
        p=np.nan_to_num(unit),
        div=m.div[symbols].fillna(0).to_numpy(),
        equiv=m.equivalent[symbols].fillna(0).to_numpy(),
        split=m.split[symbols].to_numpy(),
        settle=m.settle,
        release=m.release,
        rates=m.rate,
        dates=m.dates,
    )


def simulate(a, targets, capital, step, fee, detail=False):
    dates = a["dates"]
    names = a["names"]
    ix = {s: i for i, s in enumerate(names)}
    q = np.zeros(len(ix))
    order = None
    first = min(targets)
    settled = capital
    pending_total = 0.0
    releases = np.zeros(len(dates) + 65)
    daily = []
    fills = []
    old_nav = capital
    for i in range(first, len(dates)):
        turn = cost = 0.0
        unfilled = 0.0
        new_order = 0.0
        carry = settled * a["rates"][i] if i > first else 0.0
        settled += carry + releases[i]
        pending_total -= releases[i]
        p = a["p"][i]
        ratio = a["split"][i]
        if ((q > 1e-9) & (p <= 0)).any():
            raise ArithmeticError(f"missing held mark on {dates[i]}")
        if (ratio != 1).any():
            full = q * ratio
            q = round_down(full, step)
            cil = (full - q) @ p
            releases[a["settle"][i]] += cil
            pending_total += cil
            if order is not None:
                order = round_down(order * ratio, step)
        dist = q @ (a["div"][i] + a["equiv"][i])
        if dist:
            releases[a["release"][i]] += dist
            pending_total += dist
        if order is not None and i > formed:
            delta = order - q
            sells = np.where(
                (delta < -1e-8) & (((-delta) * p >= 10) | (order < 1e-9)), -delta, 0.0
            )
            buys = np.where((delta > 1e-8) & (delta * p >= 10), delta, 0.0)
            funded = affordable(buys, p, fee, settled, step)
            funded = np.where(funded * p >= 10 - 1e-9, funded, 0.0)
            moved = funded - sells
            sell_value = sells @ p
            buy_value = funded @ p
            turn = buy_value + sell_value
            cost = turn * fee
            settled -= buy_value * (1 + fee)
            proceeds = sell_value * (1 - fee)
            releases[a["settle"][i]] += proceeds
            pending_total += proceeds
            q += moved
            q[np.abs(q) < 1e-9] = 0
            if detail:
                for k in np.flatnonzero(abs(moved) > 1e-8):
                    fills.append(
                        (
                            dates[formed],
                            dates[i],
                            names[k],
                            moved[k],
                            p[k],
                            abs(moved[k]) * p[k] * fee,
                            dates[a["settle"][i]]
                            if a["settle"][i] < len(dates)
                            else pd.NaT,
                        )
                    )
            if i >= formed + 4 or i in targets or i == len(dates) - 1:
                unfilled = np.abs(order - q) @ p
                order = None
        exposure = q * p
        nav = exposure.sum() + settled + pending_total
        if settled < -0.00001 or (q < -0.00001).any() or nav <= 0:
            raise ArithmeticError((dates[i], settled, nav))
        rounded_loss = 0.0
        if i in targets:
            desired = np.zeros(len(ix))
            for symbol, weight in targets[i].items():
                if weight < -1e-9:
                    raise ValueError("negative cash account target")
                if weight > 1e-10:
                    k = ix[symbol]
                    if p[k] <= 0:
                        raise ValueError("missing sizing quote")
                    desired[k] = nav * weight / p[k]
            order = round_down(desired, step)
            formed = i
            new_order = np.abs(order - q) @ p
            rounded_loss = max(0.0, (desired - order) @ p)
        if i > first:
            invested = exposure.sum()
            daily.append(
                (
                    dates[i],
                    nav,
                    nav / old_nav - 1,
                    settled,
                    pending_total,
                    invested / nav,
                    np.sum((exposure / nav) ** 2),
                    exposure.max() / nav,
                    int(np.count_nonzero(q)),
                    turn,
                    cost,
                    carry,
                    dist,
                    unfilled,
                    new_order,
                    rounded_loss,
                    exposure[ix["SH"]] / nav,
                )
            )
        old_nav = nav
    frame = pd.DataFrame(
        daily,
        columns=[
            "date",
            "nav",
            "return",
            "settled_cash",
            "receivables",
            "invested",
            "hhi_nav",
            "largest_weight",
            "positions",
            "notional",
            "cost",
            "interest",
            "corporate_income",
            "expired_target_dollars",
            "requested_notional",
            "rounded_target_dollars",
            "hedge_weight",
        ],
    )
    trades = pd.DataFrame(
        fills,
        columns=[
            "decision",
            "date",
            "symbol",
            "quantity",
            "as_traded_close",
            "cost",
            "modeled_settlement",
        ],
    )
    return frame, trades
