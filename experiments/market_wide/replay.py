"""Cash, conditional credit, shadow-sleeve and calibration replay for dated signals."""

import json
from collections import defaultdict
from dataclasses import dataclass
import numpy as np
import pandas as pd
from common import HERE, OUT, write_json
from signals_wide import HOLDS, INTRA, SHORT, frame, dump
from engine import cost, quantity, settlement_index, settlement
from study import inference
from prices import bars

CAPITAL = (290, 1000, 5000, 25000)
START = "2024-01-01"
END = "2026-11-30"


@dataclass
class Leg:
    s: str
    side: int
    raw: float
    marks: tuple
    units: tuple


@dataclass
class Event:
    i: int
    end: int
    rule: str
    s: str
    peer: str
    sector: str
    vol: float
    liquidity: float
    rank: int
    legs: list
    reason: str
    intraday: bool


class Tape:
    def __init__(self):
        self.actions = json.loads((HERE / "corporate_actions.json").read_text())
        self.spy = frame("SPY")
        self.days = self.spy.index
        self.cols = ["open", "close", "raw_open", "unit", "raw_close", "dollar_vol"]
        self.arr = {}

    def data(self, s):
        if s not in self.arr:
            f = bars(s)
            self.arr[s] = (
                None if f.empty else f.reindex(self.days)[self.cols].to_numpy()
            )
        return self.arr[s]

    def event(self, row):
        rule = row.rule
        i = self.days.get_loc(row.day) + 1
        if i >= len(self.days):
            return
        intr = rule in INTRA
        legs = [(row.symbol, -1 if row.second == "short" else 1)]
        if row.second and row.second != "short":
            legs.append((row.second, -1))
        if not row.bar_match:
            return
        records = []
        for s, side in legs:
            if s in self.actions and self.days[i] >= pd.Timestamp(self.actions[s][0]):
                return
            m = self.data(s)
            if m is None:
                return
            raw = row.entry if intr else m[i, 2]
            basis = raw if intr else m[i, 0]
            if not (
                np.isfinite(raw + basis) and raw > 0 and basis > 0 and m[i - 1, 5] > 0
            ):
                return
            records.append((s, side, raw, basis, m, [], []))
        due = i + HOLDS[rule] - 1
        stop = False
        reason = "right censored" if due >= len(self.days) else "time exit"
        due = min(due, len(self.days) - 1)
        for j in range(i, due + 1):
            shock = False
            missing = False
            redeemed = False
            for s, side, raw, basis, m, marks, units in records:
                value = (
                    (float(row.exit) if row.exit != "" else np.nan)
                    if intr
                    else m[j, 0 if stop else 1]
                )
                ratio = value / basis
                unit = m[i, 3] / m[j, 3] if m[j, 3] > 0 else 1.0
                if s in self.actions and self.days[j] >= pd.Timestamp(
                    self.actions[s][0]
                ):
                    ratio = self.actions[s][1] / raw
                    redeemed = True
                elif not np.isfinite(ratio) or ratio <= 0:
                    # Conservative terminal sensitivity for an unpriceable held leg.
                    ratio = (
                        0.0 if side > 0 else max(2.0, 2 * (marks[-1] if marks else 1.0))
                    )
                    missing = True
                marks.append(ratio)
                units.append(unit)
                shock |= side * (ratio - 1) <= -0.08
            if missing:
                reason = "missing held mark stress"
                break
            if redeemed:
                reason = "verified cash corporate action"
                break
            if stop:
                reason = "next open stop"
                break
            stop = shock
        legs = [
            Leg(s, side, raw, tuple(marks), tuple(units))
            for s, side, raw, basis, m, marks, units in records
        ]
        return Event(
            i,
            j,
            rule,
            row.symbol,
            row.second,
            row.sector,
            row.vol,
            row.liquidity,
            row.rank,
            legs,
            reason,
            intr,
        )


