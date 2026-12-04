"""Funded small-account competition. Cash, matched index exposure and dates reconcile."""

from collections import defaultdict
import numpy as np
import pandas as pd
from model import inputs, run as fit, actions, bars, HORIZONS
from paths import HERE, OUT, csv
import sys

sys.path.insert(0, str(HERE.parent / "active_stocks"))
from engine import quantity, cost, settlement_index, settlement
from study import inference


def controls(f):
    book = {}
    masks = actions(f)
    for rule, (sign, mask) in masks.items():
        for h in HORIZONS if rule in ("earnings", "bearish") else [5]:
            group = f[mask].copy()
            group["strength"] = group.relative.abs() * group.rvol.clip(upper=10)
            if rule == "relative_volume":
                group["strength"] = group.rvol
            if rule == "momentum":
                group["strength"] = group.pre
            if rule == "breakout":
                group["strength"] = group.breakout
            v = group.sort_values(
                ["i", "strength", "symbol"], ascending=[True, False, True]
            ).drop_duplicates("i")
            book[f"{rule}_{h}"] = {
                int(r.i): (r.Index, h, sign, rule, -1) for r in v.itertuples()
            }
    return book


class Market:
    def __init__(self, f):
        self.f = f
        self.x = list(f.itertuples())
        self.rs = f[["r" + str(i) for i in range(1, 21)]].to_numpy()
        self.spy = bars("SPY").sort_index()
        self.d = self.spy.index
        self.first = self.d.searchsorted("2024-01-01")
        self.end = self.d.get_loc("2026-11-30")
        self.bench = self.spy.close.pct_change(fill_method=None).to_numpy()
        self.open_ret = (self.spy.close / self.spy.open - 1).to_numpy()

    def simulate(
        self,
        name,
        book,
        *,
        fractional=False,
        slip=0.001,
        level=1,
        route="stock",
        risk_gate=False,
        opening=False,
        shared=None,
    ):
        cap = 290.0
        cash = cap
        clear = 0
        pos = None
        peak = cap
        dd = 0.0
        stopped = False
        eq = []
        bench = []
        daily_cost = 0.0
        legs = []
        execs = {}
        held = 0.0
        rejected = defaultdict(int)
        prev = cap
        miss = 0
        floor = False
        for day in range(self.first, self.end + 1):
            item = book.get(day)
            active = pos
            if pos is None and item and day >= clear and not stopped and cash > 0:
                idx, h, sign, rule, band = item
                r = self.x[idx]
                px = r.open_entry if opening else r.entry_close
                exposure = (
                    (0.5 if band < 4 else 1)
                    if route == "confidence_half_full"
                    else level
                )
                q = (
                    quantity(cash * exposure, px, fractional, True, slip, sell=sign < 0)
                    if np.isfinite(px) and px > 0
                    else 0
                )
                if not q:
                    rejected["entry_price_or_size"] += 1
                else:
                    val = q * px
                    entrycost = cost(val, q, sign < 0, True, slip)
                    coll = val / exposure if exposure > 1 else val
                    # Borrowed exposure reserves fees from the cash collateral as well.
                    if coll + entrycost > cash and exposure > 1:
                        q = quantity(
                            cash * exposure,
                            px,
                            fractional,
                            True,
                            slip * exposure,
                            sell=sign < 0,
                        )
                        val = q * px
                        coll = val / exposure
                        entrycost = cost(val, q, sign < 0, True, slip)
                    if q and coll + entrycost <= cash + 1e-7:
                        cash -= coll + entrycost
                        daily_cost += entrycost
                        pos = dict(
                            idx=idx,
                            h=h,
                            sign=sign,
                            rule=rule,
                            band=band,
                            start=day,
                            q=q,
                            px=px,
                            stake=val,
                            coll=coll,
                            ratio=1.0,
                            fee=entrycost,
                            carry=0.0,
                            early=False,
                        )
                        execs[day] = item
            match = 0.0
            if pos:
                p = pos
                age = day - p["start"]
                idx = p["idx"]
                sg = p["sign"]
                x = self.x[idx]
                exp = p["stake"] * p["ratio"]
                hold = age + (1 if opening else 0)
                dr = (
                    (x.entry_bar_return if opening else 0.0)
                    if not age
                    else self.rs[idx, age - 1]
                )
                if hold:
                    held += exp / max(prev, 0.001)
                    match = (
                        sg
                        * exp
                        / max(prev, 0.001)
                        * (self.open_ret[day] if not age else self.bench[day])
                    )
                if age:
                    days = (self.d[day] - self.d[day - 1]).days
                    funding = (
                        (
                            max(0, p["stake"] - p["coll"]) * 0.08
                            + (p["stake"] * 0.1 if sg < 0 else 0)
                        )
                        * days
                        / 365
                    )
                    p["carry"] += funding
                    daily_cost += funding
                if not np.isfinite(dr):
                    # Explicit stress for an unpriceable held leg; never discard the selected trade.
                    miss += 1
                    dr = -1.0 if sg > 0 else 1.0
                    p["early"] = True
                p["ratio"] *= max(0, 1 + dr)
                v = p["coll"] + sg * p["stake"] * (p["ratio"] - 1) - p["carry"]
                liquid = (sg < 0 or level > 1) and v < 0.30 * p["stake"] * p["ratio"]
                if hold >= p["h"] or p["early"] or liquid or day == self.end:
                    exitcost = (
                        cost(p["stake"] * p["ratio"], p["q"], sg > 0, True, slip)
                        if p["ratio"] > 0
                        else 0.0
                    )
                    pnl = v - p["coll"] - p["fee"] - exitcost
                    cash += v - exitcost
                    daily_cost += exitcost
                    legs.append(
                        dict(
                            strategy=name,
                            signal_id=x.accession,
                            symbol=x.symbol,
                            rule=p["rule"],
                            catalyst="earnings release",
                            signal=x.available,
                            entry=self.d[p["start"]].date(),
                            exit=self.d[day].date(),
                            side=sg,
                            hold=hold,
                            target=p["h"],
                            entry_price=p["px"],
                            exit_ratio=p["ratio"],
                            qty=p["q"],
                            stake=p["stake"],
                            fees=p["fee"] + exitcost + p["carry"],
                            net=pnl,
                            confidence_band=p["band"],
                            missing_mark=p["early"],
                            maintenance=liquid,
                            instrument=route,
                        )
                    )
                    clear = settlement_index(self.d, day, settlement(self.d[day]))
                    pos = None
                    v = 0
                nav = cash + v
            else:
                nav = cash
            peak = max(peak, nav)
            dd = max(dd, 1 - nav / peak)
            floor |= nav <= 0
            if risk_gate and dd >= 0.25:
                stopped = True
            eq.append(nav / prev - 1 if prev > 0 else 0.0)
            bench.append(match)
            prev = nav
        return (
            self.summary(
                name,
                prev,
                dd,
                legs,
                daily_cost,
                held,
                eq,
                bench,
                book,
                miss,
                stopped,
                floor,
                rejected,
            ),
            legs,
            np.array(eq),
            np.array(bench),
            execs,
        )

    def summary(
        self,
        name,
        nav,
        dd,
        legs,
        fees,
        held,
        eq,
        bench,
        book,
        miss,
        stopped,
        floor,
        rejected,
    ):
        pnl = [v["net"] for v in legs]
        gain = sum(v for v in pnl if v > 0)
        loss = -sum(v for v in pnl if v < 0)
        n = len(pnl)
        years = (self.d[self.end] - self.d[self.first]).days / 365.25
        if abs(sum(pnl) - (nav - 290)) > 1e-5:
            raise ValueError("cash reconciliation failed")
        return dict(
            strategy=name,
            evidence="historical",
            start=290,
            ending=nav,
            net=nav - 290,
            compounded=nav / 290 - 1,
            trades=n,
            stocks_ranked_first=len(
                {
                    self.x[v[0]].symbol
                    for d, v in book.items()
                    if self.first <= d <= self.end
                }
            ),
            stocks_funded=len({v["symbol"] for v in legs}),
            win_rate=sum(v > 0 for v in pnl) / n if n else None,
            expectancy=np.mean(pnl) if n else None,
            profit_factor=gain / loss if loss else None,
            max_drawdown=dd,
            cagr=(nav / 290) ** (1 / years) - 1 if nav > 0 else None,
            avg_hold=np.mean([v["hold"] for v in legs]) if n else None,
            trading_and_financing_cost=fees,
            utilization=held / len(eq),
            matched_spy_net=290 * (np.prod(1 + np.array(bench)) - 1),
            unpriceable_stresses=miss,
            entry_rejections=sum(rejected.values()),
            suspended=stopped,
            exhausted_capital=floor,
        )


