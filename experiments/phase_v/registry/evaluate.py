"""Checkpoint markouts from observed US regular-session closes with private source receipts."""

import gzip
import json
import math
import os
import re
import subprocess
import tempfile
from datetime import date, datetime, timedelta, time
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlencode
from engine import HORIZONS, NY, UTC, append, aware, now, sha

HOLIDAYS = set(
    """
2026-01-01 2026-01-19 2026-02-16 2026-04-03 2026-05-25 2026-06-19 2026-07-03 2026-09-07 2026-11-26 2026-12-25
2027-01-01 2027-01-18 2027-02-15 2027-03-26 2027-05-31 2027-06-18 2027-07-05 2027-09-06 2027-11-25 2027-12-24
2028-01-17 2028-02-21 2028-04-14 2028-05-29 2028-06-19 2028-07-04 2028-09-04 2028-11-23 2028-12-25
""".split()
)


def sessions(seal_day, last_day):
    if seal_day.year < 2026 or last_day.year > 2028:
        raise ValueError("update verified exchange calendar")
    days = []
    d = seal_day + timedelta(days=1)
    while d <= last_day and len(days) <= max(HORIZONS):
        if d.weekday() < 5 and str(d) not in HOLIDAYS:
            days.append(str(d))
        d += timedelta(days=1)
    return days


def atomic(path, raw):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        f.write(raw)
        f.flush()
        os.fsync(f.fileno())
        tmp = Path(f.name)
    try:
        os.link(tmp, path)
    except FileExistsError:
        pass
    finally:
        tmp.unlink()


def parse(raw, symbol):
    data = json.loads(raw)["chart"]["result"][0]
    meta = data["meta"]
    if (
        meta["symbol"].upper() != symbol
        or meta.get("currency") != "USD"
        or meta.get("instrumentType") not in ("EQUITY", "ETF")
        or meta.get("exchangeTimezoneName") != "America/New_York"
        or meta.get("dataGranularity") != "1d"
    ):
        raise ValueError("unexpected quote identity, listing clock or interval")
    ind = data["indicators"]
    rows = {}
    for ts, adj, close in zip(
        data["timestamp"],
        ind["adjclose"][0]["adjclose"],
        ind["quote"][0]["close"],
        strict=True,
    ):
        day = str(datetime.fromtimestamp(ts, NY).date())
        if day in rows:
            raise ValueError("duplicate daily observation")
        if all(
            type(v) in (int, float) and math.isfinite(v) and v > 0 for v in (adj, close)
        ):
            rows[day] = (adj, close)
    split_dates = [
        str(datetime.fromtimestamp(v["date"], NY).date())
        for v in data.get("events", {}).get("splits", {}).values()
    ]
    return rows, split_dates, sha(raw)


