"""One prospectively registered earnings comparator driven by the existing publisher."""

from contextlib import closing
from datetime import datetime, time
from pathlib import Path
import hashlib
import json
import random
import sqlite3
import statistics

from experiments.event_aware import runtime as rt
from experiments.event_aware.portfolio import advance, fresh, initial, regular, stats
from experiments.phase_vi.execution.calendar_clock import EARLY, NY, session

HERE = Path(__file__).resolve().parent
PROFILE = "earnings_five_cash_v1"


def setup(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS state(key TEXT PRIMARY KEY,payload TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS records(slot TEXT PRIMARY KEY,body TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS registrations(version TEXT PRIMARY KEY,hash TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS ledger(id INTEGER PRIMARY KEY,slot TEXT,profile TEXT,event TEXT,body TEXT);
    """)
    sha = hashlib.sha256(
        (HERE / "PROTOCOL.md").read_bytes() + Path(__file__).read_bytes()
    ).hexdigest()
    db.execute("INSERT OR IGNORE INTO registrations VALUES(?,?)", (PROFILE, sha))
    if (
        db.execute(
            "SELECT hash FROM registrations WHERE version=?", (PROFILE,)
        ).fetchone()[0]
        != sha
    ):
        raise ValueError("earnings comparator fingerprint changed")


def choose(broad, events, day):
    def close(d):
        return datetime.combine(d, time(13 if str(d) in EARLY else 16), NY)

    candidates = []
    if broad.get("slot") != str(day) + "/close":
        return None
    for q in broad.get("shortlist", []):
        symbol = q["symbol"]
        e = events.get(symbol, {})
        releases = [
            x
            for x in e.get("confirmed", [])
            if x["kind"] == "earnings_release"
            and close(rt.previous(day)) < rt.moment(x["accepted"]) <= close(day)
        ]
        if (
            releases
            and q.get("rvol", 0) > 1
            and q.get("move", 0) > 0
            and e.get("category") not in {"acquisition", "deal_status_changed"}
        ):
            candidates.append((q["move"] * q["rvol"], symbol, releases[0]))
    return sorted(candidates, key=lambda v: (-v[0], v[1]))[0] if candidates else None


def bound(values, lower):
    if len(values) < 20:
        return None
    rng = random.Random(120326)
    n = len(values)
    means = []
    for _ in range(999):
        sample = []
        while len(sample) < n:
            i = rng.randrange(n)
            sample.extend(values[(i + k) % n] for k in range(5))
        means.append(statistics.mean(sample[:n]))
    return sorted(means)[49 if lower else 949]


def current_broad(home, slot):
    p = Path(home) / "event-aware/research.sqlite3"
    if not p.is_file():
        return {}
    with closing(sqlite3.connect(p.as_uri() + "?mode=ro", uri=True)) as db:
        b = rt.get(db, "broad", {})
    return b if b.get("slot") == slot else {}


def retained_quotes(home, slot, now):
    path = Path(home) / "event-aware/research.sqlite3"
    if not path.is_file():
        return {}
    result = {}
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        for (body,) in db.execute(
            "SELECT body FROM ledger WHERE slot=? AND event IN ('entry','exit','reject_entry') ORDER BY id",
            (slot,),
        ):
            q = json.loads(body).get("quote", {})
            if q.get("venue") and q.get("symbol") and fresh(q, now):
                result[q["symbol"]] = q
    return result


def standings(home, event, summary, closed):
    path = Path(home) / "event-aware/research.sqlite3"
    records = {}
    if path.is_file():
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
            for name, body in db.execute(
                "SELECT profile,body FROM ledger WHERE event='exit' ORDER BY id"
            ):
                item = json.loads(body)
                d = item["position"]["decision"]
                forecast = d.get("forecast") or {}
                records.setdefault(name, []).append(
                    dict(
                        hold=item["actual_hold"],
                        win=int(item["net_pnl"] > 0),
                        actual=item["net_pnl"] / item["position"]["stake"],
                        forecast=forecast.get("shrunk"),
                        prob=forecast.get("hit"),
                    )
                )
    table = {}
    for name, v in {**event.get("profiles", {}), PROFILE: summary}.items():
        rr = records.get(name, [])
        scored = [r for r in rr if r.get("forecast") is not None]
        prob = [r for r in rr if r.get("prob") is not None]
        values = [r["hold"] for r in (closed if name == PROFILE else rr)]
        table[name] = {
            k: v.get(k)
            for k in (
                "nav",
                "pnl",
                "compounded",
                "expectancy",
                "profit_factor",
                "win_rate",
                "drawdown",
                "costs",
                "capital_utilization",
                "exits",
                "regular_sessions",
            )
        }
        table[name].update(
            average_hold=statistics.mean(values) if values else None,
            return_bias=statistics.mean(r["actual"] - r["forecast"] for r in scored)
            if scored
            else None,
            brier=statistics.mean((r["prob"] - r["win"]) ** 2 for r in prob)
            if prob
            else None,
        )
    return table


def cadence(home, now, registration):
    local = now.astimezone(NY)
    day = local.date()
    end = 780 if str(day) in EARLY else 960
    minute = local.hour * 60 + local.minute
    result = {}
    for directory, step, column in (
        ("market-wide", 30, "payload"),
        ("event-aware", 10, "body"),
    ):
        expected = {}
        for start in range(570, end, step):
            tick = datetime.combine(day, time(*divmod(start, 60)), NY)
            if tick <= registration or start + step > minute:
                continue
            h, m = divmod(start, 60)
            key = f"{day}/{h}-{m // 30}" if step == 30 else f"{day}/{h:02d}{m // 10}"
            expected[key] = False
        path = Path(home) / directory / "research.sqlite3"
        if expected and path.is_file():
            with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
                for slot, body in db.execute(
                    f"SELECT slot,{column} FROM records WHERE slot LIKE ?",
                    (str(day) + "/%",),
                ):
                    if slot in expected:
                        row = json.loads(body)
                        expected[slot] = bool(
                            row.get("regular_session") and row.get("same_day", 0) > 0
                            if step == 30
                            else row.get("fresh_symbols", 0) > 0
                        )
        result[directory] = dict(
            completed_windows_due=len(expected),
            verified=sum(expected.values()),
            missing_or_unverified=[k for k, v in expected.items() if not v],
        )
    return result


def observe(home, clock, event, broad=None, fetch=rt.shortlist_quotes):
    now = clock()
    local = now.astimezone(NY)
    day = local.date()
    live = regular(now)
    if not session(day):
        return dict(status="outside_session")
    slot = str(day) + (
        "/" + local.strftime("%H") + str(local.minute // 10) if live else "/close"
    )
    if not live and (
        local.hour < (13 if str(day) in EARLY else 16) or event.get("slot") != slot
    ):
        return dict(status="awaiting_current_close")
    root = Path(home) / "earnings-alpha"
    root.mkdir(exist_ok=True)
    with closing(sqlite3.connect(root / "research.sqlite3", timeout=8)) as db, db:
        setup(db)
        saved = db.execute("SELECT body FROM records WHERE slot=?", (slot,)).fetchone()
        if saved:
            return json.loads(saved[0])
        p = rt.get(db, "portfolio", initial())
        closed = rt.get(db, "closed", [])
        issues = {}
        active = p["position"] or p["pending"]
        quotes = {}
        if live and active:
            try:
                quotes = retained_quotes(home, slot, now)
                required = {active["ticker"], "SPY"}
                capacity = {active["ticker"]} if p["pending"] else set()
                missing = {
                    s
                    for s in required
                    if s not in quotes
                    or (s in capacity and "capacity" not in quotes[s])
                }
                if missing:
                    new, _, telemetry = fetch(missing, missing & capacity, missing)
                    quotes.update(new)
                    issues = telemetry.get("issues", {})
            except Exception as exc:
                issues["broker"] = type(exc).__name__
        for symbol, q in list(quotes.items()):
            if q.get("data_date") != str(day) or not (
                q.get("open", 0) > 0 and "gap" in q
            ):
                issues[symbol + "/underlying"] = "missing current session open or gap"
                del quotes[symbol]
        at = clock()
        if (live and not regular(at)) or at.astimezone(NY).date() != day:
            return dict(status="crossed_session_boundary")
        events = event.get("events", {}) if event.get("slot") == slot else {}

        def emit(kind, body):
            if kind in {"entry", "exit"}:
                q = quotes.get("SPY")
                ref = q if fresh(q, at) and q.get("venue") else None
                body["benchmark_quote"] = ref
                if kind == "entry":
                    body["position"]["entry_benchmark"] = ref
                else:
                    pos = body["position"]
                    start = pos.get("entry_benchmark")
                    matched = (
                        pos["stake"] * (ref["bid"] / start["ask"] - 1)
                        if start and ref
                        else None
                    )
                    item = dict(
                        symbol=pos["ticker"],
                        rule=pos["decision"]["rule"],
                        instrument=pos["instrument"],
                        catalyst=pos["decision"]["category"],
                        pnl=body["net_pnl"],
                        hold=body["actual_hold"],
                        matched=matched,
                        excess=body["net_pnl"] - matched
                        if matched is not None
                        else None,
                    )
                    closed.append(item)
                    body.update(item)
            rt.log(db, slot, PROFILE, kind, body)

        retired = p["retired"]
        advance(p, day, at, quotes, events, emit)
        if live and active and not fresh(quotes.get(active["ticker"]), at):
            emit(
                "observation_gap",
                dict(
                    ticker=active["ticker"],
                    decision=active.get("decision", active),
                    reason="missing or stale regular quote",
                    issues=issues,
                ),
            )
        if (
            live
            and event.get("slot") == slot
            and event.get("fresh_symbols", 0) > 0
            and str(day) not in p["sessions"]
        ):
            p["sessions"].append(str(day))
        recent = closed and p["exits"] != rt.get(db, "portfolio", {}).get("exits", [])
        bounds = rt.get(db, "bounds", dict(lower_excess=None, upper_expectancy=None))
        if recent:
            valid = [v["excess"] for v in closed if v["excess"] is not None]
            bounds = dict(
                lower_excess=bound(valid, True),
                upper_expectancy=bound(p["exits"], False),
            )
            rt.put(db, "bounds", bounds)
        p["retired"] = bool(
            retired
            or p["drawdown"] >= 0.25
            or (
                len(p["sessions"]) >= 126
                and len(closed) >= 30
                and bounds["upper_expectancy"] is not None
                and bounds["upper_expectancy"] < 0
            )
        )
        if not live and not p["retired"] and not p["position"] and not p["pending"]:
            chosen = choose(
                broad or current_broad(home, event.get("broad_slot")), events, day
            )
            due = str(rt.next_session(day))
            if chosen and p["settles"] <= due:
                strength, s, e = chosen
                d = dict(
                    symbol=s,
                    ticker=s,
                    category="earnings release",
                    rule="earnings",
                    hold=5,
                    instrument="ordinary",
                    multiplier=1,
                    forecast=None,
                    valid_day=due,
                    sealed=at.isoformat(),
                    public_evidence=e,
                    rank=strength,
                    signal_id="/".join([PROFILE, str(day), s, e["accepted"]]),
                )
                p["pending"] = d
                emit("decision", dict(decision=d))
        rt.put(db, "portfolio", p)
        rt.put(db, "closed", closed)
        summary = stats(p)
        gaps = sum(z["matched"] is None for z in closed)
        ledger_net = sum(p["exits"])
        cash_reconciled = (
            abs(
                p["cash"]
                + (
                    p["position"]["stake"] + p["position"]["cost"]
                    if p["position"]
                    else 0
                )
                - 290
                - ledger_net
            )
            < 1e-6
        )
        out = dict(
            status="observed_regular" if live else "postmarket_registered",
            slot=slot,
            profile=PROFILE,
            observed_at=at.isoformat(),
            **summary,
            issues=issues,
            bounds=bounds,
            average_hold=statistics.mean(z["hold"] for z in closed) if closed else None,
            calibration="fixed rule without probability forecasts",
            closed_attribution=closed,
            benchmark_gaps=gaps,
            reconciled=cash_reconciled,
            review_eligible=bool(
                len(p["sessions"]) >= 60
                and len(closed) >= 20
                and not p["retired"]
                and summary["pnl"] > 0
                and not gaps
                and cash_reconciled
                and (bounds["lower_excess"] or 0) > 0
            ),
        )
        registered = rt.get(db, "registered_at", None) or at.isoformat()
        rt.put(db, "registered_at", registered)
        out["cadence"] = cadence(home, at, rt.moment(registered))
        out["standings"] = standings(home, event, summary, closed)
        db.execute(
            "INSERT INTO records VALUES(?,?)", (slot, json.dumps(out, allow_nan=False))
        )
        return out


def run(home, clock, event, broad=None):
    try:
        return observe(home, clock, event, broad)
    except Exception as exc:
        return dict(status="earnings_observer_failed", error_class=type(exc).__name__)
