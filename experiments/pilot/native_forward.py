"""The separately funded native DAY-limit experiment. It has no broker write interface."""

from collections import defaultdict
from contextlib import closing
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D, ROUND_DOWN
from hashlib import sha256
import gzip
import json
import os
from pathlib import Path
import sqlite3
from statistics import covariance, variance

from experiments.investment_intelligence.research import live_source, registry
from experiments.phase_vi.execution.calendar_clock import (
    regular,
    session,
    settlement_date,
)
from experiments.phase_vi.shadow import market
from experiments.phase_vi.shadow.common import (
    HOME as SHADOW,
    NY,
    close,
    next_session,
    previous_session,
    stamp,
)
from experiments.phase_vi_hardening.reporting import custody
from . import execution, readiness

RULE = "native-cash-limit-rth"
REGISTERED = stamp("2026-12-02T21:41:14-05:00")  # actual specification commit time
PROTOCOL = "c7c804b79e515293e17e38ab1a99069d6b4cd7c7367a34fa5d2d97fe1c36fa83"
LIMIT = D("100")
ZERO = D("0")
MAX_CALLBACK_GAP = timedelta(minutes=5)


def store(home):
    if (
        sha256(
            Path(__file__).with_name("native_forward_protocol.json").read_bytes()
        ).hexdigest()
        != PROTOCOL
    ):
        raise ValueError("native pilot specification changed")
    path = home / "native-forward.sqlite3"
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    os.close(fd)
    custody.regular(path, private=True)
    db = sqlite3.connect(path, timeout=30)
    db.executescript("""
      CREATE TABLE IF NOT EXISTS events(id TEXT PRIMARY KEY, kind TEXT NOT NULL, at TEXT NOT NULL, body TEXT NOT NULL);
      CREATE INDEX IF NOT EXISTS event_kind_at ON events(kind,at);
      CREATE TRIGGER IF NOT EXISTS forward_no_update BEFORE UPDATE ON events BEGIN SELECT RAISE(ABORT,'immutable'); END;
      CREATE TRIGGER IF NOT EXISTS forward_no_delete BEFORE DELETE ON events BEGIN SELECT RAISE(ABORT,'immutable'); END;
    """)
    return db


def record(db, key, kind, at, body):
    db.execute(
        "INSERT INTO events VALUES(?,?,?,?)",
        (key, kind, stamp(at).isoformat(), execution.encode(body)),
    )


def facts(db, kind):
    return [
        json.loads(raw)
        for (raw,) in db.execute(
            "SELECT body FROM events WHERE kind=? ORDER BY rowid", (kind,)
        )
    ]


def nav_cap(account):
    return min(D(250), D(str(account["nav"])) * D(".05")).quantize(
        D(".01"), rounding=ROUND_DOWN
    )


def balances(initial, fills, day):
    cash, reserved = D(initial), ZERO
    units = defaultdict(int)
    for f in fills:
        qty, px, fee = f["quantity"], D(f["limit_price"]), D(f["fee"])
        if qty <= 0 or px <= 0 or fee < 0:
            raise ValueError("invalid simulated fill economic terms")
        if f["side"] == "buy":
            cash -= qty * px + fee
            units[f["symbol"]] += qty
        elif f["side"] == "sell":
            amount = qty * px - fee
            cash += amount
            if f["settles"] > day:
                reserved += amount
            units[f["symbol"]] -= qty
        else:
            raise ValueError("unknown simulated side")
        if units[f["symbol"]] < 0 or cash < 0:
            raise ValueError("simulated journal overdraft")
    return cash, cash - reserved, {s: q for s, q in units.items() if q}