class Quotes:
    def __init__(self, home, asof):
        self.home, self.asof = home, asof

    @lru_cache(maxsize=512)
    def get(self, symbol):
        if not isinstance(symbol, str) or not re.fullmatch(
            r"[A-Z][A-Z0-9.\-]{0,12}", symbol
        ):
            raise ValueError("unsupported public security identifier")
        sym = symbol.replace(".", "-")
        path = self.home / "quotes" / str(self.asof) / (sym + ".json.gz")
        if not path.exists():
            start = datetime.combine(date(2026, 12, 1), time.min, NY)
            end = datetime.combine(self.asof + timedelta(days=1), time.min, NY)
            url = (
                "https://query1.finance.yahoo.com/v8/finance/chart/"
                + sym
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
            result = subprocess.run(
                [
                    "/usr/bin/curl",
                    "--fail",
                    "--silent",
                    "--show-error",
                    "--max-time",
                    "16",
                    "-A",
                    "Mozilla/5.0",
                    url,
                ],
                capture_output=True,
                check=True,
            )
            parse(result.stdout, sym)
            atomic(path, gzip.compress(result.stdout, mtime=0))
        return parse(gzip.decompress(path.read_bytes()), sym)


def markout(record, dates, quotes, sealed_day):
    fields = record["fields"]
    sym = record["ticker"]
    symbols = [sym, "SPY"] + ([fields["sector_etf"]] if fields["sector_etf"] else [])
    paths, receipts = {}, {}
    for ticker in dict.fromkeys(symbols):
        series, splits, digest = quotes(ticker)
        if any(d not in series for d in dates):
            raise ValueError("daily observation missing from fixed path")
        pts = [series[d][0] for d in dates]
        paths[ticker] = [v / pts[0] - 1 for v in pts]
        receipts[ticker] = digest
        if ticker == sym:
            terminal_close = series[dates[-1]][1]
            split_after_seal = any(d > sealed_day for d in splits)
    ret = paths[sym][-1]
    sector = fields["sector_etf"]
    out = dict(
        origin_close=dates[0],
        end_close=dates[-1],
        sessions=len(dates) - 1,
        security_return=ret,
        spy_return=paths["SPY"][-1],
        excess_spy=ret - paths["SPY"][-1],
        excess_sector=ret - paths[sector][-1] if sector else None,
        sector_status="observed" if sector else "missing_mapping",
        mfe_close=max(paths[sym]),
        mae_close=min(paths[sym]),
        source_sha256=receipts,
        target_error_usd=None,
        brier_positive=None,
    )
    forecast = fields["forecast"] or {}
    if forecast.get("sessions") == len(dates) - 1:
        if forecast.get("probability_positive") is not None:
            out["brier_positive"] = (
                forecast["probability_positive"] - int(ret > 0)
            ) ** 2
        if (
            forecast.get("target_price")
            and forecast.get("price_basis") == "as_sealed_nominal_usd"
            and not split_after_seal
        ):
            out["target_error_usd"] = terminal_close - forecast["target_price"]
    return out


class FrozenMarks:
    def __init__(self, db, quotes):
        self.db, self.quotes = db, quotes
        self.cache = {
            r["id"]: json.loads(r["body"])
            for r in db.execute("SELECT id,body FROM ledger WHERE kind='market_mark'")
        }

    def path(self, symbol, days):
        # Adjusted-close levels across retrieval vintages have different units.
        # Pin each adjacent gross return from one matching vendor response.
        # Keep the nominal close and split information as known on capture.
        # The anchor is a separate dated record, also used by origin-only runs.
        keys = [symbol + "/" + days[0]] + [
            symbol + "/" + p + "/" + d for p, d in zip(days, days[1:])
        ]
        absent = [i for i, k in enumerate(keys) if k not in self.cache]
        if absent:
            rows, splits, receipt = self.quotes(symbol)
            new = {}
            missing = False
            with self.db:
                self.db.execute("BEGIN IMMEDIATE")
                for i in absent:
                    d = days[i]
                    prev = days[i - 1] if i else None
                    if d not in rows or (prev is not None and prev not in rows):
                        missing = True
                        continue
                    gross = rows[d][0] / rows[prev][0] if prev else 1.0
                    mark = dict(
                        symbol=symbol,
                        previous=prev,
                        date=d,
                        gross=gross,
                        adjusted_close=rows[d][0],
                        nominal_close=rows[d][1],
                        known_splits=splits,
                        source_sha256=receipt,
                    )
                    if not append(self.db, "market_mark", keys[i], mark, now()):
                        found = self.db.execute(
                            "SELECT body FROM ledger WHERE kind='market_mark' AND id=?",
                            (keys[i],),
                        ).fetchone()
                        mark = json.loads(found[0])
                    new[keys[i]] = mark
            self.cache.update(new)
            if missing:
                raise ValueError("daily observation missing from fixed path")
        marks = [self.cache[key] for key in keys]
        level = 1.0
        normalized = {}
        for d, m in zip(days, marks):
            level *= m["gross"]
            normalized[d] = (level, m["nominal_close"])
        terminal = marks[-1]
        return normalized, terminal["known_splits"], terminal["source_sha256"]


def evaluate(db, wall, quotes):
    local = wall.astimezone(NY)
    last = local.date() if local.hour >= 18 else local.date() - timedelta(days=1)
    failures = []
    done = {r[0] for r in db.execute("SELECT id FROM ledger WHERE kind='outcome'")}
    decisions = db.execute(
        "SELECT id,sealed,body FROM ledger WHERE kind='decision'"
    ).fetchall()
    frozen = FrozenMarks(db, quotes)
    for row in decisions:
        record = json.loads(row["body"])
        if not record["ticker"] or all(
            row["id"] + "/" + str(h) in done for h in HORIZONS
        ):
            continue
        day = aware(row["sealed"]).astimezone(NY).date()
        days = sessions(day, last)
        if not days:
            continue
        # Record first-seen daily links even between scheduled score horizons.
        # Missing inputs on one security cannot prevent other receipts from sealing.
        symbols = [record["ticker"], "SPY", record["fields"]["sector_etf"]]
        for sym in dict.fromkeys(s for s in symbols if s):
            try:
                frozen.path(sym, days)
            except (
                OSError,
                ValueError,
                KeyError,
                IndexError,
                TypeError,
                subprocess.SubprocessError,
            ) as e:
                failures.append(
                    [row["id"] + "/marks/" + sym, type(e).__name__, str(e)[:120]]
                )
        for h in HORIZONS:
            key = row["id"] + "/" + str(h)
            if len(days) <= h or key in done:
                continue
            try:
                window = days[: h + 1]
                outcome = markout(
                    record, window, lambda sym: frozen.path(sym, window), str(day)
                )
                outcome["decision_id"] = row["id"]
                outcome["mark_basis"] = (
                    "first-seen origin and same-vintage adjacent returns"
                )
                with db:
                    db.execute("BEGIN IMMEDIATE")
                    append(db, "outcome", key, outcome, now())
            except (
                OSError,
                ValueError,
                KeyError,
                IndexError,
                TypeError,
                subprocess.SubprocessError,
            ) as e:
                failures.append([key, type(e).__name__, str(e)[:120]])
    return failures
