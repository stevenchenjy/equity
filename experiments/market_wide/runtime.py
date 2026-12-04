"""Read-only broad market scan, immutable paper decisions and after-close calibration."""

from contextlib import closing as close_resource
import csv
import hashlib
import io
import json
import math
from pathlib import Path
import sqlite3
import statistics
from datetime import UTC, datetime, timedelta, time
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo
from experiments.market_wide.depth import read_bars, review
from experiments.market_wide.common import ordinary
from experiments.phase_vi.execution.calendar_clock import (
    EARLY,
    session,
    settlement_date,
)
from experiments.operational_integration.broker.transport import CodexMCP, BrokerError
from experiments.operational_integration.broker.adapter import Reader, rows

NY = ZoneInfo("America/New_York")
SOURCE = "https://www.nasdaqtrader.com/dynamic/SymDir/nasdaqtraded.txt"
REG = Path(__file__).with_name("registry.json")


def previous(d):
    d -= timedelta(days=1)
    while not session(d):
        d -= timedelta(days=1)
    return d


def scalar(x):
    try:
        y = float(x)
        return y if math.isfinite(y) else 0.0
    except (ValueError, TypeError):
        return 0.0


def fee(v, q):
    return v * 0.001 + 2.02 + 0.05 * math.ceil(q)


def rank(result):
    eligible = [
        v
        for v in result.values()
        if v.get("rvol") is not None and v["price"] >= 5 and v["adv"] >= 1e7
    ]
    vr = sorted(eligible, key=lambda x: (-x["vol"], x["symbol"]))[:10]
    rv = sorted(
        (x for x in eligible if x["move"] > 0), key=lambda x: (-x["rvol"], x["symbol"])
    )
    union = {x["symbol"]: x for x in vr + rv[:10]}
    return len(eligible), list(union.values()), rv


def directory():
    with urlopen(
        Request(SOURCE, headers={"User-Agent": "Mozilla/5.0 EquityResearch"}), timeout=8
    ) as r:
        raw = r.read(4_000_000)
    result = {}
    for row in csv.DictReader(io.StringIO(raw.decode()), delimiter="|"):
        s = row["Symbol"]
        if (
            row["Test Issue"] == "N"
            and row["ETF"] == "N"
            and ordinary(s, row["Security Name"])
        ):
            result[s] = row["Security Name"]
    if len(result) < 2000:
        raise ValueError("incomplete US directory")
    return result, hashlib.sha256(raw).hexdigest()


def setup(db):
    db.executescript("""
    CREATE TABLE IF NOT EXISTS records(slot TEXT PRIMARY KEY, payload TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS state(key TEXT PRIMARY KEY, payload TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS ledger(id INTEGER PRIMARY KEY, slot TEXT, profile TEXT, event TEXT, body TEXT);
    CREATE TABLE IF NOT EXISTS registrations(version TEXT PRIMARY KEY, hash TEXT NOT NULL);
    """)
    spec = json.loads(REG.read_text())
    h = hashlib.sha256(
        b"".join(
            REG.with_name(f).read_bytes()
            for f in ("registry.json", "model.json", "runtime.py", "common.py")
        )
    ).hexdigest()
    db.execute("INSERT OR IGNORE INTO registrations VALUES(?,?)", (spec["version"], h))
    if (
        db.execute(
            "SELECT hash FROM registrations WHERE version=?", (spec["version"],)
        ).fetchone()[0]
        != h
    ):
        raise ValueError("registered strategy changed")
    return spec


def get(db, key, default):
    row = db.execute("SELECT payload FROM state WHERE key=?", (key,)).fetchone()
    return json.loads(row[0]) if row else default


def put(db, key, value):
    db.execute(
        "INSERT OR REPLACE INTO state VALUES(?,?)",
        (key, json.dumps(value, allow_nan=False)),
    )


def log(db, slot, profile, event, body):
    db.execute(
        "INSERT INTO ledger(slot,profile,event,body) VALUES(?,?,?,?)",
        (slot, profile, event, json.dumps(body, allow_nan=False)),
    )


