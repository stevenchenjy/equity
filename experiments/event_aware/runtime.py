"""Deterministic event research in the existing publisher. Broker access is read-only."""

import hashlib
import json
import sqlite3
import statistics
from contextlib import closing
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from .classifier import HERE, classify, moment, number, scores
from .instruments import routes
from .portfolio import initial, advance, stats, regular, fresh, at_exit, fill_cost
from .news import refresh
from experiments.market_wide.runtime import (
    NY,
    session,
    previous,
    snapshots,
    CodexMCP,
    Reader,
    rows,
    get,
    put,
    log,
)
from experiments.phase_vi.execution.calendar_clock import EARLY
from experiments.investment_intelligence.resolution.cases import lead

FILES = (
    "registry.json",
    "model.json",
    "classifier.py",
    "evidence.json",
    "instruments.py",
    "news.py",
    "runtime.py",
    "portfolio.py",
    "alternatives.py",
)
HOLDS = {
    "relative_volume": 3,
    "gap_continue": 3,
    "gap_reverse": 3,
    "earnings": 5,
    "momentum": 10,
    "breakout": 5,
}


SECTOR_FUNDS = {
    "Health Care": "XLV",
    "Technology": "XLK",
    "Consumer Discretionary": "XLY",
    "Energy": "XLE",
    "Industrials": "XLI",
    "Finance": "XLF",
    "Financials": "XLF",
    "Utilities": "XLU",
    "Telecommunications": "XLC",
    "Real Estate": "XLRE",
    "Consumer Staples": "XLP",
    "Basic Materials": "XLB",
}


def load(name):
    return json.loads((HERE / name).read_text())


def setup(db):
    db.executescript("""
    CREATE TABLE IF NOT EXISTS state(key TEXT PRIMARY KEY,payload TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS ledger(id INTEGER PRIMARY KEY,slot TEXT NOT NULL,profile TEXT NOT NULL,event TEXT NOT NULL,body TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS records(slot TEXT PRIMARY KEY,body TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS registrations(version TEXT PRIMARY KEY,hash TEXT NOT NULL);
    """)
    reg = load("registry.json")
    fingerprint = hashlib.sha256(
        b"".join((HERE / f).read_bytes() for f in FILES)
    ).hexdigest()
    db.execute(
        "INSERT OR IGNORE INTO registrations VALUES(?,?)", (reg["version"], fingerprint)
    )
    if (
        db.execute(
            "SELECT hash FROM registrations WHERE version=?", (reg["version"],)
        ).fetchone()[0]
        != fingerprint
    ):
        raise ValueError("registered configuration changed")
    return reg


def fast_window(at):
    local = at.astimezone(NY)
    return (
        regular(at)
        and local.minute // 10 in (1, 2, 4, 5)
        and not (local.hour in (12, 15) and 46 <= local.minute < 50)
    )


def next_session(d):
    d += timedelta(days=1)
    while not session(d):
        d += timedelta(days=1)
    return d