def reference(tape, e, j):
    spy = tape.spy
    if e.intraday:
        # Intraday control is attached to the exact bar in the input loader.
        return getattr(e, "benchmark", 0.0)
    k = j - e.i
    mark = (
        spy.open.iat[j]
        if j == e.end and e.reason == "next open stop"
        else spy.close.iat[j]
    )
    prior = spy.close.iat[j - 1] if k else spy.open.iat[j]
    return mark / prior - 1


def simulate(
    tape,
    events,
    cap,
    start,
    end,
    *,
    low=False,
    frac=False,
    lev=1.0,
    adverse=False,
    short=False,
    collect=False,
    maxslots=1,
):
    a = tape.days.searchsorted(start)
    b = tape.days.searchsorted(end, side="right")
    pending = defaultdict(float)
    positions = []
    cash = float(cap)
    prev = cash
    pnls = []
    ret = []
    matches = []
    equity = []
    exposure = []
    fees = 0.0
    ledger = []
    denied = defaultdict(int)
    liqs = 0
    slip = 0.003 if adverse else 0.001
    for j in range(a, b):
        pending.pop(j, None)
        gross = 0
        matched = 0
        for e in events.get(j, ()):
            if len(positions) >= maxslots or prev <= 0:
                break
            if any(p[0].s == e.s for p in positions):
                continue
            if any(l.side < 0 for l in e.legs) and not short:
                denied["short permissions"] = denied.get("short permissions", 0) + 1
                continue
            budget = (
                max(0, min(prev / maxslots, cash - sum(pending.values())))
                * lev
                / len(e.legs)
            )
            qty = [
                quantity(budget, l.raw, frac, low, slip, sell=l.side < 0)
                for l in e.legs
            ]
            if not all(qty) or any(
                q * l.raw > tape.data(l.s)[j - 1, 5] * 0.001
                for q, l in zip(qty, e.legs)
            ):
                denied["capital or size"] += 1
                continue
            stake = np.array([q * l.raw for l, q in zip(e.legs, qty)])
            entryfees = sum(
                cost(v, q, l.side < 0, low, slip) for l, q, v in zip(e.legs, qty, stake)
            )
            # Reserve collateral for short and synthetic leverage. Model equity separately from gross notional.
            margin = sum(stake) / lev
            cash -= margin + entryfees
            fees += entryfees
            positions.append((e, qty, stake, margin, entryfees, 0.0))
        nav = cash
        remain = []
        for e, qty, stake, margin, openingfees, carry in positions:
            k = j - e.i
            elapsed = (tape.days[j] - tape.days[j - 1]).days if k else 0
            incr = (
                (
                    max(0, sum(stake) - margin) * 0.08
                    + sum(v for l, v in zip(e.legs, stake) if l.side < 0) * 0.10
                )
                * elapsed
                / 365
            )
            carry += incr
            fees += incr
            marks = [l.marks[k] for l in e.legs]
            gross += sum(
                v * (l.marks[k - 1] if k else 1) for l, v in zip(e.legs, stake)
            )
            matched += reference(tape, e, j) * sum(
                l.side * v * (l.marks[k - 1] if k else 1) for l, v in zip(e.legs, stake)
            )
            pricepnl = sum(
                l.side * v * (mark - 1) for l, v, mark in zip(e.legs, stake, marks)
            )
            value = margin + pricepnl - carry
            maintenance = (
                lev > 1 or any(l.side < 0 for l in e.legs)
            ) and value < 0.30 * sum(v * m for v, m in zip(stake, marks))
            if j == e.end or j == b - 1 or maintenance:
                closingfees = sum(
                    cost(v * m, q * u.units[k], u.side > 0, low, slip)
                    for v, m, q, u in zip(stake, marks, qty, e.legs)
                )
                if maintenance:
                    liqs += 1
                cash += value - closingfees
                nav += value - closingfees
                fees += closingfees
                pnl = pricepnl - openingfees - closingfees - carry
                pnls.append(pnl)
                if lev == 1 and not any(l.side < 0 for l in e.legs):
                    pending[
                        settlement_index(tape.days, j, settlement(tape.days[j]))
                    ] += max(0, value - closingfees)
                if collect:
                    for l, q, v, m in zip(e.legs, qty, stake, marks):
                        cf = cost(v, q, l.side < 0, low, slip) + cost(
                            v * m, q * l.units[k], l.side > 0, low, slip
                        )
                        ledger.append(
                            dict(
                                signal=tape.days[e.i - 1],
                                entry=tape.days[e.i],
                                exit=tape.days[j],
                                rule=e.rule,
                                symbol=l.s,
                                sector=e.sector if l.s == e.s else "paired leg",
                                side=l.side,
                                raw_entry=l.raw,
                                quantity=q,
                                notional=v,
                                pnl=l.side * v * (m - 1) - cf - carry * v / sum(stake),
                                fees=cf,
                                hold=j - e.i + 1,
                                reason="maintenance liquidation"
                                if maintenance
                                else ("sample end" if j < e.end else e.reason),
                            )
                        )
            else:
                nav += value
                remain.append((e, qty, stake, margin, openingfees, carry))
        positions = remain
        equity.append(nav)
        ret.append(nav / prev - 1 if prev > 0 else 0)
        matches.append(matched / prev if prev > 0 else 0)
        exposure.append(gross / prev if prev > 0 else 0)
        prev = nav
    eq = np.r_[cap, equity]
    wins = sum(x for x in pnls if x > 0)
    loss = -sum(x for x in pnls if x < 0)
    stats = dict(
        pnl=prev - cap,
        ending=prev,
        drawdown=-min(eq / np.maximum.accumulate(eq) - 1),
        trades=len(pnls),
        cost=fees,
        win_rate=sum(x > 0 for x in pnls) / len(pnls) if pnls else None,
        profit_factor=wins / loss if loss else None,
        expectancy=np.mean(pnls) if pnls else None,
        gross=np.mean(exposure),
        liquidations=liqs,
        capital_failure=min(eq) <= 0,
        size_rejections=denied["capital or size"],
        short_rejections=denied["short permissions"],
    )
    return stats, ledger, np.array(ret), np.array(matches)