def snapshots(reader, symbols, issues):
    out = {}
    received = []
    calls = 0

    def read(names, depth):
        nonlocal calls
        if calls >= 110:
            return
        calls += 1
        try:
            response = reader.read(
                "quote_market_snapshot", {"code_list": ["US." + s for s in names]}
            )
            at = datetime.fromisoformat(response["received_at"])
            received.append(response["payload_sha256"])
            for v in rows(response["data"], "quote_market_snapshot"):
                s = v.get("code", "").removeprefix("US.")
                if s not in names:
                    raise ValueError("symbol mismatch")
                if s in out:
                    raise ValueError("duplicate provider symbol")
                t = scalar(v.get("update_time")) / 1000
                if t <= 0 or t > at.timestamp() + 1:
                    continue
                out[s] = (v, at, t)
        except BrokerError as exc:
            issues[exc.code] = issues.get(exc.code, 0) + 1
            if (
                exc.code
                in (
                    "partial_provider_response",
                    "invalid_provider_response",
                    "permission_denied",
                )
                and depth < 3
                and len(names) > 1
            ):
                mid = len(names) // 2
                read(names[:mid], depth + 1)
                read(names[mid:], depth + 1)
            if exc.code in (
                "authentication_required",
                "transport_timeout",
                "rate_limited",
                "transport_unavailable",
            ):
                raise

    for i in range(0, len(symbols), 200):
        read(symbols[i : i + 200], 0)
    return out, received, calls


def normalize(snaps, hist, base_day, day, live, sector):
    output = {}
    for s, (q, at, t) in snaps.items():
        if (
            q.get("data_date") != str(day)
            or not q.get("equity_valid")
            or q.get("suspension")
            or str(q.get("sec_status", "NORMAL")).upper()
            not in ("NORMAL", "1", "0", "")
        ):
            continue
        p = scalar(q.get("last_price"))
        prev = scalar(q.get("prev_close_price"))
        vol = scalar(q.get("volume"))
        if min(p, prev, vol) <= 0:
            continue
        h = hist.get(s, {})
        b = scalar(q.get("bid_price"))
        a = scalar(q.get("ask_price"))
        age = at.timestamp() - t
        fresh = (
            live
            and 0 <= age <= 120
            and a >= b > 0
            and scalar(q.get("bid_vol")) > 0
            and scalar(q.get("ask_vol")) > 0
            and datetime.fromtimestamp(t, NY).date() == day
        )
        op = scalar(q.get("open_price"))
        r = p / prev - 1
        v = dict(
            symbol=s,
            price=p,
            move=r,
            volume=vol,
            open=op,
            gap=op / prev - 1,
            sector=h.get("sector", sector.get(s, "Unknown")),
            rvol=None,
            asof=datetime.fromtimestamp(t, UTC).isoformat(),
            received_at=at.isoformat(),
            bid=b,
            ask=a,
            bid_size=scalar(q.get("bid_vol")),
            ask_size=scalar(q.get("ask_vol")),
            fresh=fresh,
        )
        if (
            base_day == str(previous(day))
            and len(h.get("volumes", [])) == 20
            and abs(h["prices"][-1] / prev - 1) < 0.025
        ):
            quantities = h["volumes"]
            v.update(
                rvol=vol / statistics.median(quantities),
                vol=statistics.stdev(h["returns"][1:] + [r]),
                adv=statistics.median(
                    p0 * v0 for p0, v0 in zip(h["prices"], quantities)
                ),
            )
        output[s] = v
    return output


def daily_state(output, hist, base_day, day):
    consecutive = base_day == str(previous(day))
    new = {}
    for s, q in output.items():
        h = hist.get(s, {}) if consecutive else {}
        if h and abs(h["prices"][-1] / (q["price"] / (1 + q["move"])) - 1) >= 0.025:
            h = {}
        new[s] = dict(
            name=s,
            sector=q["sector"],
            prices=(h.get("prices", []) + [q["price"]])[-20:],
            volumes=(h.get("volumes", []) + [q["volume"]])[-20:],
            returns=(h.get("returns", []) + [q["move"]])[-20:],
        )
    return dict(day=str(day), symbols=new)