def real_marks(home, symbols, day, now):
    """Reuse the existing shadow collector's hashed archived bars when present."""
    from experiments.phase_vi_hardening.reporting.evidence import evidence
    from experiments.phase_vi.shadow.market import fetch_market

    ev = evidence(SHADOW, now)
    saved = next(
        (
            p["body"]["market"]
            for p in ev["trail"]["input"]
            if p["body"]["phase"] == "close" and p["day"] == str(day)
        ),
        {},
    )
    values = {}
    for sym in symbols & saved.keys():
        key = saved[sym]["sha256"]
        payload = gzip.decompress(
            custody.read(SHADOW / "public_sources" / (key + ".json.gz"))
        )
        if sha256(payload).hexdigest() != key:
            raise ValueError("public bar receipt digest differs")
        values[sym] = market.facts(payload, sym, day, saved[sym]["available_at"])
    missing = symbols - values.keys()
    if missing:
        rows, errors = fetch_market(home, missing, day)
        if errors:
            raise ValueError("public close unavailable")
        values.update(rows)
    return values


def session_coverage(db, day, received):
    """Check both session edges and every gap between actual owner-verified polls."""
    if not session(day):
        return dict(status="non_trading_day", complete=False, observations=0)
    end = close(day)
    start = end.replace(hour=9, minute=30)
    next_open = close(next_session(day)).replace(hour=9, minute=30)
    bounds = (stamp(start).isoformat(), stamp(end).isoformat())
    # Older stores may have one visit for a day. Its actual time is still evidence.
    visits = [
        stamp(v)
        for (v,) in db.execute(
            "SELECT at FROM events WHERE kind='visit' AND at>=? AND at<? ORDER BY at",
            bounds,
        )
    ]
    faults = db.execute(
        "SELECT count(*) FROM events WHERE kind='gap' AND at>=? AND at<?", bounds
    ).fetchone()[0]
    times = [start, *visits, end]
    gap = max(b - a for a, b in zip(times, times[1:]))
    complete = bool(
        visits and not faults and gap <= MAX_CALLBACK_GAP and received < next_open
    )
    return dict(
        complete=complete,
        status="complete" if complete else "incomplete",
        observations=len(visits),
        gap_seconds=gap.total_seconds(),
        permitted_gap_seconds=MAX_CALLBACK_GAP.total_seconds(),
        first=visits[0].isoformat() if visits else None,
        last=visits[-1].isoformat() if visits else None,
        observed_failures=faults,
        close_sealed_before_next_open=received < next_open,
    )


def close_day(db, home, day, now, initial, loader, clock):
    """Seal the close before observing any next-session entry."""
    val = facts(db, "valuation")
    prior = val[-1] if val else initial
    fills = [f for f in facts(db, "fill") if f["day"] <= str(day)]
    cash, _, owned = balances(initial["capital"], fills, str(day))
    touched = {f["symbol"] for f in fills if f["day"] == str(day)}
    symbols = {"SPY", *owned, *touched}
    market_rows = loader(home, symbols, day, now)
    received = stamp(clock())
    if received < now:
        raise ValueError("paper valuation clock moved backward")
    if set(market_rows) != symbols:
        raise ValueError("closing price coverage incomplete")
    for sym, r in market_rows.items():
        if (
            r["symbol"] != sym
            or r["session"] != str(day)
            or stamp(r["mark_asof"]) != close(day)
            or not close(day) <= stamp(r["available_at"]) <= received
            or not readiness.number(r["mark"])
            or r["mark"] <= 0
        ):
            raise ValueError("wrong close identity or price")
        if sym in (owned.keys() | touched) and r["actions"]:
            raise ValueError(
                "corporate action requires settled entitlement reconciliation"
            )
    valuations = {s: D(str(market_rows[s]["mark"])) * q for s, q in owned.items()}
    nav = cash + sum(valuations.values())
    if nav <= 0:
        raise ValueError("nonpositive prospective NAV")
    bench = D(str(prior["benchmark_nav"])) * (
        1 + D(str(prior["beta"])) * D(str(market_rows["SPY"]["daily_return"]))
    )
    next_beta = ZERO
    if owned:
        panel = market.return_panel(market_rows)
        last = day
        days = [str(last)]
        for _ in range(59):
            last = previous_session(last)
            days.append(str(last))
        spy = [panel.get(d, {}).get("SPY") for d in days]
        if any(not readiness.number(v) for v in spy) or not variance(spy):
            raise ValueError("incomplete market beta window")
        for sym, v in valuations.items():
            returns = [panel.get(d, {}).get(sym) for d in days]
            if any(not readiness.number(x) for x in returns):
                raise ValueError("incomplete issuer beta window")
            next_beta += v / nav * D(str(covariance(returns, spy) / variance(spy)))
    coverage = session_coverage(db, day, received)
    result = dict(
        day=str(day),
        nav=float(nav),
        benchmark_nav=float(bench),
        beta=float(next_beta),
        timely=coverage["complete"],
        coverage=coverage,
        risk_failure=False,
        public_receipts={s: r["sha256"] for s, r in market_rows.items()},
        closing_marks={s: market_rows[s]["mark"] for s in owned},
        cash=str(cash),
        quantities=owned,
    )
    result["sealed_at"] = received.isoformat()
    record(db, "close/" + str(day), "valuation", received, result)