def model(rows, group):
    blocks = {}
    for key, g in rows.groupby(group):
        # Overlapping holding returns are aggregated by decision month for uncertainty.
        monthly = g.groupby("month").y.mean()
        if len(g) < 30 or len(monthly) < 6:
            continue
        se = monthly.std() / np.sqrt(len(monthly))
        blocks[key if isinstance(key, tuple) else (key,)] = dict(
            n=len(g),
            mean=g.y.mean(),
            lower=g.y.mean() - 1.96 * se,
            q05=g.y.quantile(0.05),
            median=g.y.median(),
            q95=g.y.quantile(0.95),
            worst=g.y.min(),
            hit=(g.y > 0).mean(),
            gross_mean=g.gross.mean(),
            gross_q05=g.gross.quantile(0.05),
            gross_lower=g.gross.mean() - 1.96 * se,
        )
    return blocks


def predict(m, row, cols):
    return m.get(tuple(getattr(row, c) for c in cols))


def regime(tape, i):
    return (
        "up"
        if tape.spy.close.iat[i - 1] > tape.spy.close.iat[max(0, i - 61)]
        else "down"
    )


def forecast(tape, events, capital=290, low_fee=False):
    sample = []
    for idx, e in enumerate(events):
        if (
            tape.days[e.end] > pd.Timestamp(END)
            or e.reason == "right censored"
            or e.rank != 1
            or e.rule in INTRA | SHORT | {"momentum_63"}
        ):
            continue
        l = e.legs[0]
        q = quantity(capital, l.raw, True, low_fee)
        if not q:
            continue
        v = q * l.raw
        m = l.marks[-1]
        y = (
            m
            - 1
            - (cost(v, q, False, low_fee) + cost(v * m, q * l.units[-1], True, low_fee))
            / v
        )
        date = tape.days[e.i - 1]
        sample.append(
            dict(
                idx=idx,
                rule=e.rule,
                i=e.i,
                end=tape.days[e.end],
                year=date.year,
                month=str(date)[:7],
                regime=regime(tape, e.i),
                vol="high" if e.vol >= 0.05 else "lower",
                y=y,
                gross=m - 1,
            )
        )
    df = pd.DataFrame(sample)
    variants = [["rule"], ["rule", "regime", "vol"]]
    pred = []
    configs = {}
    for year in range(2024, 2028):
        cutoff = pd.Timestamp(f"{year}-01-01")
        inner = pd.Timestamp(f"{year - 1}-01-01")
        train = df[df.end < inner]
        valid = df[(df.year == year - 1) & (df.end < cutoff)]
        mods = [model(train, v) for v in variants]
        errors = [[], []]
        for row in valid.itertuples():
            pp = [predict(m, row, v) for m, v in zip(mods, variants)]
            if all(pp):
                for j, p in enumerate(pp):
                    errors[j].append(abs(row.y - p["mean"]))
        k = int(bool(errors[0]) and np.mean(errors[1]) < np.mean(errors[0]))
        cols = variants[k]
        fitted = model(df[df.end < cutoff], cols)
        configs[year] = dict(
            columns=cols,
            inner_matched=len(errors[0]),
            inner_mae=[float(np.mean(x)) if x else None for x in errors],
            cells={"|".join(key): v for key, v in fitted.items()},
        )
        for row in df[df.year == year].itertuples():
            p = predict(fitted, row, cols)
            if p:
                pred.append(
                    dict(
                        idx=row.idx,
                        i=row.i,
                        year=year,
                        rule=row.rule,
                        regime=row.regime,
                        vol=row.vol,
                        realized=row.y,
                        **p,
                    )
                )
    return pd.DataFrame(pred), configs