def choices(queue, model, regime):
    rules = {
        "relative_volume": lambda v: (
            v["rvol"] if v["rvol"] > 2 and v["move"] > 0 else 0
        ),
        "gap_continue": lambda v: (
            v["gap"] if v["gap"] > 0.02 and v["price"] > v["open"] else 0
        ),
        "gap_reverse": lambda v: (
            -v["gap"] if v["gap"] < -0.02 and v["price"] > v["open"] else 0
        ),
    }
    fixed = {}
    forecasts = []
    for rule, score in rules.items():
        candidates = sorted(
            (x for x in queue if score(x) > 0), key=lambda q: (-score(q), q["symbol"])
        )
        if not candidates:
            continue
        q = candidates[0]
        fixed[rule] = q["symbol"]
        attrs = dict(
            rule=rule, regime=regime, vol="high" if q["vol"] >= 0.05 else "lower"
        )
        key = "|".join(attrs.get(k, "unknown") for k in model.get("columns", []))
        cell = model.get("cells", {}).get(key)
        if cell and cell["lower"] > 0:
            forecasts.append((cell["mean"], rule, q["symbol"], cell))
    rv = fixed.get("relative_volume")
    pick = max(forecasts, default=None)
    return dict(
        relative_volume=dict(symbol=rv, rule="relative_volume") if rv else None,
        adaptive_cash=dict(symbol=pick[2], rule=pick[1], forecast=pick[3])
        if pick
        else None,
    )


def advance(db, profiles, slot, day, live, closing, quotes, decisions, spec):
    for key in spec["profiles"]:
        p = profiles.setdefault(
            key,
            dict(
                cash=spec["capital"],
                peak=spec["capital"],
                position=None,
                pending=None,
                drawdown=0.0,
                sessions=[],
                exits=[],
                fees=0.0,
                retired=False,
            ),
        )
        pos = p["position"]
        order = p["pending"]
        if live and pos:
            q = quotes.get(pos["symbol"], {})
            if q.get("fresh"):
                pos["mark"] = q["bid"]
                v = pos["quantity"] * q["bid"]
                nav = p["cash"] + v
                p["peak"] = max(nav, p["peak"])
                p["drawdown"] = max(p["drawdown"], 1 - nav / p["peak"])
                if str(day) not in pos["dates"]:
                    pos["dates"].append(str(day))
                elapsed = (day - datetime.fromisoformat(pos["dates"][0]).date()).days
                held = sum(session(day - timedelta(days=k)) for k in range(elapsed + 1))
                if (
                    held >= spec["hold_sessions"]
                    or q["bid"] <= 0.92 * pos["entry"]
                    or p["drawdown"] >= 0.25
                ):
                    if q["bid_size"] >= pos["quantity"]:
                        charges = fee(v, pos["quantity"])
                        pnl = v - pos["stake"] - charges - pos["entry_fee"]
                        log(
                            db,
                            slot,
                            key,
                            "exit",
                            dict(
                                **pos,
                                asof=q["asof"],
                                bid=q["bid"],
                                fee=charges,
                                pnl=pnl,
                                reason="time or risk exit",
                            ),
                        )
                        p["cash"] += v - charges
                        p["fees"] += charges
                        p["exits"].append(pnl)
                        p["position"] = None
                        p["settles"] = settlement_date(day)
        if order and live:
            if order["day"] != str(previous(day)):
                log(db, slot, key, "expired", order)
                p["pending"] = None
            elif (
                not p["position"]
                and not p["retired"]
                and p["drawdown"] < 0.25
                and p.get("settles", "") <= str(day)
            ):
                q = quotes.get(order["symbol"], {})
                if q.get("fresh") and q["asof"] > order["sealed"]:
                    qty = max(
                        0, math.floor((p["cash"] - 2.02) / (q["ask"] * 1.001 + 0.05))
                    )
                    qty = min(qty, int(q["ask_size"]))
                    stake = qty * q["ask"]
                    charges = fee(stake, qty)
                    if qty:
                        p["cash"] -= stake + charges
                        p["fees"] += charges
                        p["position"] = dict(
                            symbol=order["symbol"],
                            entry=q["ask"],
                            stake=stake,
                            quantity=qty,
                            entry_fee=charges,
                            mark=q["bid"],
                            dates=[str(day)],
                            decision=order,
                            entry_asof=q["asof"],
                        )
                        log(db, slot, key, "entry", p["position"])
                    else:
                        log(db, slot, key, "rejected_cash_or_size", order)
                    p["pending"] = None
        if closing:
            if str(day) not in p["sessions"]:
                p["sessions"].append(str(day))
            pos = p["position"]
            if pos and (mark := quotes.get(pos["symbol"])):
                pos["mark"] = mark["price"]
                nav = p["cash"] + pos["mark"] * pos["quantity"]
                p["peak"] = max(p["peak"], nav)
                p["drawdown"] = max(p["drawdown"], 1 - nav / p["peak"])
            if p["pending"]:
                log(db, slot, key, "expired", p["pending"])
                p["pending"] = None
            xs = p["exits"]
            if (
                len(xs) >= 30
                and len(p["sessions"]) >= 126
                and statistics.mean(xs)
                + 1.96 * statistics.stdev(xs) / math.sqrt(len(xs))
                < 0
            ):
                p["retired"] = True
            d = decisions.get(key)
            if d and not p["position"] and not p["retired"] and p["drawdown"] < 0.25:
                p["pending"] = dict(
                    **d, day=str(day), sealed=datetime.now(UTC).isoformat()
                )
            log(
                db,
                slot,
                key,
                "decision",
                dict(
                    selected=p["pending"],
                    status="retired" if p["retired"] else "evaluated",
                ),
            )
    return profiles