def shortlist_quotes(names, capacity_names, book_names):
    if not names:
        return {}, {}, {}
    issues = {}
    quotes = {}
    caps = {}
    with CodexMCP() as conn:
        rd = Reader(conn, provenance="authenticated_mcp")
        raw, hashes, calls = snapshots(rd, sorted(names), issues)
        for s, (r, received, ts) in raw.items():
            p = number(r, "last_price")
            old = number(r, "prev_close_price")
            op = number(r, "open_price")
            if r.get("option_valid"):
                p = p or number(r, "ask_price")
                old = old or p
                op = op or p
            if min(old, p, op) <= 0:
                continue
            quotes[s] = dict(
                symbol=s,
                asof=datetime.fromtimestamp(ts, UTC).isoformat(),
                received_at=received.isoformat(),
                bid=number(r, "bid_price"),
                ask=number(r, "ask_price"),
                bid_size=number(r, "bid_vol"),
                ask_size=number(r, "ask_vol"),
                price=p,
                open=op,
                move=p / old - 1,
                gap=op / old - 1,
                volume=number(r, "volume"),
                data_date=r.get("data_date"),
                tradable=not r.get("suspension")
                and str(r.get("sec_status", "NORMAL")).upper()
                in ("NORMAL", "1", "0", ""),
                option=r.get("option_valid", False),
                multiplier=number(r, "option_contract_multiplier"),
                contract_size=number(r, "option_contract_size"),
            )
        from experiments.investment_intelligence.instruments.market import book

        for s in sorted(book_names & quotes.keys()):
            try:
                b = book(rd, s)
                quotes[s].update(b, received_at=b["available_at"])
            except Exception as exc:
                issues[s + "/book"] = getattr(exc, "code", type(exc).__name__)
        if capacity_names:
            try:
                accounts = rows(
                    rd.read("account_authorized_trd_accs", {})["data"],
                    "account_authorized_trd_accs",
                )
                if len(accounts) == 1:
                    for s in sorted(capacity_names & quotes.keys()):
                        if quotes[s]["ask"] <= 0:
                            continue
                        try:
                            resp = rd.read(
                                "account_trading_info",
                                dict(
                                    acc_id=str(
                                        accounts[0].get("acc_id")
                                        or accounts[0]["account_id"]
                                    ),
                                    code="US." + s,
                                    order_type="LIMIT",
                                    price=str(quotes[s]["ask"]),
                                ),
                            )
                            v = resp["data"]
                            if "max_cash_buy" not in v:
                                continue
                            caps[s] = dict(
                                cash_quantity_at_sampled_price=number(
                                    v, "max_cash_buy"
                                ),
                                cash_and_margin_quantity=number(
                                    v, "max_cash_and_margin_buy"
                                ),
                                short_quantity=number(v, "max_sell_short"),
                                asof=resp["received_at"],
                            )
                            quotes[s]["capacity"] = caps[s][
                                "cash_quantity_at_sampled_price"
                            ]
                        except Exception as exc:
                            issues[s + "/capacity"] = getattr(
                                exc, "code", type(exc).__name__
                            )
            except Exception as exc:
                issues["capacity"] = getattr(exc, "code", type(exc).__name__)
    return quotes, caps, dict(snapshot_calls=calls, hashes=hashes, issues=issues)


def merge_depth(base, extra):
    result = dict(base)
    for group, fields in [
        ("instruments", ("assets", "options", "margins", "issues")),
        ("listed_stock_products", ("candidates", "quotes")),
    ]:
        block = dict(base.get(group, {}))
        for field in fields:
            block[field] = {
                **extra.get(group, {}).get(field, {}),
                **block.get(field, {}),
            }
        result[group] = block
    return result


def rank(queue, events, model):
    best = {}
    for q in sorted(queue, key=lambda x: x["symbol"]):
        s = q["symbol"]
        c = events[s]["category"]
        rvol = number(q, "rvol")
        move = number(q, "move")
        gap = number(q, "gap")
        strengths = dict(
            relative_volume=rvol if rvol > 2 and move > 0 else 0,
            gap_continue=gap if gap > 0.02 and q["price"] > q["open"] else 0,
            gap_reverse=-gap if gap < -0.02 and q["price"] > q["open"] else 0,
            earnings=move * rvol
            if any(
                f["kind"] in ("earnings_release", "earnings_surprise")
                for f in events[s]["confirmed"]
            )
            and rvol > 1
            and move > 0
            else 0,
            momentum=number(q, "momentum"),
            breakout=number(q, "breakout"),
        )
        for r, z in strengths.items():
            if z > 0 and (r not in best or z > best[r][0]):
                best[r] = (z, s)
    candidates = []
    for rule, (_, s) in sorted(best.items()):
        for h in sorted({1, HOLDS[rule]}):
            c = events[s]["category"]
            f = scores(model, rule, h, c)
            candidates.append(dict(symbol=s, category=c, rule=rule, hold=h, forecast=f))

    def choose(metric):
        ranked = [
            (c["forecast"][metric], c["rule"], c["symbol"], -c["hold"], i)
            for i, c in enumerate(candidates)
            if c["forecast"] and c["forecast"][metric] > 0
        ]
        return candidates[max(ranked)[-1]] if ranked else None

    rank_control = next(
        (c for c in candidates if c["rule"] == "relative_volume" and c["hold"] == 1),
        None,
    )
    chosen = choose("cautious_score")
    return candidates, dict(
        volume_one=rank_control,
        conditional_mean=choose("ordinary_score"),
        conditional_uncertainty=chosen,
        conditional_instrument=chosen,
    )