def load_signals(tape):
    df = pd.read_csv(OUT / "signals.csv.gz", parse_dates=["day"], keep_default_na=False)
    intra = pd.read_csv(
        OUT / "intraday.csv.gz", parse_dates=["day"], keep_default_na=False
    )
    spi = bars("SPY", "5m")
    rows = pd.concat([df, intra], ignore_index=True)
    ev = []
    known = []
    invalid = defaultdict(int)
    for row in rows.itertuples():
        e = tape.event(row)
        if e and row.rule in INTRA:
            at = pd.Timestamp(row.entry_time)
            sub = spi[spi.index.date == at.date()]
            if at not in sub.index or sub.empty:
                e = None
            else:
                e.benchmark = sub.close.iloc[-1] / sub.open.at[at] - 1
        ix = tape.days.get_loc(row.day) + 1
        if row.rank == 1 and row.rule not in SHORT | INTRA | {"momentum_63"}:
            known.append(
                dict(
                    i=ix,
                    rule=row.rule,
                    symbol=row.symbol,
                    regime=regime(tape, ix),
                    vol="high" if row.vol >= 0.05 else "lower",
                    year=row.day.year,
                )
            )
        if e:
            ev.append(e)
        else:
            invalid[row.rule] += 1
    return ev, known, invalid


def choose(known, configs):
    picked = {}
    for x in known:
        cfg = configs.get(x["year"], {})
        key = "|".join(x[k] for k in cfg.get("columns", []))
        cell = cfg.get("cells", {}).get(key)
        if cell and cell["lower"] > 0:
            r = (cell["mean"] / HOLDS[x["rule"]], x["rule"], x["symbol"])
            if r > picked.get(x["i"], (-np.inf, "", "")):
                picked[x["i"]] = r
    return picked