def counterfactuals(db, slot, day, closing, quotes, queue):
    active = get(db, "counterfactuals", [])
    keep = []
    for o in active:
        if not closing or o["day"] == str(day):
            keep.append(o)
            continue
        o["age"] += 1
        elapsed = (day - datetime.fromisoformat(o["day"]).date()).days
        if sum(session(day - timedelta(days=k)) for k in range(elapsed)) >= 3:
            q = quotes.get(o["symbol"])
            log(
                db,
                slot,
                "screen",
                "counterfactual",
                dict(
                    **o,
                    exit_day=str(day),
                    mark_return=q["price"] / o["price"] - 1 if q else None,
                ),
            )
        else:
            keep.append(o)
    if closing:
        keep.extend(
            dict(symbol=q["symbol"], day=str(day), age=0, price=q["price"])
            for q in queue
        )
    put(db, "counterfactuals", keep)


def evaluate(db, profiles):
    stats = {}
    for key, p in profiles.items():
        pos = p["position"]
        n = p["cash"] + (pos["quantity"] * pos["mark"] if pos else 0)
        xs = p["exits"]
        loss = -sum(x for x in xs if x < 0)
        stats[key] = dict(
            nav=n,
            pnl=n - 290,
            marked_exposure=(n - p["cash"]) / n if n > 0 else None,
            drawdown=p["drawdown"],
            completed_sessions=len(p["sessions"]),
            exits=len(xs),
            frequency=len(xs) / len(p["sessions"]) if p["sessions"] else None,
            win_rate=sum(x > 0 for x in xs) / len(xs) if xs else None,
            expectancy=statistics.mean(xs) if xs else None,
            profit_factor=sum(x for x in xs if x > 0) / loss if loss else None,
            fees=p["fees"],
            pending=p["pending"],
            retired=p["retired"],
        )
    by = {}
    cal = []
    counter = []
    for profile, event, body in db.execute(
        "SELECT profile,event,body FROM ledger WHERE event IN ('exit','counterfactual') ORDER BY id"
    ):
        r = json.loads(body)
        if event == "counterfactual":
            if r["mark_return"] is not None:
                counter.append(r["mark_return"])
            continue
        for dimension, key in [
            ("stock", r["symbol"]),
            ("strategy", r["decision"]["rule"]),
            ("instrument", "ordinary shares"),
            ("regime", r["decision"].get("regime", "unavailable")),
        ]:
            k = profile + "/" + dimension + "/" + key
            by[k] = by.get(k, 0) + r["pnl"]
        if r["decision"].get("forecast"):
            cal.append(
                dict(
                    expected=r["decision"]["forecast"]["mean"],
                    realized=r["pnl"] / r["stake"],
                )
            )
    return dict(
        profiles=stats,
        attribution=by,
        calibration=cal,
        matured_counterfactuals=len(counter),
        positive_counterfactuals=sum(y > 0 for y in counter),
        negative_counterfactuals=sum(y < 0 for y in counter),
    )