def history(home, day):
    path = home / "market-wide/research.sqlite3"
    if not path.is_file():
        return {}
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        h = get(db, "history", {})
    if h.get("day") == str(previous(day)):
        return h
    seed = home / "market-wide/seed.json"
    if seed.is_file():
        h = json.loads(seed.read_bytes())
        if h.get("day") == str(previous(day)):
            return h
    return {}


def historical_features(queue, hist):
    for q in queue:
        h = hist.get("symbols", {}).get(q["symbol"], {})
        prices = h.get("prices", [])
        vols = h.get("volumes", [])
        if (
            len(prices) != 20
            or not vols
            or abs(prices[-1] / (q["price"] / (1 + q["move"])) - 1) >= 0.025
        ):
            continue
        q["momentum"] = q["price"] / prices[-10] - 1
        q["breakout"] = q["price"] / max(prices) - 1
        q["rvol"] = q["volume"] / statistics.median(vols)
        rr = h.get("returns", [])
        if len(rr) >= 9:
            q["acceleration"] = (sum(rr[-4:]) + q["move"] - sum(rr[-9:-4])) / 5


def attribution(db):
    out = {}
    total = 0
    for profile, body in db.execute(
        "SELECT profile,body FROM ledger WHERE event='exit' ORDER BY id"
    ):
        r = json.loads(body)
        p = r["position"]
        d = p["decision"]
        gain = r["net_pnl"]
        f = d["forecast"]
        total += 1
        for dim, key in dict(
            strategy=d["rule"],
            catalyst=d["category"],
            stock=d["symbol"],
            instrument=d["instrument"],
            holding_sessions=str(d["hold"]),
            confidence="unscored"
            if not f
            else ("one_SE" if f["cautious_score"] > 0 else "mean_only"),
        ).items():
            v = out.setdefault(
                "/".join([profile, dim, key]),
                dict(
                    trades=0,
                    wins=0,
                    pnl=0.0,
                    profits=0.0,
                    losses=0.0,
                    costs=0.0,
                    forecast_error_sum=0.0,
                    forecasts=0,
                ),
            )
            v["trades"] += 1
            v["wins"] += gain > 0
            v["pnl"] += gain
            v["profits"] += max(0, gain)
            v["losses"] += max(0, -gain)
            v["costs"] += p["cost"] + r["cost"]
            if f:
                v["forecasts"] += 1
                v["forecast_error_sum"] += gain / p["stake"] - f["shrunk"]
    for v in out.values():
        v.update(
            win_rate=v["wins"] / v["trades"],
            expectancy=v["pnl"] / v["trades"],
            profit_factor=v["profits"] / v["losses"] if v["losses"] else None,
            mean_forecast_error=v["forecast_error_sum"] / v["forecasts"]
            if v["forecasts"]
            else None,
        )
    return out


def revisit(db, slot, at, day, quotes, profiles, watch):
    for key, obj in list(watch.items()):
        q = quotes.get(obj["symbol"])
        target = date.fromisoformat(obj["due"])
        for _ in range(obj["hold"] - 1):
            target = next_session(target)
        if day > target or (
            day > date.fromisoformat(obj["due"]) and "entry" not in obj
        ):
            log(
                db,
                slot,
                obj["profile"],
                "unpriced_counterfactual",
                dict(**obj, reason="eligible quote missing at registered horizon"),
            )
            del watch[key]
            continue
        if not fresh(q, at) or not q.get("venue"):
            continue
        if "entry" not in obj:
            if str(day) > obj["due"]:
                log(db, slot, obj["profile"], "unpriced_counterfactual", obj)
                del watch[key]
                continue
            if str(day) != obj["due"] or moment(q["asof"]) <= moment(obj["sealed"]):
                continue
            qty = min(int(290 / (q["ask"] * 1.001 + 0.000003)), int(q["ask_size"]))
            if not qty:
                continue
            obj.update(
                entry=q["ask"],
                entry_asof=q["asof"],
                qty=qty,
                cost=fill_cost(q, qty, 1, False),
            )
        if (
            at_exit(day, date.fromisoformat(obj["due"]), obj["hold"], at)
            and moment(q["asof"]) > moment(obj["entry_asof"])
            and q["bid_size"] >= obj["qty"]
        ):
            gain = (
                obj["qty"] * (q["bid"] - obj["entry"])
                - obj["cost"]
                - fill_cost(q, obj["qty"], 1, True)
            )
            p = profiles[obj["profile"]]
            if gain > 0:
                p["missed_gains"] += 1
                p["missed_dollars"] += gain
            if gain < 0:
                p["avoided_losses"] += 1
                p["avoided_dollars"] -= gain
            log(
                db,
                slot,
                obj["profile"],
                "counterfactual",
                dict(**obj, pnl=gain, exit_quote=q),
            )
            del watch[key]


