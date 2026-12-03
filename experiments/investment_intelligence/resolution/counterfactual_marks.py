"""Read sealed Phase V links and stage independent, first-seen public fallback bars."""

from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import UTC, date, datetime, time, timedelta
from hashlib import sha256
import json
from math import isfinite
from pathlib import Path
import sqlite3
import subprocess
from urllib.parse import urlencode

from experiments.phase_vi.shadow.common import NY, close, next_session, stamp
from experiments.phase_vi_hardening.reporting import custody
from ..research.prices import valid
from ..research.registry import digest


def gate(day):
    return datetime.combine(date.fromisoformat(day), time(18), NY)


def cutoff_day(at):
    t = stamp(at).astimezone(NY)
    return str(t.date() if t.hour >= 18 else t.date() - timedelta(days=1))


def positive(v):
    return type(v) in (float, int) and isfinite(v) and v > 0


def link_id(sym, prev, day):
    return "/".join(x for x in (sym, prev, day) if x)


def chain_links(sym, days):
    return [
        (
            link_id(sym, days[i - 1] if i else None, d),
            sym,
            days[i - 1] if i else None,
            d,
        )
        for i, d in enumerate(days)
    ]


def check(k, m):
    if (
        k != link_id(m["symbol"], m["previous"], m["date"])
        or not valid(m["symbol"])
        or not positive(m["gross"])
        or not positive(m["nominal_close"])
        or (not m["previous"] and m["gross"] != 1)
        or (
            m["previous"]
            and str(next_session(date.fromisoformat(m["previous"]))) != m["date"]
        )
        or stamp(m["source_available_at"]) < gate(m["date"])
        or len(m["source_sha256"]) != 64
        or any(c not in "0123456789abcdef" for c in m["source_sha256"])
    ):
        raise ValueError(
            "counterfactual market link has an invalid identity, clock, price or receipt"
        )