def candidate_rows(packet, now):
    if (
        not packet
        or not 0 <= (now - stamp(packet["sealed_at"])).total_seconds() <= 35 * 60
    ):
        return []
    result = []
    for c in packet["research"]["opportunities"]:
        t = c.get("native_terms") or {}
        side = t.get("side")
        if (
            side not in ("buy", "sell")
            or t.get("time_in_force") != "DAY"
            or t.get("order_type") != "limit"
        ):
            continue
        if not c.get(
            "eligible_for_simulated_entry"
            if side == "buy"
            else "eligible_for_simulated_reduction"
        ):
            continue
        if c["symbol"] != t["symbol"] or not (
            stamp(t["starts_at"])
            <= now
            < stamp(t["expires_at"])
            == close(now.astimezone(NY).date())
        ):
            continue
        receipts = [
            stamp(r["available_at"])
            for r in c.get("citations", [])
            if r.get("title") == "Sealed native capital decision"
        ]
        if (
            not receipts
            or min(receipts) <= REGISTERED
            or max(receipts) > stamp(packet["sealed_at"])
        ):
            continue
        result.append(c)
    return sorted(result, key=lambda c: c["native_terms"]["instruction_id"])


def confirm_native(case, packet, now, account, *, filter_global_blockers=None):
    """Bind terms to the still-current native generation and the recorded account checks."""
    _, capital, publication = live_source.publication(live_source.RUNTIME, now)
    if not publication or stamp(publication) != stamp(
        packet["research"]["production_publication_at"]
    ):
        return False
    bindings = capital.get("source_bindings")
    if not bindings:
        return False
    for name, digest in bindings.items():
        path = (live_source.RUNTIME / name).resolve()
        if not path.is_relative_to(live_source.RUNTIME.resolve()):
            return False
        if (
            sha256(path.read_bytes()).hexdigest() if path.is_file() else None
        ) != digest:
            return False
    audit, native = registry.audit(now, native_member=capital["_verified_member"])
    c = native.get(case["symbol"], {})
    if (
        audit.get("status") != "verified"
        or c.get("status") != "PROPOSED"
        or c.get("implementation") != case["native_terms"]
    ):
        return False
    blockers = capital.get("global_blockers", [])
    if filter_global_blockers is not None:
        blockers = filter_global_blockers(blockers)
    return conditions(case, packet, account, now, blockers)