def run(home, clock, record=None, prior_history=None):
    from .alternatives import options_for, paired

    now = clock()
    local = now.astimezone(NY)
    day = local.date()
    live = regular(now)
    root = Path(home) / "event-aware"
    root.mkdir(exist_ok=True, parents=True)
    slot = (
        (str(day) + "/" + local.strftime("%H") + str(local.minute // 10))
        if live
        else str(day) + "/close"
    )
    with closing(sqlite3.connect(root / "research.sqlite3", timeout=8)) as db, db:
        spec = setup(db)
        cached = db.execute("SELECT body FROM records WHERE slot=?", (slot,)).fetchone()
        if cached:
            return json.loads(cached[0])
        if (
            record
            and record.get("status") == "completed"
            and record.get("slot", "").startswith(str(day))
        ):
            put(db, "broad", record)
        broad = get(db, "broad", {})
        if (
            not broad
            or not session(day)
            or (
                not live
                and (
                    local.hour < (13 if str(day) in EARLY else 16)
                    or broad.get("slot") != str(day) + "/close"
                )
            )
        ):
            return dict(status="awaiting_current_broad_screen", profiles={})
        stale_broad = broad["slot"].split("/")[0] not in {str(day), str(previous(day))}
        queue = [] if stale_broad else [dict(q) for q in broad["shortlist"]]
        syms = {q["symbol"] for q in queue}
        deep = broad.get("deep", {})
        ps = get(db, "profiles", {k: initial() for k in spec["profiles"]})
        watch = get(db, "counter", {})
        pairs = get(db, "pairs", {})
        facts = get(db, "facts", load("evidence.json"))
        seen = get(db, "filings", {})
        monitored = {p["pending"]["symbol"] for p in ps.values() if p["pending"]} | {
            p["position"]["decision"]["symbol"] for p in ps.values() if p["position"]
        }
        candidates = sorted(syms)
        offset = get(db, "news_offset", 0)
        window = (candidates + candidates)[offset : offset + 2]
        focus = list(
            dict.fromkeys(
                [
                    *(broad.get("top_relative_volume") or [])[:2],
                    *sorted(monitored),
                    *window,
                ]
            )
        )
        err = refresh(
            focus, now, deep.get("filings", {}) if record else {}, seen, facts
        )
        put(db, "news_offset", (offset + 2) % max(1, len(candidates)))
        put(db, "facts", facts)
        put(db, "filings", seen)
        quotes = {q["symbol"]: q for q in queue}
        caps = {}
        telemetry = {}
        hist = prior_history or history(Path(home), day)
        historical_features(queue, hist)
        preliminary = {
            q["symbol"]: classify(q, facts.get(q["symbol"], []), now) for q in queue
        }
        preliminary_choices = rank(queue, preliminary, load("model.json"))[1]
        extra = get(db, "depth", {})
        if extra.get("day") != str(day):
            extra = {"day": str(day), "symbols": {}}
        requested = list(
            dict.fromkeys(c["symbol"] for c in preliminary_choices.values() if c)
        )
        unobserved = [
            s
            for s in requested
            if s not in deep.get("instruments", {}).get("options", {})
            and s not in extra["symbols"]
        ]
        if unobserved:
            from experiments.market_wide.depth import review

            try:
                with CodexMCP() as conn:
                    result = review(conn, unobserved[:2], now)
                for s in unobserved[:2]:
                    if s in result.get("instruments", {}).get("assets", {}):
                        extra["symbols"][s] = True
                extra["result"] = merge_depth(result, extra.get("result", {}))
                put(db, "depth", extra)
            except Exception as exc:
                err["instrument_review"] = getattr(exc, "code", type(exc).__name__)
        deep = merge_depth(deep, extra.get("result", {}))
        alternatives = options_for(deep, day)
        ids = {
            v["ticker"] for s, vals in alternatives.items() if s in syms for v in vals
        }
        held = {
            p[k]["ticker"] for p in ps.values() for k in ("pending", "position") if p[k]
        }
        needed = (
            syms
            | {
                SECTOR_FUNDS[q["sector"]]
                for q in queue
                if q.get("sector") in SECTOR_FUNDS
            }
            | held
            | monitored
            | {v["symbol"] for v in watch.values()}
            | ids
            | {n for v in pairs.values() for n in (v["ticker"], v["symbol"])}
        )
        if not live and requested:
            optids = {
                leg["code"]
                for s, o in deep.get("instruments", {}).get("options", {}).items()
                if s in requested
                for leg in o.get("legs", {}).values()
                if leg.get("code")
            }
            probe = set(requested) | optids
            try:
                _, caps, telemetry = shortlist_quotes(probe, probe, set())
            except Exception as exc:
                err["after_close_capacity"] = getattr(exc, "code", type(exc).__name__)
        if live:
            # Recheck decision, venue sizes and contract-level capacity after the public filing reads.
            quotes, caps, telemetry = shortlist_quotes(
                needed,
                (ids | held | syms),
                held
                | ids
                | {v["symbol"] for v in pairs.values()}
                | {v["symbol"] for v in watch.values()},
            )
            queue = [
                dict(q) | quotes[q["symbol"]]
                for q in queue
                if q["symbol"] in quotes
                and quotes[q["symbol"]].get("data_date") == str(day)
            ]

        at = clock()
        if live and (not regular(at) or at.astimezone(NY).date() != day):
            return dict(status="crossed_regular_close", profiles={})
        if live:
            queue = [q for q in queue if fresh(q, at)]
        historical_features(queue, hist)
        if live:
            for q in queue:
                sector_quote = quotes.get(SECTOR_FUNDS.get(q.get("sector")))
                if fresh(sector_quote, at):
                    q.update(
                        sector_move=sector_quote["move"],
                        sector_source=sector_quote["symbol"],
                        sector_asof=sector_quote["asof"],
                    )
        ev = {q["symbol"]: classify(q, facts.get(q["symbol"], []), at) for q in queue}
        for s in (monitored | held) - ev.keys():
            ev[s] = classify({}, facts.get(s, []), at)
        cs, picks = rank(queue, ev, load("model.json"))
        qmap = {q["symbol"]: q for q in queue}
        for c in cs:
            s = c["symbol"]
            c["routes"] = routes(
                qmap[s],
                ev[s],
                c["forecast"],
                c["hold"],
                deep,
                caps.get(s, {}),
                instrument_caps=caps,
            )
        due = str(day if live else next_session(day))
        portfolio_stats = {}
        for k, p in ps.items():

            def emit(kind, payload):
                log(db, slot, k, kind, payload)
                if kind == "reject_entry":
                    d = payload["decision"]
                    ident = "/".join(
                        [
                            d["sealed"][:10],
                            k,
                            d["rule"],
                            d["symbol"],
                            str(d["hold"]),
                            "entry",
                        ]
                    )
                    watch.setdefault(
                        ident,
                        dict(
                            profile=k,
                            symbol=d["symbol"],
                            rule=d["rule"],
                            hold=d["hold"],
                            due=d["valid_day"],
                            sealed=at.isoformat(),
                            reason=payload["reason"],
                        ),
                    )

            if stale_broad and p["pending"]:
                emit("cancel", dict(decision=p["pending"], reason="broad screen stale"))
                p["pending"] = None
            pending = p["pending"]
            if pending and k != "volume_one" and pending["symbol"] in ev:
                signature = sorted(
                    {
                        (f["kind"], f["source"], f["accepted"])
                        for f in ev[pending["symbol"]]["confirmed"]
                    }
                )
                if pending.get("public_evidence") != [list(t) for t in signature]:
                    emit(
                        "cancel",
                        dict(
                            decision=pending, reason="material public evidence changed"
                        ),
                    )
                    p["pending"] = None
            advance(p, day, at, quotes, ev, emit)
        revisit(db, slot, at, day, quotes, ps, watch)
        prior = get(db, "decision_keys", {})
        selection = paired(
            db,
            slot,
            at,
            day,
            quotes,
            alternatives,
            pairs,
            picks["conditional_uncertainty"],
            due,
        )
        for k, p in ps.items():
            chosen = picks[k]
            for c in cs:
                s = c["symbol"]
                ident = "/".join([str(day), k, c["rule"], s, str(c["hold"])])
                blocked = (
                    p["position"]
                    or p["pending"]
                    or p["retired"]
                    or p["drawdown"] >= 0.25
                    or p["settles"] > due
                )
                if (
                    prior.get(ident) == "selected"
                    or prior.get(ident) == "rejected:" + c["category"]
                    and (chosen is not c or blocked)
                ):
                    continue
                if chosen is c and not blocked:
                    ticker, mult, kind = (
                        selection
                        if k == "conditional_instrument" and selection
                        else (s, 1, "ordinary")
                    )
                    p["pending"] = dict(
                        **{x: y for x, y in c.items() if x != "routes"},
                        public_evidence=[
                            list(t)
                            for t in sorted(
                                {
                                    (f["kind"], f["source"], f["accepted"])
                                    for f in ev[s]["confirmed"]
                                }
                            )
                        ],
                        ticker=ticker,
                        multiplier=mult,
                        instrument=kind,
                        sealed=at.isoformat(),
                        valid_day=due,
                    )
                    log(
                        db,
                        slot,
                        k,
                        "decision",
                        dict(decision=p["pending"], routes=c["routes"]),
                    )
                    prior[ident] = "selected"
                    if ident in watch and "entry" not in watch[ident]:
                        watch.pop(ident)
                elif chosen is not c or blocked:
                    reason = (
                        "portfolio unavailable" if blocked else "rank or confidence"
                    )
                    watch.setdefault(
                        ident,
                        dict(
                            profile=k,
                            symbol=s,
                            rule=c["rule"],
                            hold=c["hold"],
                            due=due,
                            sealed=at.isoformat(),
                            reason=reason,
                        ),
                    )
                    log(db, slot, k, "rejection", dict(candidate=c, reason=reason))
                    # A new catalyst may make a previously rejected candidate eligible later today.
                    prior[ident] = "rejected:" + c["category"]
            portfolio_stats[k] = stats(p)
        leads = {}
        for s, e in ev.items():
            for f in e["confirmed"]:
                if (at - moment(f["accepted"])).days > 7:
                    continue
                identity = f.get("accession") or f["source"]
                msg = (
                    s
                    + " "
                    + f["kind"].replace("_", " ")
                    + " disclosed "
                    + f["accepted"]
                    + ". "
                    + f["source"]
                )
                item = lead(
                    "material_filing",
                    s,
                    identity,
                    msg,
                    source=f["source"],
                    evidence=msg,
                )
                leads[item["evidence_key"]] = item
        put(
            db,
            "decision_keys",
            {k: v for k, v in prior.items() if k.startswith(str(day))},
        )
        put(db, "profiles", ps)
        put(db, "counter", watch)
        put(db, "pairs", pairs)
        report = dict(
            status="position_monitor_only_stale_broad"
            if stale_broad
            else "observed_regular"
            if live and queue
            else "no_fresh_shortlist"
            if live
            else "postmarket_registered",
            slot=slot,
            observed_at=at.isoformat(),
            broad_slot=broad["slot"],
            fresh_symbols=len(queue) if live else 0,
            profiles=portfolio_stats,
            events=ev,
            material_filings=list(leads.values()),
            source_errors=err,
            telemetry=telemetry,
            open_counterfactuals=len(watch),
            attribution=attribution(db),
            registered_hash=db.execute("SELECT hash FROM registrations").fetchone()[0],
        )
        db.execute(
            "INSERT INTO records VALUES(?,?)",
            (slot, json.dumps(report, allow_nan=False)),
        )
        return report