def read_frozen(home, requested, cutoff):
    if not requested:
        return {}
    got = {}
    f = Path(home) / "ledger.sqlite3"
    if not f.is_file():
        return got
    with closing(sqlite3.connect(f.as_uri() + "?mode=ro", uri=True, timeout=3)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        head = "0" * 64
        prior = None
        for n, row in enumerate(
            db.execute(
                "SELECT seq,kind,id,sealed,body,prev,hash FROM ledger ORDER BY seq"
            ),
            1,
        ):
            seq, kind, ident, sealed, raw, prev, h = row
            at = stamp(sealed)
            if at > cutoff:
                break
            if (
                n != seq
                or prev != head
                or (prior and at < prior)
                or digest([prev, kind, ident, sealed, raw]) != h
            ):
                raise ValueError("frozen decision registry chain mismatch")
            head, prior = h, at
            if kind == "market_mark" and ident in requested:
                rec = json.loads(raw)
                m = {
                    k: rec[k]
                    for k in (
                        "symbol",
                        "previous",
                        "date",
                        "gross",
                        "nominal_close",
                        "source_sha256",
                    )
                }
                m.update(
                    source="frozen_phase_v",
                    source_available_at=at.isoformat(),
                    frozen_entry=h,
                )
                check(ident, m)
                got[ident] = m
    return got


def quote_url(sym, first, last):
    start = datetime.combine(date.fromisoformat(first), time.min, NY)
    end = datetime.combine(date.fromisoformat(last) + timedelta(days=1), time.min, NY)
    return (
        "https://query1.finance.yahoo.com/v8/finance/chart/"
        + sym.replace(".", "-")
        + "?"
        + urlencode(
            dict(
                period1=int(start.timestamp()),
                period2=int(end.timestamp()),
                interval="1d",
                events="div,splits",
                includeAdjustedClose="true",
            )
        )
    )


def fetch(sym, first, last):
    url = quote_url(sym, first, last)
    proc = subprocess.run(
        [
            "/usr/bin/curl",
            "--disable",
            "--fail",
            "--silent",
            "--show-error",
            "--max-time",
            "6",
            "--max-filesize",
            "1048576",
            "--user-agent",
            "Mozilla/5.0",
            "--",
            url,
        ],
        capture_output=True,
        check=True,
        timeout=8,
    )
    return proc.stdout, datetime.now(UTC).isoformat()


def parse(raw, sym, available):
    doc = json.loads(raw)["chart"]
    r = doc["result"][0]
    m = r["meta"]
    if (
        doc.get("error")
        or m.get("symbol") != sym.replace(".", "-")
        or m.get("currency") != "USD"
        or m.get("instrumentType") not in {"ETF", "EQUITY"}
        or m.get("exchangeTimezoneName") != "America/New_York"
        or m.get("dataGranularity") != "1d"
    ):
        raise ValueError("public mark provider identity mismatch")
    bars = {}
    for unix, a, c in zip(
        r["timestamp"],
        r["indicators"]["adjclose"][0]["adjclose"],
        r["indicators"]["quote"][0]["close"],
        strict=True,
    ):
        day = datetime.fromtimestamp(unix, NY).date()
        if day.isoformat() in bars:
            raise ValueError("duplicate mark date")
        if (
            positive(a)
            and positive(c)
            and gate(str(day)) <= stamp(available)
            and datetime.fromtimestamp(m["regularMarketTime"], UTC) >= close(day)
        ):
            bars[str(day)] = (a, c)
    return bars


def receipt_links(path, symbol, needs):
    data = json.loads(custody.read(path, private=True))
    raw = data["raw_utf8"].encode()
    if (
        data["symbol"] != symbol
        or data["url"] != quote_url(symbol, data["first"], data["through"])
        or sha256(raw).hexdigest() != data["sha256"]
    ):
        raise ValueError("public quote custody mismatch")
    bars = parse(raw, symbol, data["available_at"])
    out = {}
    for k, _, prev, d in needs:
        if d not in bars or (prev and prev not in bars):
            continue
        m = dict(
            symbol=symbol,
            previous=prev,
            date=d,
            gross=bars[d][0] / bars[prev][0] if prev else 1,
            nominal_close=bars[d][1],
            source_sha256=data["sha256"],
            source="public_adjusted_bars",
            source_available_at=data["available_at"],
            source_url=data["url"],
            receipt_file="counterfactual-prices/" + path.parent.name + "/" + path.name,
        )
        check(k, m)
        out[k] = m
    return out


def fallback(symbol, needs, home, through, loader, now):
    first = min(day for _, _, prev, d in needs for day in (prev or d, d))
    url = quote_url(symbol, first, through)
    root = custody.private_directory(home, home / "counterfactual-prices", create=True)
    folder = custody.private_directory(home, root / through, create=True)
    at = stamp(now)
    slot = at.astimezone(NY).strftime("%Y%m%d-%H") + (
        "30" if at.astimezone(NY).minute >= 30 else "00"
    )
    target = folder / f"{symbol}.{sha256(url.encode()).hexdigest()}.{slot}.json"
    got = {}
    # A retry after an interrupted publication reuses the first saved, eligible vendor bytes.
    # Search by capture range so a restart on a later day also recovers outstanding links.
    archived = sorted(
        p
        for d in root.iterdir()
        if first <= d.name <= through
        for p in custody.private_directory(home, d).glob(f"{symbol}.*.json")
    )
    for path in archived:
        rows = receipt_links(path, symbol, needs)
        for ident, m in rows.items():
            received = stamp(m["source_available_at"])
            if received <= at and (
                ident not in got or received < stamp(got[ident]["source_available_at"])
            ):
                got[ident] = m
    if len(got) == len(needs) or target in archived:
        return got
    try:
        raw, available = loader(symbol, first, through)
    except (OSError, ValueError, subprocess.SubprocessError):
        if not got:
            raise
        return got
    data = {
        "symbol": symbol,
        "first": first,
        "through": through,
        "url": url,
        "available_at": stamp(available).isoformat(),
        "raw_utf8": raw.decode(),
        "sha256": sha256(raw).hexdigest(),
    }
    try:
        custody.publish(
            target, (json.dumps(data, sort_keys=True) + "\n").encode(), private=True
        )
    except ValueError:
        if custody.read(target, private=True, missing=True) is None:
            raise
    got.update(receipt_links(target, symbol, [r for r in needs if r[0] not in got]))
    return got


def stage(requested, registry_home, home, cutoff, *, loader=fetch):
    now = stamp(cutoff)
    errors = {}
    if not requested:
        return {"marks": {}, "errors": {}, "public_requests_or_cache_reads": 0}
    try:
        got = read_frozen(registry_home, requested, now)
    except (OSError, ValueError, sqlite3.Error, KeyError, TypeError) as e:
        got = {}
        errors["frozen_registry"] = type(e).__name__
    pending = defaultdict(list)
    for k, v in requested.items():
        if k not in got:
            pending[v[1]].append(v)

    def one(item):
        sym, rows = item
        try:
            retained = fallback(sym, rows, home, cutoff_day(now), loader, now)
            return (
                sym,
                retained,
                ("incomplete_dated_bars" if len(retained) < len(rows) else None),
            )
        except (
            OSError,
            ValueError,
            KeyError,
            IndexError,
            TypeError,
            subprocess.SubprocessError,
        ) as e:
            return sym, {}, type(e).__name__

    if pending:
        with ThreadPoolExecutor(max_workers=4) as pool:
            for sym, rows, error in pool.map(one, pending.items()):
                got.update(rows)
                if error:
                    errors[sym] = error
    return {
        "marks": got,
        "errors": errors,
        "public_requests_or_cache_reads": len(pending),
    }