def conditions(case, packet, account, now, global_blockers):
    t = case["native_terms"]
    checks = t.get("cancel_conditions") or []
    if (
        "Skip on material adverse evidence or any failed strategy/data/risk gate."
        in checks
    ):
        note = next(
            (
                n
                for n in packet.get("resolution", {}).get("cases", [])
                if (n["symbol"], n["case_family"], n["horizon"])
                == (case["symbol"], case["case_family"], case["horizon"])
            ),
            None,
        )
        if (
            global_blockers
            or note is None
            or note.get("new_filing_urls")
            or (
                note.get("research_resolution")
                in ("monitoring_review_required", "new_filing_requires_reassessment")
                or case.get("source_status") == "pending_incorporation"
            )
        ):
            return False
    m = packet.get("portfolio", {}).get("accounts", {}).get("moomoo", {})
    inventory = (
        "Skip if current holdings or order inventory differs, or shares are already reserved."
        in checks
    )
    funds = (
        "Skip if current holdings, complete order inventory or execution funds differ from the recorded inputs."
        in checks
    )
    if inventory or funds:
        if (
            not m.get("complete_positions")
            or not m.get("nav_reconciles")
            or not m.get("as_of")
            or not 0 <= (now - stamp(m["as_of"])).total_seconds() <= 35 * 60
        ):
            return False
        if any(r.get("units") is None for r in m["holdings"]):
            return False
        held = {r["symbol"]: D(str(r["units"])) for r in m["holdings"] if r["units"]}
        live = {s: D(str(q)) for s, q in account["positions"].items() if D(str(q))}
        if held != live:
            return False
        if any(o["status"] not in execution.TERMINAL for o in account["orders"]):
            return False
        if funds:
            settled = account.get("reported_settled_cash")
            if (
                settled is None
                or m.get("settled_cash") is None
                or D(str(settled)) != D(str(m["settled_cash"]))
            ):
                return False
    elif any(
        o["symbol"] == case["symbol"] and o["status"] not in execution.TERMINAL
        for o in account["orders"]
    ):
        return False
    known = {
        "Cancel on altered source.",
        "Skip if current holdings or order inventory differs, or shares are already reserved.",
        "Never duplicate a pending exit; confirm cancellation before replacement.",
        f"This draft expires at {t['expires_at']}.",
        "Expected proceeds are conditional and unsettled; no new purchase is funded by an assumed sale.",
        "Skip if current holdings, complete order inventory or execution funds differ from the recorded inputs.",
        "Skip if the current executable quote or estimated all-in cost exceeds the limit/budget; no chasing.",
        "Skip on material adverse evidence or any failed strategy/data/risk gate.",
        f"Do not use after {t['expires_at']}; DAY expiry never renews this draft.",
        "Entry requires a live quote/spread/market-status check by the owner; no real-time evidence is claimed.",
    }
    return (
        bool(checks)
        and all(text in known for text in checks)
        and t.get("sizing_basis")
        == "original_units_cap_and_independent_shadow_cash_or_owned_units"
    )


def assess(db, initial, market_ok, source_ok):
    vals = facts(db, "valuation")
    fills = facts(db, "fill")
    rows = ([initial] + vals) if initial else []
    if initial:
        # Reconstruct all scored account snapshots from original decision/fill records.
        for v in vals:
            cash, _, units = balances(
                initial["capital"], [f for f in fills if f["day"] <= v["day"]], v["day"]
            )
            nav = cash + sum(
                D(str(v["closing_marks"][s])) * q for s, q in units.items()
            )
            if (
                abs(nav - D(str(v["nav"]))) > D(".000001")
                or units != v["quantities"]
                or cash != D(v["cash"])
            ):
                raise ValueError("native fill-to-NAV reconciliation disagrees")
    row = readiness.row_result(
        "B",
        RULE,
        rows,
        len(fills),
        {RULE: {"market_executable": market_ok, "simulation_reconciled": True}},
        source_ok,
        True,
        "prior_close_60_session_beta_SPY_cash",
        anchor=initial["day"] if initial else "",
    )
    row.update(
        scope="Native cash-funded regular-session marketable DAY limits",
        book="native",
        fills=len(fills),
        executed_symbols=sorted({f["symbol"] for f in fills}),
        execution_methods=["cash DAY limit"],
        source_registration="c2d15942",
        latest_session_coverage=vals[-1].get("coverage") if vals else None,
        unscored_session_count=sum(not v["timely"] for v in vals),
        last_simulated_fill=fills[-1]["instruction_id"] if fills else None,
    )
    return row