def run(home, clock=None):
    now = (clock or datetime.now(UTC)).astimezone(NY)
    day = now.date()
    if not session(day):
        return dict(status="closed_exchange")
    end = time(13 if str(day) in EARLY else 16)
    live = time(9, 30) <= now.time() < end
    closing = now.time() >= time(end.hour, 20)
    if not live and not closing:
        return dict(status="outside_collection_window")
    slot = str(day) + (
        "/close" if closing else "/" + str(now.hour) + "-" + str(now.minute // 30)
    )
    root = Path(home) / "market-wide"
    root.mkdir(exist_ok=True, parents=True)
    with (
        close_resource(sqlite3.connect(root / "research.sqlite3", timeout=3)) as db,
        db,
    ):
        spec = setup(db)
        prior = db.execute(
            "SELECT payload FROM records WHERE slot=?", (slot,)
        ).fetchone()
        if prior:
            return json.loads(prior[0])
        seed = get(db, "history", None)
        if seed is None:
            if not (root / "seed.json").exists():
                return dict(status="awaiting_verified_history_seed")
            seed = json.loads((root / "seed.json").read_text())
        model = json.loads(Path(__file__).with_name("model.json").read_text())
        issues = {}
        names, nh = directory()
        syms = sorted(set(names) | {"SPY"})
        with CodexMCP() as src:
            rd = Reader(src, provenance="authenticated_mcp")
            snap, receipts, calls = snapshots(rd, syms, issues)
            prior_names = get(db, "next_intraday", [])
            intraday = (
                read_bars(rd, prior_names[:2], day) if live and prior_names else {}
            )
        # Require an independently returned same-day benchmark date for the model regime.
        benchmark = snap.pop("SPY", None)
        regime = "unknown"
        if (
            benchmark
            and benchmark[0].get("data_date") == str(day)
            and scalar(benchmark[0].get("close_price_60day")) > 0
        ):
            regime = (
                "up"
                if benchmark[0]["last_price"] > benchmark[0]["close_price_60day"]
                else "down"
            )
        data = normalize(snap, seed["symbols"], seed["day"], day, live, {})
        count, queue, rv = rank(data)
        good = len(data) >= 0.75 * len(names)
        deep = {}
        if (closing or (live and now.hour in (12, 15) and now.minute >= 30)) and rv:
            with CodexMCP() as src:
                deep = review(src, [v["symbol"] for v in rv[:2]], datetime.now(UTC))
        if closing and good:
            put(db, "next_intraday", [v["symbol"] for v in rv[:2]])
        decisions = choices(queue, model, regime) if closing and good and count else {}
        for d in decisions.values():
            if d:
                d["regime"] = regime
        profiles = get(db, "profiles", {})
        at = datetime.now(NY)
        if live and (at.date() != day or at.time() >= end):
            live = False
        for v in data.values():
            v["fresh"] = bool(
                v["fresh"]
                and live
                and (at - datetime.fromisoformat(v["asof"])).total_seconds() <= 120
            )
        advance(db, profiles, slot, day, live, closing and good, data, decisions, spec)
        put(db, "profiles", profiles)
        if closing and good:
            put(db, "history", daily_state(data, seed["symbols"], seed["day"], day))
        counterfactuals(db, slot, day, closing and good, data, queue)
        status = (
            "completed"
            if good and count
            else ("history_warming" if good else "partial_quotes")
        )
        report = dict(
            status=status,
            version=spec["version"],
            slot=slot,
            asof=at.isoformat(),
            directory=len(names),
            directory_sha256=nh,
            broker_rows=len(snap),
            same_day=len(data),
            stage_one=count,
            shortlist=queue,
            top_relative_volume=[v["symbol"] for v in rv[:10]],
            ionq_rank=next(
                (n for n, q in enumerate(rv, 1) if q["symbol"] == "IONQ"), None
            ),
            economic_scope="simulated cash-funded shares",
            regular_session=live,
            broker_batches=calls,
            payload_hashes=receipts,
            issues=issues,
            regime=regime,
            intraday=intraday,
            deep=deep,
            decisions=decisions,
            evaluation=evaluate(db, profiles),
        )
        if good:
            db.execute(
                "INSERT INTO records VALUES(?,?)",
                (slot, json.dumps(report, allow_nan=False)),
            )
        db.commit()
        return report


def brief(record):
    return dict(
        status=record["status"],
        slot=record.get("slot"),
        eligible=record.get("stage_one"),
        same_day=record.get("same_day"),
        top=record.get("top_relative_volume", [])[:3],
        profiles=record.get("evaluation", {}).get("profiles", {}),
    )
