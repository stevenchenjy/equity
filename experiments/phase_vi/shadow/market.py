"""Public source receipts, observed US daily bars and modeled closing liquidity."""

import gzip
import hashlib
import json
import math
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from urllib.parse import urlencode
from .common import NY, UTC, ROOT, clock, close, previous_session, stamp, digest

sys.path.insert(0, str(ROOT.parent / "phase_v/registry"))
from experiments.phase_v.registry.evaluate import atomic, parse


def facts(raw, symbol, day, observed):
    series, _, sha = parse(raw, symbol.replace(".", "-"))
    x = json.loads(raw)["chart"]["result"][0]
    dates = [str(datetime.fromtimestamp(t, NY).date()) for t in x["timestamp"]]
    i = dates.index(str(day))
    data = x["indicators"]["quote"][0]
    events = x.get("events", {})
    if set(events) - {"dividends", "splits", "capitalGains"}:
        raise ValueError("unsupported corporate action")

    def ex(e):
        return datetime.fromtimestamp(e["date"], NY).date()

    splits = [
        (ex(e), float(e["numerator"]) / float(e["denominator"]))
        for e in events.get("splits", {}).values()
    ]
    if any(not math.isfinite(r) or r <= 0 for _, r in splits):
        raise ValueError("invalid split")
    # The source's historical nominal closes are split-normalized at retrieval.
    observed_day = stamp(observed).astimezone(NY).date()
    later_splits = [r for d, r in splits if day < d <= observed_day]
    future = math.prod(later_splits)
    adj, raw_close = series[str(day)]
    mark = raw_close * future
    volume = data["volume"][i]
    if not isinstance(volume, (float, int)) or not math.isfinite(volume) or volume < 0:
        raise ValueError("missing observed volume")
    prior = previous_session(day)
    if str(prior) not in series:
        raise ValueError("missing adjacent total-return close")
    daily = adj / series[str(prior)][0] - 1
    actions = []
    for kind, items in events.items():
        for e in items.values():
            if ex(e) != day:
                continue
            item = dict(
                id=f"{symbol}/{day}/{kind}/{e['date']}",
                symbol=symbol,
                effective_date=str(day),
                known_at=close(day).isoformat(),
            )
            if kind == "splits":
                item.update(
                    kind="split", ratio=float(e["numerator"]) / e["denominator"]
                )
            else:
                item.update(
                    kind="dividend",
                    amount=float(e["amount"]) * future,
                    pay_date=str(day),
                )
            actions.append(item)
    bars = [
        dict(date=d, close=v[0]) for d, v in sorted(series.items()) if d <= str(day)
    ][-260:]
    return dict(
        symbol=symbol,
        bars=bars,
        mark=mark,
        daily_return=daily,
        provider_volume=volume,
        volume=volume / future,
        reconstructed_volume=bool(later_splits),
        actions=actions,
        sha256=sha,
        available_at=stamp(observed).isoformat(),
        session=str(day),
        mark_asof=close(day).isoformat(),
        source="Yahoo chart daily USD; price and volume observed; execution spread and depth modeled",
    )


def fetch_one(home, symbol, day):
    if not isinstance(symbol, str) or not re.fullmatch(
        r"[A-Z][A-Z0-9.\-]{0,11}", symbol
    ):
        raise ValueError("unsupported ticker")
    sym = symbol.replace(".", "-")
    wall = datetime.now(UTC)
    query = urlencode(
        dict(
            period1=int(clock(day - timedelta(days=405), 0).timestamp()),
            period2=int(
                clock(wall.astimezone(NY).date() + timedelta(days=1), 0).timestamp()
            ),
            interval="1d",
            events="div,splits,capitalGains",
            includeAdjustedClose="true",
        )
    )
    url = "https://query1.finance.yahoo.com/v8/finance/chart/" + sym + "?" + query
    cp = subprocess.run(
        [
            "/usr/bin/curl",
            "-fsS",
            "--max-time",
            "18",
            "--retry",
            "1",
            "-A",
            "Mozilla/5.0",
            url,
        ],
        capture_output=True,
        check=True,
    )
    captured = datetime.now(UTC)
    result = facts(cp.stdout, symbol, day, captured)
    receipt = home / "public_sources" / (result["sha256"] + ".json.gz")
    atomic(receipt, gzip.compress(cp.stdout, mtime=0))
    return result


def fetch_market(home, symbols, day):
    result, errors = {}, {}

    def request(sym):
        try:
            return sym, fetch_one(home, sym, day), None
        except (
            OSError,
            subprocess.SubprocessError,
            KeyError,
            ValueError,
            TypeError,
            IndexError,
            ZeroDivisionError,
        ) as e:
            return sym, None, type(e).__name__ + ": " + str(e)[:180]

    with ThreadPoolExecutor(max_workers=4) as workers:
        for sym, r, error in workers.map(request, sorted(set(symbols))):
            if error:
                errors[sym] = error
            else:
                result[sym] = r
    return result, errors


def quote_map(market):
    quotes = {}
    for sym, b in market.items():
        val = b["mark"]
        mult = {"TQQQ": 3, "SH": -1, "SQQQ": -3}.get(sym, 1)
        underlying = {"TQQQ": "QQQ", "SH": "SPY", "SQQQ": "QQQ"}.get(sym, sym)
        if underlying not in market:
            continue
        spot = market[underlying]["mark"]
        receipts = {s: market[s]["sha256"] for s in sorted({underlying, sym})}
        quotes[sym] = dict(
            asof=b["mark_asof"],
            available_at=max(
                (b["available_at"], market[underlying]["available_at"]), key=stamp
            ),
            mark=val,
            bid=val * 0.9995,
            ask=val * 1.0005,
            # A later split can obscure the vendor volume's original share units.
            # A recovered close may still value positions, with no fill at uncertain depth.
            depth=0 if b.get("reconstructed_volume") else int(0.0001 * b["volume"]),
            spot=spot,
            delta=mult * val / spot,
            source=b["sha256"] if underlying == sym else digest(receipts),
            source_receipts=receipts,
        )
    return quotes


def return_panel(market):
    out = {}
    for sym, r in market.items():
        bars = r["bars"]
        for a, b in zip(bars, bars[1:]):
            if a["date"] == str(previous_session(date.fromisoformat(b["date"]))):
                out.setdefault(b["date"], {})[sym] = b["close"] / a["close"] - 1
    return out