def observe(
    home,
    at,
    packet,
    account,
    quote,
    *,
    clock=lambda: datetime.now(UTC),
    loader=real_marks,
    confirm=confirm_native,
):
    """Observe prospective paper evidence and return bounded native instructions for independent execution checks."""
    home = execution.root_dir(home)
    at = stamp(at)
    day = at.astimezone(NY).date()
    intents = []
    status = "waiting_for_market"
    market_ok = False
    source_ok = True
    with closing(store(home)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        anchors = facts(db, "anchor")
        initial = anchors[0] if anchors else None
        try:
            if at <= REGISTERED:
                raise execution.Blocked("registration_pending")
            if account is None:
                raise execution.Blocked("verified_account_pending")
            execution.account_check(
                account, at, initial["account_id"] if initial else None
            )
            if not initial:
                from experiments.phase_vi.execution.calendar_clock import session

                if not session(day) or at < close(day):
                    raise execution.Blocked(
                        "first_verified_cash_closing_anchor_pending"
                    )
                capital = min(
                    nav_cap(account),
                    D(str(account["settled_cash"])),
                    D(str(account["cash_buying_power"])),
                )
                if capital <= 0:
                    raise execution.Blocked("verified_positive_cash_pending")
                initial = dict(
                    account_id=account["account_id"],
                    day=str(day),
                    capital=str(capital),
                    nav=float(capital),
                    benchmark_nav=float(capital),
                    beta=0.0,
                    timely=True,
                    risk_failure=False,
                )
                record(db, "anchor", "anchor", at, initial)
            completed = facts(db, "valuation")
            last = date.fromisoformat((completed[-1] if completed else initial)["day"])
            from experiments.phase_vi.shadow.common import last_due

            due = last_due(at)
            for _ in range(2):
                if next_session(last) > due:
                    break
                last = next_session(last)
                close_day(db, home, last, at, initial, loader, clock)
            if next_session(last) <= due:
                raise execution.Blocked("closing_evidence_catch_up_pending")
            try:
                _, closing_bell = regular(at)
            except ValueError:
                closing_bell = True
            if closing_bell:
                raise execution.Blocked("outside_regular_market")
            if next_session(last) != day:
                raise execution.Blocked("previous_session_close_pending")
            if (
                not packet
                or not 0 <= (at - stamp(packet["sealed_at"])).total_seconds() <= 35 * 60
            ):
                raise execution.Blocked("current_research_packet_pending")
            minute = at.replace(second=0, microsecond=0).isoformat()
            db.execute(
                "INSERT OR IGNORE INTO events VALUES (?,?,?,?)",
                (
                    "visit/" + minute,
                    "visit",
                    at.isoformat(),
                    execution.encode({"day": str(day)}),
                ),
            )
            status = "no_actionable_native_signal"
            for c in candidate_rows(packet, at):
                t = c["native_terms"]
                symbol = t["symbol"]
                side = t["side"]
                ident = t["instruction_id"]
                if not confirm(c, packet, at, account):
                    continue
                q = quote(symbol)
                observed = stamp(clock())
                bid, ask = execution.validate_quote(q, symbol, observed)
                if (
                    not stamp(packet["sealed_at"])
                    < stamp(q["as_of"])
                    <= observed
                    < stamp(t["expires_at"])
                ):
                    continue
                px = execution.number(t["limit_price"])
                fee = max(D(".01"), execution.number(q["fee_cap_usd"]))
                if not (
                    side == "buy"
                    and ask * D("1.0002") <= px
                    or side == "sell"
                    and bid * D(".9998") >= px
                ):
                    continue
                cap = min(nav_cap(account), D(initial["capital"]))
                funds, settled, held = balances(
                    initial["capital"], facts(db, "fill"), str(day)
                )
                depth = execution.number(
                    q["ask_size"] if side == "buy" else q["bid_size"]
                )
                qty = min(
                    execution.shares(t["max_quantity"]),
                    int(depth),
                    int((LIMIT - fee) / px),
                )
                if qty <= 0:
                    continue
                market_ok = True
                # The broker's preflight checks actual pilot lots independently of the paper portfolio.
                payload = dict(
                    strategy=RULE,
                    decision_id=ident,
                    symbol=symbol,
                    side=side,
                    quantity=qty,
                    limit_price=str(px),
                    rationale=c["thesis"],
                    decided_at=max(
                        stamp(r["available_at"])
                        for r in c["citations"]
                        if r.get("title") == "Sealed native capital decision"
                    ).isoformat(),
                    expires_at=t["expires_at"],
                    source_slot=packet["slot"],
                )
                saved = db.execute(
                    "SELECT body FROM events WHERE id=?", ("signal/" + ident,)
                ).fetchone()
                if saved:
                    saved = json.loads(saved[0])
                    if any(
                        saved[k] != payload[k]
                        for k in ("symbol", "side", "limit_price", "expires_at")
                    ):
                        raise ValueError(
                            "native instruction changed behind a sealed identity"
                        )
                    payload["decided_at"] = saved["decided_at"]
                else:
                    record(db, "signal/" + ident, "signal", observed, payload)
                existing = db.execute(
                    "SELECT body FROM events WHERE id=?", ("fill/" + ident,)
                ).fetchone()
                if existing:
                    frozen = json.loads(existing[0])
                    if side == "buy" and qty >= frozen["quantity"]:
                        intents.append(dict(payload, quantity=frozen["quantity"]))
                    elif side == "sell":
                        intents.append(payload)
                    status = "previously_observed_native_fill"
                    break
                if side == "sell":
                    intents.append(payload)
                if side == "buy":
                    value = ZERO
                    liquidation_value = ZERO
                    for s, units in held.items():
                        hq = q if s == symbol else quote(s)
                        hb, ha = execution.validate_quote(hq, s, stamp(clock()))
                        value += units * ha
                        liquidation_value += units * hb
                    available = min(
                        settled,
                        cap - value,
                        D(str(account["cash_buying_power"])),
                        D(str(account["settled_cash"])),
                    )
                    qty = min(qty, int((available - fee) / px))
                    prior_nav = [
                        D(initial["capital"]),
                        *[D(str(v["nav"])) for v in facts(db, "valuation")],
                    ]
                    closed = readiness.performance([initial, *facts(db, "valuation")])[
                        "max_drawdown"
                    ]
                    if (
                        closed is not None and closed >= 0.10
                    ) or funds + liquidation_value <= max(prior_nav) * D(".9"):
                        db.execute(
                            "INSERT OR IGNORE INTO events VALUES(?,?,?,?)",
                            ("drawdown_stop", "risk", observed.isoformat(), "{}"),
                        )
                    if db.execute(
                        "SELECT 1 FROM events WHERE id='drawdown_stop'"
                    ).fetchone():
                        qty = 0
                else:
                    qty = min(qty, held.get(symbol, 0))
                fee = max(fee, D(".0001") * px * qty)
                if (
                    qty < 1
                    or qty * px + fee > LIMIT
                    or side == "buy"
                    and qty * px + fee > available
                ):
                    status = "paper_cash_size_or_risk_block"
                    break
                finished = stamp(clock())
                execution.validate_quote(q, symbol, finished)
                execution.account_check(account, finished, initial["account_id"])
                if finished >= stamp(t["expires_at"]):
                    raise execution.Blocked("native_day_limit_expired")
                fill = dict(
                    instruction_id=ident,
                    symbol=symbol,
                    side=side,
                    quantity=qty,
                    limit_price=str(px),
                    fee=str(fee),
                    day=str(day),
                    settles=settlement_date(day),
                    sealed_decision=packet["sealed_at"],
                    source_case=c["decision_key"],
                    source_slot=packet["slot"],
                    market_at=q["as_of"],
                    observed_at=finished.isoformat(),
                )
                fill["decided_at"] = payload["decided_at"]
                record(db, "fill/" + ident, "fill", finished, fill)
                if side == "buy":
                    intents.append(dict(payload, quantity=qty))
                status = "paper_fill_recorded"
                break
        except (
            ValueError,
            KeyError,
            RuntimeError,
            OSError,
            TypeError,
            ArithmeticError,
        ) as exc:
            status = (
                str(exc)
                if isinstance(exc, execution.Blocked)
                else "unavailable_" + type(exc).__name__
            )
            source_ok = status in ("outside_regular_market", "registration_pending")
            # A failed eligible interval cannot later be represented as fully observed.
            try:
                _, bell = regular(at)
                if initial and not bell and not source_ok:
                    db.execute(
                        "INSERT OR IGNORE INTO events VALUES(?,?,?,?)",
                        (
                            "gap/" + str(day) + "/" + at.isoformat(),
                            "gap",
                            at.isoformat(),
                            execution.encode({"status": status}),
                        ),
                    )
            except ValueError:
                pass
            intents = []
            market_ok = False
        if db.execute("SELECT 1 FROM events WHERE id='drawdown_stop'").fetchone():
            intents = [i for i in intents if i["side"] == "sell"]
            source_ok = False
        row = assess(db, initial, market_ok, source_ok)
    return dict(strategy=row, intents=intents, status=status)


def invalidated_orders(prior_orders, packet, account, at, *, confirm=confirm_native):
    """Return only owned decision identities whose remaining DAY order lost its source."""
    at = stamp(at)
    working = [
        o
        for o in prior_orders
        if o.get("strategy") == RULE
        and o.get("status") in ("acknowledged", "working")
        and o.get("broker_id")
    ]
    if not working:
        return set()
    invalid = {(RULE, o["decision_id"]) for o in working}
    try:
        if not packet or not account:
            return invalid
        execution.account_check(account, at, None)
        candidates = {
            c["native_terms"]["instruction_id"]: c for c in candidate_rows(packet, at)
        }
    except (KeyError, ValueError, TypeError, RuntimeError, OSError, ArithmeticError):
        return invalid
    for order in working:
        c = candidates.get(order["decision_id"])
        if c is None:
            continue
        try:
            t = c["native_terms"]
            if (
                order["account_id"] != account["account_id"]
                or order["symbol"] != t["symbol"]
                or order["side"] != t["side"]
                or D(str(order["limit_price"])) != D(str(t["limit_price"]))
                or execution.shares(order["quantity"])
                > execution.shares(t["max_quantity"])
                or stamp(order["expires_at"]) != stamp(t["expires_at"])
            ):
                continue
            # Its own outstanding order consumes buying power. Other orders remain
            # visible to original conflict checks. Only a broker-matched order can be excluded.
            same = [r for r in account["orders"] if r["order_id"] == order["broker_id"]]
            if (
                len(same) != 1
                or same[0].get("client_id") != order["client_id"]
                or same[0].get("symbol") != order["symbol"]
            ):
                continue
            state = {
                **account,
                "orders": [
                    r for r in account["orders"] if r["order_id"] != order["broker_id"]
                ],
            }
            if confirm(c, packet, at, state):
                invalid.discard((RULE, order["decision_id"]))
        except (
            KeyError,
            ValueError,
            TypeError,
            RuntimeError,
            OSError,
            ArithmeticError,
        ):
            continue
    return invalid
