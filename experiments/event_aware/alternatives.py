"""Prospectively pair executable alternative marks with the same ordinary signal."""

from datetime import date, timedelta
import json, math, statistics
from .classifier import moment
from .portfolio import fresh, at_exit, fill_cost
from experiments.market_wide.runtime import log, session

# Verified fund identities. New mandates require a source-controlled revision.
ISSUER = {"NVDA": "NVDL", "COIN": "CONL"}


def options_for(deep, day):
    out = {}
    for s, t in ISSUER.items():
        out[s] = [dict(ticker=t, multiplier=1, kind="leveraged_etf")]
    for s, o in deep.get("instruments", {}).get("options", {}).items():
        c = o.get("legs", {}).get("call", {})
        if (
            c.get("underlying") == s
            and c.get("standard")
            and c.get("multiplier") == 100
            and c.get("expiry", "") > str(day)
        ):
            out.setdefault(s, []).append(
                dict(ticker=c["code"], multiplier=100, kind="call", expiry=c["expiry"])
            )
    return out


def viable(q, p, at, cap=True):
    if not fresh(q, at) or (q["ask"] - q["bid"]) / q["ask"] > 0.01:
        return False
    if not q.get("venue") or (cap and q.get("capacity", 0) < 1):
        return False
    return p["multiplier"] == 1 or (
        q.get("option") and q.get("multiplier") == q.get("contract_size") == 100
    )


def paired(db, slot, at, day, quotes, alternatives, pairs, pick, due):
    from .portfolio import regular

    for key, v in list(pairs.items()):
        s = v["symbol"]
        q = quotes.get(v["ticker"])
        stock = quotes.get(s)
        start = date.fromisoformat(v["due"])
        if day > date.fromisoformat(v.get("maturity", v["due"])) or (
            "entry" not in v and day > start
        ):
            log(db, slot, "instruments", "unpriced_pair", v)
            del pairs[key]
            continue
        if (
            day < start
            or not regular(at)
            or not viable(q, v, at, "entry" not in v)
            or not fresh(stock, at)
        ):
            continue
        if not stock.get("venue") or min(
            moment(q["asof"]), moment(stock["asof"])
        ) <= moment(v["sealed"]):
            continue
        if "entry" not in v:
            count = min(
                int(q["capacity"]),
                int(q["ask_size"]),
                int(290 / (v["multiplier"] * q["ask"] * 1.001 + 0.04)),
            )
            units = min(
                int(290 / (stock["ask"] * 1.001 + 0.000003)), int(stock["ask_size"])
            )
            if min(count, units) <= 0:
                continue
            v.update(entry=q.copy(), ordinary=stock.copy(), count=count, units=units)
        if (
            at_exit(day, start, v["hold"], at)
            and q["bid_size"] >= v["count"]
            and stock["bid_size"] >= v["units"]
            and min(moment(q["asof"]), moment(stock["asof"]))
            > max(moment(v["entry"]["asof"]), moment(v["ordinary"]["asof"]))
        ):

            def pnl(first, last, n, m):
                return (
                    (last["bid"] - first["ask"]) * n * m
                    - fill_cost(first, n, m, False)
                    - fill_cost(last, n, m, True)
                )

            alt = pnl(v["entry"], q, v["count"], v["multiplier"])
            ordinary = pnl(v["ordinary"], stock, v["units"], 1)
            log(
                db,
                slot,
                "instruments",
                "paired_exit",
                dict(
                    **v,
                    exit=q,
                    ordinary_exit=stock,
                    increment=alt - ordinary,
                    net=alt,
                    ordinary_net=ordinary,
                ),
            )
            del pairs[key]
    if not pick:
        return None
    s = pick["symbol"]
    h = pick["hold"]
    c = pick["category"]
    chosen = []
    for p in alternatives.get(s, []):
        if p["kind"] == "leveraged_etf" and h != 1:
            continue
        target = date.fromisoformat(due)
        remaining = h - 1
        while remaining:
            target += timedelta(days=1)
            remaining -= int(session(target))
        if p.get("expiry", "9999-12-31") <= str(target):
            continue
        key = "/".join([due, s, p["ticker"], pick["rule"], str(h), c])
        completed = db.execute(
            "SELECT 1 FROM ledger WHERE event IN ('paired_exit','unpriced_pair') AND json_extract(body,'$.key')=? LIMIT 1",
            (key,),
        ).fetchone()
        if not completed:
            pairs.setdefault(
                key,
                dict(
                    **p,
                    key=key,
                    maturity=str(target),
                    day=str(day),
                    due=due,
                    symbol=s,
                    rule=pick["rule"],
                    hold=h,
                    category=c,
                    sealed=at.isoformat(),
                ),
            )
        obs = {}
        for (body,) in db.execute("SELECT body FROM ledger WHERE event='paired_exit'"):
            r = json.loads(body)
            if (r["symbol"], r["kind"], r["rule"], r["hold"], r["category"]) == (
                s,
                p["kind"],
                pick["rule"],
                h,
                c,
            ):
                obs[r["due"]] = r["increment"]
        months = {}
        for d, x in obs.items():
            months.setdefault(d[:7], []).append(x)
        if len(obs) < 30 or len(months) < 6:
            continue
        values = [statistics.mean(v) for v in months.values()]
        edge = statistics.mean(values) - statistics.stdev(values) / math.sqrt(
            len(values)
        )
        if edge > 0 and viable(quotes.get(p["ticker"]), p, at):
            chosen.append((edge, p["ticker"], p["multiplier"], p["kind"]))
    return max(chosen)[1:] if chosen else None