def main():
    tape = Tape()
    ev, known, invalid = load_signals(tape)
    pred, models = forecast(tape, ev)

    write_json(OUT / "annual_models.json", models)
    write_json(OUT / "replayed_model.json", models[2026])
    dump(pred, "forecasts.csv.gz")
    cal = (
        pred.assign(
            confidence=np.where(pred.lower > 0, "positive lower bound", "uncertain")
        )
        .groupby("confidence")
        .agg(
            n=("idx", "size"),
            expected=("mean", "mean"),
            realized=("realized", "mean"),
            forecast_hit=("hit", "mean"),
            actual_hit=("realized", lambda x: (x > 0).mean()),
            extreme=("realized", "min"),
        )
        .reset_index()
    )
    dump(cal, "calibration.csv")
    buckets = (
        pred.assign(
            quantile=pd.qcut(pred["mean"].rank(method="average"), 4, duplicates="drop")
        )
        .groupby("quantile", observed=True)
        .agg(
            n=("idx", "size"),
            expected=("mean", "mean"),
            realized=("realized", "mean"),
            forecast_hit=("hit", "mean"),
            actual_hit=("realized", lambda x: (x > 0).mean()),
        )
        .reset_index()
    )
    dump(buckets, "calibration_quartiles.csv")
    picked = choose(known, models)
    signals = defaultdict(lambda: defaultdict(list))
    byday = defaultdict(list)
    for e in ev:
        if e.rank <= 3:
            byday[e.rule, e.i].append(e)
        if e.rank == 1:
            signals[e.rule][e.i].append(e)
            if e.rule == picked.get(e.i, (0, "", ""))[1]:
                signals["adaptive"][e.i].append(e)
    full = pd.read_csv(OUT / "signals.csv.gz")
    stats = []
    ledger = []
    curves = {}
    joint = {}
    intracurves = {}
    shocks = []
    annual = []
    baseline = {}
    rules = sorted(set(HOLDS) | {"adaptive", "cash"})
    for rule in rules:
        intr = rule in INTRA
        start = pd.Timestamp("2026-10-09") if intr else pd.Timestamp(START)
        modes = [
            ("cash", {}),
            ("low_fee", dict(low=True)),
            ("fractional", dict(frac=True)),
            ("adverse", dict(adverse=True)),
            ("credit_1_5x", dict(lev=1.5, short=True)),
            ("credit_2x", dict(lev=2.0, short=True)),
        ]
        if rule in SHORT:
            modes.append(("located_1x", dict(short=True)))
        for cap in CAPITAL:
            for mode, kw in modes:
                st, legs, rr, mm = simulate(
                    tape,
                    signals[rule],
                    cap,
                    start,
                    END,
                    collect=(mode in ("cash", "located_1x")),
                    **kw,
                )
                stats.append(
                    dict(
                        rule=rule,
                        mode=mode,
                        capital=cap,
                        start=start.date(),
                        end=END,
                        **st,
                    )
                )
                if st["trades"] and np.isfinite(rr - mm).all():
                    (intracurves if intr else joint)[f"{rule}/{mode}/{cap}"] = rr - mm
                if cap == 290 and mode == "cash":
                    sorted_ret = np.sort(rr)
                    shocks.append(
                        dict(
                            rule=rule,
                            total_return=np.prod(1 + rr) - 1,
                            without_best=np.prod(1 + sorted_ret[:-1]) - 1,
                            without_five_best=np.prod(1 + sorted_ret[:-5]) - 1,
                            best_day=sorted_ret[-1],
                            worst_day=sorted_ret[0],
                        )
                    )
                if legs:
                    ledger.extend(
                        dict(profile=rule, mode=mode, capital=cap, **x) for x in legs
                    )
                if mode == ("located_1x" if rule in SHORT else "cash") and cap == 290:
                    if not intr:
                        curves[rule] = rr - mm
                    baseline[rule] = st
                    days = tape.days[(tape.days >= start) & (tape.days <= END)]
                    for year in set(days.year):
                        mask = days.year == year
                        annual.append(
                            dict(
                                rule=rule,
                                year=year,
                                net_return=(1 + rr[mask]).prod() - 1,
                                matched_spy=(1 + mm[mask]).prod() - 1,
                            )
                        )
    # Three equal independent cash sleeves consume distinct ranked opportunities.
    for cap in CAPITAL:
        for rule in ("relative_volume", "momentum", "gap_reverse"):
            books = {
                i: sorted(es, key=lambda e: e.rank)
                for (r, i), es in byday.items()
                if r == rule
            }
            st, _, _, _ = simulate(tape, books, cap, START, END, maxslots=3)
            stats.append(
                dict(
                    rule=rule,
                    mode="three_positions",
                    capital=cap,
                    start=START,
                    end=END,
                    **st,
                )
            )
    dump(pd.DataFrame(stats), "leaderboard.csv")
    dump(pd.DataFrame(ledger), "trade_attribution.csv.gz")
    dump(pd.DataFrame(annual), "annual.csv")
    dump(inference(curves), "family_inference.csv")
    for name, panel in [("joint_daily", joint), ("joint_intraday", intracurves)]:
        if panel:
            dump(inference(panel), name + "_inference.csv")
    dump(pd.DataFrame(shocks), "exceptional_days.csv")
    # Exclusions re-rank within the originally archived research queue, including unavailable ranked rows.
    robust = []
    for rule in ("relative_volume", "momentum", "gap_reverse", "adaptive"):
        base = pd.DataFrame(
            [
                x
                for x in ledger
                if x["profile"] == rule and x["mode"] == "cash" and x["capital"] == 290
            ]
        )
        if base.empty:
            continue
        for dim in ("symbol", "sector"):
            groups = base.groupby(dim).pnl.sum().sort_values(ascending=False)
            for group in groups.index:
                if rule == "adaptive":
                    filtered = full[
                        (full[dim] != group) & (~full.rule.isin(SHORT | INTRA))
                    ]
                    alternatives = filtered.sort_values("rank").drop_duplicates(
                        ["day", "rule"]
                    )
                    items = [
                        {
                            "i": (i := tape.days.get_loc(pd.Timestamp(x.day)) + 1),
                            "year": pd.Timestamp(x.day).year,
                            "rule": x.rule,
                            "symbol": x.symbol,
                            "regime": regime(tape, i),
                            "vol": "high" if x.vol >= 0.05 else "lower",
                        }
                        for x in alternatives.itertuples()
                    ]
                    selected = choose(items, models)
                    books = {
                        i: [e for e in byday[r, i] if e.s == s]
                        for i, (_, r, s) in selected.items()
                    }
                else:
                    filtered = (
                        full[(full.rule == rule) & (full[dim] != group)]
                        .sort_values("rank")
                        .drop_duplicates("day")
                    )
                    books = {}
                    for x in filtered.itertuples():
                        i = tape.days.get_loc(pd.Timestamp(x.day)) + 1
                        books[i] = [e for e in byday[rule, i] if e.s == x.symbol]
                st, _, _, _ = simulate(tape, books, 290, START, END)
                robust.append(
                    dict(
                        rule=rule,
                        exclude=dim,
                        name=group,
                        base_pnl=baseline[rule]["pnl"],
                        pnl=st["pnl"],
                        trades=st["trades"],
                    )
                )
    dump(pd.DataFrame(robust), "exclusions.csv")
    write_json(OUT / "unpriced_signals.json", dict(invalid))
    for etf in ("SPY", "QQQ"):
        f = bars(etf).loc[START:END]
        for cap in CAPITAL:
            for fractional in (False, True):
                q = quantity(cap, f.raw_open.iloc[0], fractional, False)
                v = f.raw_open.iloc[0] * q
                endv = v * f.close.iloc[-1] / f.open.iloc[0]
                pnl = (
                    endv - v - cost(v, q, False, False) - cost(endv, q, True, False)
                    if q
                    else 0
                )
                stats.append(
                    dict(
                        rule=etf,
                        mode="fractional_buy_hold" if fractional else "cash_buy_hold",
                        capital=cap,
                        pnl=pnl,
                        ending=cap + pnl,
                        trades=int(q > 0),
                    )
                )
    cohort = pd.read_csv(OUT / "cohort.csv")
    c = cohort[(cohort.day >= START) & (cohort.day <= END) & (cohort.prior > 0)]
    for col in ["observed_return", "loss_stress"]:
        for cap in CAPITAL:
            endv = cap * (1 + c[col]).prod()
            stats.append(
                dict(
                    rule="daily_equal_weight_eligible",
                    mode=col + "_gross_unfundable",
                    capital=cap,
                    pnl=endv - cap,
                    ending=endv,
                )
            )
    dump(pd.DataFrame(stats), "leaderboard.csv")


if __name__ == "__main__":
    main()
