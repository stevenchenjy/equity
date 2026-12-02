"""Independent nominal regular closes, received separately from proprietary market data."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import hashlib, json, math, re, subprocess
from pathlib import Path
from urllib.parse import urlencode
from experiments.phase_vi.shadow.common import (
    NY,
    close,
    previous_session,
    session,
    stamp,
)
from experiments.phase_vi_hardening.reporting import custody

CACHE = (
    Path.home() / "Library/Application Support/EquityInvestmentIntelligencePublicCloses"
)
SYMBOL = re.compile(r"[A-Z][A-Z0-9]{0,5}(?:[.-][A-Z])?")


def valid(symbol):
    return isinstance(symbol, str) and SYMBOL.fullmatch(symbol) is not None


def completed(as_of):
    local = stamp(as_of).astimezone(NY)
    day = local.date()
    return day if session(day) and local >= close(day) else previous_session(day)


def market_url(symbol, day):
    start = int(datetime.combine(day, datetime.min.time(), NY).timestamp())
    end = int(
        datetime.combine(day + timedelta(days=1), datetime.min.time(), NY).timestamp()
    )
    return f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?" + urlencode(
        {"period1": start, "period2": end, "interval": "1d", "includePrePost": "false"}
    )


def parse_close(raw, symbol, day, received):
    at = stamp(received)
    q = json.loads(raw)["chart"]
    r = q["result"][0]
    m = r["meta"]
    if (
        q.get("error")
        or m["symbol"] != symbol
        or m["currency"] != "USD"
        or m["exchangeTimezoneName"] != "America/New_York"
        or m.get("dataGranularity") != "1d"
        or datetime.fromtimestamp(m["regularMarketTime"], timezone.utc) < close(day)
        or m.get("instrumentType") not in {"EQUITY", "ETF"}
        or at < close(day)
    ):
        raise ValueError("unverified issue, currency, clock or price basis")
    ts = r["timestamp"]
    prices = r["indicators"]["quote"][0]["close"]
    if len(ts) != len(prices):
        raise ValueError("bar length mismatch")
    rows = [
        p
        for t, p in zip(ts, prices)
        if datetime.fromtimestamp(t, NY).date() == day
        and datetime.fromtimestamp(t, timezone.utc) <= at
    ]
    if (
        len(rows) != 1
        or isinstance(rows[0], bool)
        or not isinstance(rows[0], (int, float))
        or not math.isfinite(rows[0])
        or rows[0] <= 0
    ):
        raise ValueError("missing positive completed close")
    return {
        "symbol": symbol,
        "price": float(rows[0]),
        "currency": "USD",
        "as_of": close(day).isoformat(),
        "retrieved_at": at.isoformat(),
        "source": market_url(symbol, day),
        "basis": "unadjusted regular-session daily close, Yahoo Finance chart",
        "provider": "Yahoo Finance",
        "payload_sha256": hashlib.sha256(raw).hexdigest(),
    }


def load_public_closes(
    as_of, symbols=("ETN", "CRM", "QQQ"), *, cache=CACHE, for_day=None
):
    cutoff = stamp(as_of)
    day = for_day or completed(cutoff)
    if day not in (completed(cutoff), previous_session(completed(cutoff))):
        raise ValueError("price view excludes unrelated or future sessions")
    return archived_closes(cutoff, day, symbols, cache=cache)


def archived_closes(as_of, day, symbols, *, cache=CACHE):
    """Load a specified completed session for an event-window comparison."""
    cutoff = stamp(as_of)
    if not session(day) or close(day) > cutoff:
        return {}
    out = {}
    if custody.private_directory(cache) is None:
        return out
    for sym in dict.fromkeys(symbols):
        if not valid(sym):
            continue
        raw = custody.read(cache / f"{day}.{sym}.json", private=True, missing=True)
        if raw is None:
            continue
        r = json.loads(raw)
        if (
            r["symbol"] != sym
            or r["source"] != market_url(sym, day)
            or stamp(r["as_of"]) != close(day)
            or r["currency"] != "USD"
            or not math.isfinite(r["price"])
            or r["price"] <= 0
            or stamp(r["retrieved_at"]) < stamp(r["as_of"])
        ):
            raise ValueError("invalid cached public observation")
        if stamp(r["retrieved_at"]) <= cutoff:
            out[sym] = r
    return out


def stage_public_closes(symbols=("ETN", "CRM", "QQQ"), *, cache=CACHE):
    """Bounded network; immutable first successful receipt per instrument/session."""
    now = datetime.now(timezone.utc)
    day = completed(now)
    syms = list(dict.fromkeys(s for s in symbols if valid(s)))[:24]
    custody.private_directory(cache, create=True)
    days = (day, previous_session(day))
    cached = {d: load_public_closes(now, syms, cache=cache, for_day=d) for d in days}

    def one(task):
        sym, day = task
        if sym in cached[day]:
            return task, "cached"
        try:
            proc = subprocess.run(
                [
                    "/usr/bin/curl",
                    "--disable",
                    "--fail",
                    "--silent",
                    "--show-error",
                    "--max-time",
                    "5",
                    "--max-filesize",
                    "262144",
                    "--user-agent",
                    "Mozilla/5.0",
                    "--",
                    market_url(sym, day),
                ],
                capture_output=True,
                timeout=7,
                check=True,
            )
            r = parse_close(proc.stdout, sym, day, datetime.now(timezone.utc))
            path = cache / f"{day}.{sym}.json"
            try:
                custody.publish(
                    path,
                    json.dumps(r, sort_keys=True, allow_nan=False).encode(),
                    private=True,
                )
            except (FileExistsError, ValueError):
                if sym not in load_public_closes(
                    datetime.now(timezone.utc), [sym], cache=cache, for_day=day
                ):
                    raise
            return task, "staged"
        except (
            OSError,
            subprocess.SubprocessError,
            KeyError,
            TypeError,
            IndexError,
            ValueError,
        ):
            return task, "unavailable"

    with ThreadPoolExecutor(max_workers=6) as pool:
        result = dict(pool.map(one, [(s, d) for d in days for s in syms]))
        return {
            "session": str(day),
            "symbols": {s: result[s, day] for s in syms},
            "previous_session_symbols": {s: result[s, days[1]] for s in syms},
        }