def main(root):
    f = inputs()
    m = Market(f)
    adaptive, pred = fit(f, root)
    book = controls(f) | adaptive
    stats = []
    trades = []
    curves = {}
    cashdates = None
    for name, b in book.items():
        short = name.startswith("bearish") or name == "adaptive_two_sided"
        st, ls, rr, mm, ds = m.simulate(
            name, b, route="conditional_locate" if short else "stock"
        )
        rule = name.rsplit("_", 1)[0]
        mask = actions(f).get(rule, (None, np.ones(len(f), bool)))[1]
        st.update(
            stocks_evaluated=f.loc[
                mask & f.i.between(m.first, m.end), "symbol"
            ].nunique(),
            feasibility="hypothetical short locate" if short else "ordinary cash",
            mode="representative",
            annualization_years=(m.d[m.end] - m.d[m.first]).days / 365.25,
        )
        stats.append(st)
        trades.extend(v | dict(mode="representative") for v in ls)
        curves[name] = rr - mm
        if name == "adaptive_cash":
            cashdates = ds
        for mode, opts in [
            ("adverse", dict(slip=0.003)),
            ("next_open", dict(opening=True)),
            ("fractional", dict(fractional=True)),
        ]:
            v, other, *_ = m.simulate(name, b, **opts)
            trades.extend(z | dict(mode=mode) for z in other)
            stats.append(
                v
                | dict(
                    mode=mode,
                    stocks_evaluated=st["stocks_evaluated"],
                    feasibility=(
                        "historical symbol entitlement unknown"
                        if mode == "fractional"
                        else st["feasibility"]
                    ),
                )
            )
    for nm, opts in [
        ("matched_full", {}),
        ("matched_half", dict(level=0.5)),
        ("matched_confidence", dict(route="confidence_half_full")),
        ("matched_margin", dict(level=1.5, route="theoretical_margin")),
        ("matched_fully_invested_fractional", dict(fractional=True)),
    ]:
        v, ls, rr, mm, _ = m.simulate(nm, cashdates, **opts)
        stats.append(
            v
            | dict(
                mode="matched_decisions",
                stocks_evaluated=len({m.x[v[0]].symbol for v in cashdates.values()}),
                feasibility="financing sensitivity"
                if nm == "matched_margin"
                else "cash sensitivity",
            )
        )
        trades.extend(z | dict(mode="matched_decisions") for z in ls)
    v, *_ = m.simulate("cash", {})
    stats.append(v | dict(mode="benchmark", stocks_evaluated=0, feasibility="cash"))
    for frac in (False, True):
        name = "SPY_fractional" if frac else "SPY_whole"
        spy = m.spy.iloc[m.first : m.end + 1]
        raw = spy.raw_close.iloc[0]
        q = quantity(290, raw, frac, True)
        v = q * raw
        entry_fee = cost(v, q, False, True) if q else 0.0
        marked = 290 - entry_fee + v * (spy.close / spy.close.iloc[0] - 1)
        ex = cost(v * spy.close.iloc[-1] / spy.close.iloc[0], q, True, True) if q else 0
        marked.iloc[-1] -= ex
        if q:
            trades.append(
                dict(
                    strategy=name,
                    mode="benchmark",
                    signal_id="passive_start",
                    symbol="SPY",
                    rule="buy_hold",
                    catalyst="calendar",
                    signal=m.d[m.first].date(),
                    entry=m.d[m.first].date(),
                    exit=m.d[m.end].date(),
                    hold=len(spy) - 1,
                    target=len(spy) - 1,
                    fees=entry_fee + ex,
                    net=marked.iloc[-1] - 290,
                    qty=q,
                    stake=v,
                    entry_price=raw,
                    exit_ratio=spy.close.iloc[-1] / spy.close.iloc[0],
                    side=1,
                    instrument="fractional ETF",
                    confidence_band=-1,
                )
            )
        nav = marked.iloc[-1]
        n = len(spy)
        years = (spy.index[-1] - spy.index[0]).days / 365.25
        stats.append(
            dict(
                strategy=name,
                evidence="historical",
                start=290,
                ending=nav,
                net=nav - 290,
                compounded=nav / 290 - 1,
                trades=int(q > 0),
                stocks_evaluated=1,
                stocks_funded=int(q > 0),
                win_rate=float(nav > 290) if q else None,
                expectancy=nav - 290 if q else None,
                max_drawdown=float(
                    (1 - marked / np.maximum.accumulate(np.r_[290, marked])[1:]).max()
                ),
                cagr=(nav / 290) ** (1 / years) - 1,
                avg_hold=n - 1 if q else None,
                trading_and_financing_cost=entry_fee + ex,
                utilization=v / 290,
                mode="benchmark",
                feasibility="fractional modeled" if frac else "whole share",
            )
        )
    csv(root / "leaderboard.csv", pd.DataFrame(stats))
    csv(root / "trade_ledger.csv.gz", pd.DataFrame(trades))
    csv(root / "family_tests.csv", inference(curves))
    return f, pred


if __name__ == "__main__":
    main(OUT)
