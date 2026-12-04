"""Private cash pilot. All monetary arithmetic is in USD using Decimal."""

import argparse
from collections import defaultdict
from contextlib import closing, contextmanager
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation, ROUND_DOWN
import fcntl
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sqlite3

from experiments.phase_vi.execution.calendar_clock import (
    NY,
    regular,
    settlement_date,
    session,
    stamp,
)
from experiments.phase_vi.shadow.common import close
from experiments.phase_vi_hardening.reporting import custody
from .broker_auth import (
    BeforeSubmission,
    OrderRejected,
    OwnerConfirmationRequired,
    Unavailable,
)

HOME = Path.home() / "Library/Application Support/EquityLivePilot"
ZERO = Decimal(0)
CENT = Decimal(".01")
TERMINAL = {"filled", "cancelled", "rejected"}
ACCELERATED = "accelerated-cash-execution"
ACCELERATED_LIMIT = Decimal("290.00")
FORMAL_ORDER_LIMIT = Decimal("100.00")


class Blocked(ValueError):
    """A condition that prevents submission without invalidating previous fills."""


def require(ok, reason):
    if not ok:
        raise Blocked(reason)


def number(v, minimum=ZERO):
    try:
        n = Decimal(str(v))
    except (ValueError, InvalidOperation):
        raise Blocked("missing or invalid numeric evidence") from None
    require(n.is_finite() and n >= minimum, "invalid numeric evidence")
    return n


def shares(v):
    n = number(v)
    require(n >= 1 and n == n.to_integral_value(), "whole positive shares required")
    return int(n)


def fresh(value, now, age, source):
    elapsed = (now - stamp(value)).total_seconds()
    require(0 <= elapsed <= age, source + " timestamp missing, stale or in future")


def encode(v):
    return json.dumps(v, sort_keys=True, allow_nan=False, separators=(",", ":"))


def root_dir(home):
    return custody.private_directory(Path(home).expanduser().absolute(), create=True)


def stop(home=HOME):
    home = root_dir(home)
    custody.publish(
        home / "STOP", b"New live submissions disabled by owner.\n", private=True
    )
    return home / "STOP"


@contextmanager
def locked(home):
    path = home / "execution.lock"
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        custody.regular(path, private=True)
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def open_db(home):
    path = home / "execution.sqlite3"
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    os.close(fd)
    custody.regular(path, private=True)
    db = sqlite3.connect(path, timeout=30)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA synchronous=FULL")
    db.execute("PRAGMA fullfsync=ON")
    db.execute("PRAGMA foreign_keys=ON")
    db.executescript("""
        CREATE TABLE IF NOT EXISTS settings(k TEXT PRIMARY KEY, v TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS orders(
            client_id TEXT PRIMARY KEY, strategy TEXT NOT NULL, decision_id TEXT NOT NULL,
            body TEXT NOT NULL, submitted TEXT NOT NULL, fee_cap TEXT NOT NULL,
            broker_id TEXT UNIQUE, state TEXT NOT NULL, cancel_sent INTEGER NOT NULL DEFAULT 0,
            UNIQUE(strategy, decision_id));
        CREATE TABLE IF NOT EXISTS fills(
            id TEXT PRIMARY KEY, client_id TEXT NOT NULL REFERENCES orders(client_id), body TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS events(
            sequence INTEGER PRIMARY KEY, at TEXT NOT NULL, kind TEXT NOT NULL, body TEXT NOT NULL);
    """)
    return db


def setting(db, k):
    r = db.execute("SELECT v FROM settings WHERE k=?", (k,)).fetchone()
    return json.loads(r[0]) if r else None


def save(db, k, v):
    db.execute("INSERT OR REPLACE INTO settings VALUES(?,?)", (k, encode(v)))


def event(db, now, kind, detail):
    db.execute(
        "INSERT INTO events(at,kind,body) VALUES(?,?,?)",
        (now.isoformat(), kind, encode(detail)),
    )


def account_check(a, now, pinned):
    require(
        a["verified"] is True and a["complete"] is True,
        "broker account evidence incomplete",
    )
    require(
        a["broker"] == "moomoo"
        and a["environment"] == "live"
        and a["currency"] == "USD",
        "live USD Moomoo account required",
    )
    require(
        isinstance(a["account_id"], str) and bool(a["account_id"].strip()),
        "account identity required",
    )
    require(
        not pinned or pinned == a["account_id"],
        "broker account differs from pilot account",
    )
    fresh(a["as_of"], now, 60, "account")
    for k in ("settled_cash", "cash_buying_power", "nav"):
        number(a[k])
    require(
        isinstance(a["positions"], dict)
        and isinstance(a["orders"], list)
        and isinstance(a["fills"], list),
        "account inventory incomplete",
    )


def reconcile(db, a, now):
    """Require matching order identity, cumulative fills, terms and final fees, atomically."""
    local = db.execute("SELECT * FROM orders").fetchall()
    fills_by_order = defaultdict(list)
    for f in a["fills"]:
        fills_by_order[f["order_id"]].append(f)
    linked_orders = set()
    for row in local:
        ticket = json.loads(row["body"])
        matches = [
            o
            for o in a["orders"]
            if o.get("client_id") == row["client_id"]
            or (row["broker_id"] is not None and o.get("order_id") == row["broker_id"])
        ]
        if row["state"] == "rejected" and row["broker_id"] is None:
            require(not matches, "broker history conflicts with definitive rejection")
            continue
        if not matches and row["state"] == "awaiting_owner_confirmation":
            raise Blocked("broker_owner_confirmation_required")
        require(len(matches) == 1, "pilot order absent or ambiguous in broker history")
        o = matches[0]
        oid = o["order_id"]
        require(
            isinstance(oid, str)
            and oid
            and oid not in linked_orders
            and (row["broker_id"] is None or oid == row["broker_id"])
            and o.get("client_id") in (None, "", row["client_id"]),
            "broker order identity mismatch",
        )
        linked_orders.add(oid)
        require(
            o["side"] == ticket["side"]
            and o["symbol"] == ticket["symbol"]
            and shares(o["quantity"]) == ticket["quantity"]
            and number(o["limit_price"]) == number(ticket["limit_price"]),
            "broker order terms differ",
        )
        state = o["status"]
        require(state in TERMINAL | {"working"}, "unknown broker order status")
        if row["state"] in TERMINAL:
            require(state == row["state"], "terminal broker order changed")
        ids = set()
        filled = ZERO
        fees = ZERO
        for f in fills_by_order[oid]:
            fid = f["fill_id"]
            require(
                isinstance(fid, str) and fid and fid not in ids,
                "duplicate or missing broker execution identity",
            )
            ids.add(fid)
            t = stamp(f["at"])
            require(
                stamp(row["submitted"]) <= t <= now, "unexpected broker execution clock"
            )
            require(
                f["side"] == ticket["side"] and f["symbol"] == ticket["symbol"],
                "execution terms differ",
            )
            qty, price, fee = (
                number(f["quantity"]),
                number(f["price"]),
                number(f["fee_usd"]) if f["fee_usd"] is not None else None,
            )
            limit = number(ticket["limit_price"])
            require(
                qty > 0
                and price > 0
                and (price <= limit if f["side"] == "buy" else price >= limit),
                "execution quantity or price violates order",
            )
            item = dict(
                fill_id=fid,
                order_id=oid,
                side=f["side"],
                symbol=f["symbol"],
                quantity=str(qty.normalize()),
                price=str(price.normalize()),
                fee_usd=str(fee.normalize()) if fee is not None else None,
                at=t.isoformat(),
                strategy=row["strategy"],
                decision_id=row["decision_id"],
                rationale=ticket["rationale"],
            )
            old = db.execute(
                "SELECT client_id,body FROM fills WHERE id=?", (fid,)
            ).fetchone()
            if old:
                previous = json.loads(old["body"])
                final_fee_arrived = previous["fee_usd"] is None and fee is not None
                if final_fee_arrived:
                    previous["fee_usd"] = item["fee_usd"]
                elif previous["fee_usd"] is not None and fee is None:
                    # A temporary fee-endpoint outage cannot erase a previously
                    # confirmed fee. All other fill attributes must still agree.
                    item["fee_usd"] = previous["fee_usd"]
                    fee = number(previous["fee_usd"])
                require(
                    old["client_id"] == row["client_id"] and previous == item,
                    "broker fill differs from original reconciliation",
                )
                if final_fee_arrived:
                    db.execute(
                        "UPDATE fills SET body=? WHERE id=?", (encode(item), fid)
                    )
                    event(
                        db,
                        now,
                        "broker_fee_finalized",
                        dict(fill_id=fid, fee_usd=item["fee_usd"]),
                    )
            else:
                db.execute(
                    "INSERT INTO fills VALUES(?,?,?)",
                    (fid, row["client_id"], encode(item)),
                )
                event(db, now, "reconciled_fill", item)
            filled += qty
            fees += fee or ZERO
        require(
            {
                v[0]
                for v in db.execute(
                    "SELECT id FROM fills WHERE client_id=?", (row["client_id"],)
                )
            }
            == ids,
            "previous broker fill missing",
        )
        require(
            filled == number(o["filled_quantity"])
            and filled <= ticket["quantity"]
            and (state != "filled" or filled == ticket["quantity"])
            and (state != "rejected" or filled == 0),
            "broker order and executed quantity differ",
        )
        if fees > number(row["fee_cap"]):
            save(db, "accounting_halt", "actual fees exceeded reserved maximum")
        if state != row["state"]:
            event(
                db,
                now,
                "order_status",
                dict(client_id=row["client_id"], order_id=oid, status=state),
            )
        db.execute(
            "UPDATE orders SET state=?, broker_id=? WHERE client_id=?",
            (state, oid, row["client_id"]),
        )
    for o in a["orders"]:
        if str(o.get("client_id", "")).startswith("eqp-"):
            require(
                o["order_id"] in linked_orders,
                "unrecognized pilot order in broker history",
            )


def sleeve_key(accelerated, name):
    return "accelerated_" + name if accelerated else name


def pending_fees(db, accelerated):
    """One whole-order fee reserve until Moomoo posts its actual order total."""
    pending = {}
    for order in db.execute(
        "SELECT DISTINCT o.client_id,o.broker_id,o.fee_cap FROM orders o JOIN fills f "
        "ON o.client_id=f.client_id WHERE (o.strategy=?)=? AND json_extract(f.body,'$.fee_usd') IS NULL",
        (ACCELERATED, accelerated),
    ):
        fees = sum(
            number(json.loads(r[0])["fee_usd"] or 0)
            for r in db.execute(
                "SELECT body FROM fills WHERE client_id=?", (order["client_id"],)
            )
        )
        pending[order["broker_id"]] = max(ZERO, number(order["fee_cap"]) - fees)
    return pending


def balances(db, accelerated=False):
    cash = number(setting(db, sleeve_key(accelerated, "capital")) or 0) - sum(
        pending_fees(db, accelerated).values()
    )
    owned = defaultdict(Decimal)
    for r in db.execute(
        "SELECT body FROM fills WHERE (json_extract(body,'$.strategy')=?)=? ORDER BY rowid",
        (ACCELERATED, accelerated),
    ):
        f = json.loads(r[0])
        signed = number(f["quantity"]) * (1 if f["side"] == "buy" else -1)
        cash -= signed * number(f["price"]) + number(f["fee_usd"] or 0)
        owned[(f["strategy"], f["symbol"])] += signed
    require(all(v >= 0 for v in owned.values()), "negative pilot share balance")
    return cash, {k: v for k, v in owned.items() if v}


def snapshot_report(db, home):
    orders = [
        dict(
            json.loads(r["body"]),
            submitted_at=r["submitted"],
            broker_id=r["broker_id"],
            status=r["state"],
            cancellation_requested=bool(r["cancel_sent"]),
        )
        for r in db.execute("SELECT * FROM orders ORDER BY rowid")
    ]
    fills = [
        json.loads(r[0]) for r in db.execute("SELECT body FROM fills ORDER BY rowid")
    ]
    fills.sort(key=lambda f: stamp(f["at"]))
    running_cash = {
        scope: number(setting(db, sleeve_key(scope, "capital")) or 0)
        for scope in (False, True)
    }
    provisional = pending_fees(db, False) | pending_fees(db, True)
    open_qty = defaultdict(Decimal)
    for f in fills:
        signed = number(f["quantity"]) * (1 if f["side"] == "buy" else -1)
        key = f["strategy"], f["symbol"]
        open_qty[key] += signed
        scope = f["strategy"] == ACCELERATED
        running_cash[scope] -= signed * number(f["price"]) + number(f["fee_usd"] or 0)
        if f["fee_usd"] is None:
            running_cash[scope] -= provisional.pop(f["order_id"], ZERO)
        f.update(
            fee_status="awaiting_broker_total" if f["fee_usd"] is None else "confirmed",
            position_shares_after_fill=str(open_qty[key]),
            position_value_at_fill_price_usd=str(open_qty[key] * number(f["price"])),
            pilot_cash_after_fill_usd=str(running_cash[scope]),
        )
    sleeves = {}
    for scope in (False, True):
        cash, held = balances(db, scope)
        sleeves[scope] = dict(
            capital_usd=setting(db, sleeve_key(scope, "capital")),
            cash_usd=str(cash),
            pending_fee_reserve_usd=str(sum(pending_fees(db, scope).values())),
            positions=[
                dict(strategy=s, symbol=t, quantity=str(q))
                for (s, t), q in held.items()
            ],
            mark=setting(db, sleeve_key(scope, "mark")),
            purchase_suspension=setting(db, sleeve_key(scope, "drawdown_halt")),
            orders=[o for o in orders if (o["strategy"] == ACCELERATED) == scope],
            fills=[f for f in fills if (f["strategy"] == ACCELERATED) == scope],
        )
    return dict(
        **(
            sleeves[False]
            | dict(
                positions=sleeves[False]["positions"] + sleeves[True]["positions"],
                orders=orders,
                fills=fills,
            )
        ),
        accelerated=sleeves[True],
        experimental_close_marks=setting(db, "experimental_close_marks") or {},
        combined_capital_usd=str(
            sum(number(v["capital_usd"] or 0) for v in sleeves.values())
        ),
        accounting_suspension=setting(db, "accounting_halt"),
        emergency_stop=os.path.lexists(home / "STOP"),
        last_check=setting(db, "last_check"),
    )


def status(home=HOME):
    home = root_dir(home)
    with locked(home), closing(open_db(home)) as db:
        return snapshot_report(db, home)


def validate_quote(q, symbol, now, *, experimental=False):
    require(
        q["verified"] is True
        and q["regular_session"] is True
        and q["executable"] is True,
        "regular executable quote required",
    )
    require(
        q["symbol"] == symbol
        and q["currency"] == "USD"
        and (
            (
                q["kind"] in ("ordinary_stock", "unleveraged_etf")
                and q["inverse"] is False
                and number(q["leverage"]) == 1
            )
            or (
                experimental
                and (q["kind"], q["leverage"], q["inverse"])
                in {
                    ("leveraged_etf", 2, False),
                    ("leveraged_etf", 3, False),
                    ("inverse_etf", 1, True),
                    ("inverse_etf", 3, True),
                }
            )
        ),
        "instrument outside pilot authority",
    )
    day, at_close = regular(now)
    require(
        close(day) == stamp(q["session_close_at"]) and not at_close,
        "incorrect or closed regular trading window",
    )
    fresh(q["as_of"], now, 5, "quote")
    bid, ask = number(q["bid"]), number(q["ask"])
    require(
        0 < bid <= ask and number(q["bid_size"]) > 0 and number(q["ask_size"]) > 0,
        "missing two-sided market",
    )
    number(q["fee_cap_usd"])
    return bid, ask


def retryable_cancel(db, row, snapshot, now):
    if not snapshot:
        return False
    previous = db.execute(
        "SELECT at FROM events WHERE kind='cancellation_requested' "
        "AND json_extract(body,'$.client_id')=? ORDER BY sequence DESC LIMIT 1",
        (row["client_id"],),
    ).fetchone()
    if not previous:
        return False
    # A later authenticated observation must still show the exact original
    # order open and cancellable. A delayed or ambiguous reply cannot prove this.
    observed = stamp(snapshot["as_of"])
    if (
        observed < stamp(previous[0]) + timedelta(seconds=60)
        or not 0 <= (now - observed).total_seconds() <= 60
    ):
        return False
    matching = [o for o in snapshot["orders"] if o.get("order_id") == row["broker_id"]]
    return (
        len(matching) == 1
        and matching[0].get("client_id") == row["client_id"]
        and matching[0]["status"] == "working"
        and matching[0].get("cancellable") is True
    )


def cancel_working(
    db,
    broker,
    account,
    now,
    eligible,
    *,
    suspend_buys=False,
    stop_all=False,
    invalidated_orders=(),
    suspended_sleeves=(),
    snapshot=None,
):
    """Withdraw only pinned pilot orders. Retries require fresh broker status."""
    first_error = None
    for row in db.execute(
        "SELECT * FROM orders WHERE state IN ('acknowledged','working') AND broker_id IS NOT NULL"
    ).fetchall():
        ticket = json.loads(row["body"])
        expired = now >= stamp(ticket["expires_at"])
        disqualified = ticket["side"] == "buy" and (
            suspend_buys
            or ticket["strategy"] not in eligible
            or (ticket["strategy"] == ACCELERATED) in suspended_sleeves
            or setting(
                db, sleeve_key(ticket["strategy"] == ACCELERATED, "drawdown_halt")
            )
        )
        invalidated = (row["strategy"], row["decision_id"]) in invalidated_orders
        if row["cancel_sent"]:
            if not retryable_cancel(db, row, snapshot, now):
                continue
        elif not (expired or disqualified or stop_all or invalidated):
            continue
        with db:
            db.execute(
                "UPDATE orders SET cancel_sent=1 WHERE client_id=?", (row["client_id"],)
            )
            event(
                db,
                now,
                "cancellation_requested",
                dict(
                    client_id=row["client_id"],
                    order_id=row["broker_id"],
                    retry=bool(row["cancel_sent"]),
                    decision_invalidated=invalidated,
                ),
            )
        try:
            broker.cancel_order(account, row["broker_id"])
        except Exception as exc:
            with db:
                event(
                    db,
                    now,
                    "cancellation_awaiting_reconciliation",
                    dict(client_id=row["client_id"], error=type(exc).__name__),
                )
            if first_error is None:
                first_error = exc
    if first_error is not None:
        raise first_error


def unsettled_sale_proceeds(db, at, accelerated=False):
    day = at.astimezone(NY).date()
    pending = ZERO
    for row in db.execute("SELECT body FROM fills"):
        f = json.loads(row[0])
        if f["side"] != "sell" or (f["strategy"] == ACCELERATED) != accelerated:
            continue
        if settlement_date(stamp(f["at"]).astimezone(NY).date()) > day.isoformat():
            pending += number(f["price"]) * number(f["quantity"]) - number(
                f["fee_usd"] or 0
            )
    return max(pending, ZERO)


def staged_cash_and_shares(db, accelerated=False):
    cash = ZERO
    reserved = defaultdict(Decimal)
    for r in db.execute(
        "SELECT * FROM orders WHERE state NOT IN ('filled','cancelled','rejected') AND (strategy=?)=?",
        (ACCELERATED, accelerated),
    ):
        t = json.loads(r["body"])
        fills = [
            json.loads(f[0])
            for f in db.execute(
                "SELECT body FROM fills WHERE client_id=?", (r["client_id"],)
            )
        ]
        remain = t["quantity"] - sum(number(f["quantity"]) for f in fills)
        # balances() already deducts the bound when broker fees are pending.
        fee = ZERO if any(f["fee_usd"] is None for f in fills) else number(r["fee_cap"])
        notional = remain * number(t["limit_price"])
        if t["side"] == "buy":
            cash += notional + fee
        else:
            reserved[(t["strategy"], t["symbol"])] += remain
            cash += max(ZERO, fee - notional)
    return cash, reserved


def benchmark(broker, now):
    try:
        q = broker.quote("SPY")
        bid, ask = validate_quote(q, "SPY", now())
        return dict(as_of=q["as_of"], bid=str(bid), ask=str(ask))
    except (ValueError, TypeError, KeyError, RuntimeError, OSError, ArithmeticError):
        return None


def observe(db, broker, a, held, cash, now, accelerated=False):
    """Use executable bid marks for inventory and retain high-water losses across restarts."""
    passive = benchmark(broker, now) if accelerated and held else None
    quote = (
        getattr(broker, "experimental_quote", broker.quote)
        if accelerated
        else broker.quote
    )
    quotes = {symbol: quote(symbol) for symbol in sorted({k[1] for k in held})}
    at = now()
    value = ZERO
    for (strategy, symbol), qty in held.items():
        require(
            number(a["positions"].get(symbol, 0)) == qty,
            "broker holdings and isolated pilot balance differ",
        )
        bid, _ = validate_quote(quotes[symbol], symbol, at, experimental=accelerated)
        value += qty * bid
    capital = setting(db, sleeve_key(accelerated, "capital"))
    if capital is not None:
        equity = cash + value
        peak = max(
            number(setting(db, sleeve_key(accelerated, "peak")) or capital), equity
        )
        drawdown = 1 - equity / peak
        provisional = pending_fees(db, accelerated)
        reserved_fee = sum(provisional.values())
        with db:
            save(db, sleeve_key(accelerated, "peak"), str(peak))
            save(
                db,
                sleeve_key(accelerated, "mark"),
                dict(
                    as_of=at.isoformat(),
                    equity_usd=str(equity),
                    exposure_usd=str(value),
                    bids={s: str(q["bid"]) for s, q in quotes.items()},
                    benchmark=passive
                    if passive
                    and 0 <= (at - stamp(passive["as_of"])).total_seconds() <= 5
                    else None,
                    peak_usd=str(peak),
                    drawdown=str(drawdown),
                    pending_fee_reserve_usd=str(reserved_fee),
                ),
            )
            day = at.astimezone(NY).date()
            if (
                accelerated
                and not provisional
                and session(day)
                and 0 < (close(day) - at).total_seconds() <= 90
                and not db.execute(
                    "SELECT 1 FROM orders WHERE strategy=? AND state NOT IN ('filled','cancelled','rejected')",
                    (ACCELERATED,),
                ).fetchone()
            ):
                mark = dict(day=str(day), at=at.isoformat(), nav=str(equity))
                history = setting(db, "experimental_close_marks") or {}
                history[str(day)] = mark
                save(db, "experimental_close_marks", history)
            if 1 - (equity + reserved_fee) / peak >= Decimal(".10"):
                save(db, sleeve_key(accelerated, "drawdown_halt"), True)
    return quotes, value


def order_terms(intent, now):
    symbol, side = intent["symbol"], intent["side"]
    require(
        isinstance(symbol, str) and re.fullmatch(r"[A-Z][A-Z0-9.-]{0,9}", symbol),
        "invalid listed symbol",
    )
    require(side in ("buy", "sell"), "unsupported order side")
    for name in ("strategy", "decision_id", "rationale"):
        require(
            isinstance(intent[name], str) and bool(intent[name].strip()),
            "missing strategy decision evidence",
        )
    require(
        stamp(intent["decided_at"]) <= now < stamp(intent["expires_at"]),
        "decision expired or unavailable",
    )
    qty, limit = shares(intent["quantity"]), number(intent["limit_price"])
    ceiling = (
        ACCELERATED_LIMIT if intent["strategy"] == ACCELERATED else FORMAL_ORDER_LIMIT
    )
    require(
        limit > 0
        and (
            side == "sell"
            and intent["strategy"] == ACCELERATED
            or qty * limit <= ceiling
        ),
        "order exceeds USD " + str(int(ceiling)) + " or has invalid limit",
    )
    return symbol, side, qty, limit


def run(
    db,
    home,
    broker,
    intent,
    eligible,
    issues,
    now,
    invalidated_orders=(),
    monitor_snapshot=None,
):
    pinned = setting(db, "account")
    stopped = os.path.lexists(home / "STOP")
    authenticated_snapshot = None
    try:
        a = monitor_snapshot if intent is None else None
        if a is None or (now() - stamp(a["as_of"])).total_seconds() > 60:
            a = broker.snapshot()
        at = now()
        account_check(a, at, pinned)
        authenticated_snapshot = a
        with db:
            reconcile(db, a, at)
    except Exception:
        if pinned:
            cancel_working(
                db,
                broker,
                pinned,
                now(),
                eligible,
                suspend_buys=True,
                stop_all=stopped,
                invalidated_orders=invalidated_orders,
                snapshot=authenticated_snapshot,
            )
        raise
    issues = list(issues)
    local_ids = {
        r[0]
        for r in db.execute("SELECT broker_id FROM orders WHERE broker_id IS NOT NULL")
    }
    external_commitment = any(
        o["status"] not in TERMINAL
        and o.get("order_id") not in local_ids
        and o.get("side") != "sell"
        for o in a["orders"]
    )
    cancel_working(
        db,
        broker,
        a["account_id"],
        at,
        eligible,
        suspend_buys=bool(issues or setting(db, "accounting_halt")),
        suspended_sleeves={True} if external_commitment else (),
        stop_all=stopped,
        invalidated_orders=invalidated_orders,
        snapshot=a,
    )
    scope = bool(intent and intent["strategy"] == ACCELERATED)
    ledgers = {s: balances(db, s) for s in (False, True)}
    held = ledgers[False][1] | ledgers[True][1]
    owned_order_ids = {
        r[0]
        for r in db.execute("SELECT broker_id FROM orders WHERE broker_id IS NOT NULL")
    }
    for symbol in {sym for _, sym in held}:
        starts = [
            r["submitted"]
            for r in db.execute("SELECT submitted,body FROM orders")
            if json.loads(r["body"])["symbol"] == symbol
        ]
        first = min(map(stamp, starts))
        for f in a["fills"]:
            require(
                f["symbol"] != symbol
                or f["order_id"] in owned_order_ids
                or stamp(f["at"]) < first,
                "external fill overlaps pilot inventory",
            )
    if held and intent is None:
        try:
            _, closed = regular(at)
        except ValueError:
            closed = True
        if closed:
            for (_, symbol), qty in held.items():
                require(
                    number(a["positions"].get(symbol, 0)) == qty,
                    "broker holdings and isolated pilot balance differ",
                )
            require(not stopped, "emergency stop")
            require(
                not issues and not setting(db, "accounting_halt"),
                "critical operational or accounting failure",
            )
            return "outside_regular_market_reconciled_last_bid_mark_retained"
    try:
        quotes = {}
        values = {}
        for s, (sleeve_cash, inventory) in ledgers.items():
            observed, values[s] = observe(db, broker, a, inventory, sleeve_cash, now, s)
            quotes.update(observed)
    except Exception:
        cancel_working(
            db,
            broker,
            a["account_id"],
            now(),
            eligible,
            suspend_buys=True,
            invalidated_orders=invalidated_orders,
            snapshot=a,
        )
        raise
    liquid = min(number(a["settled_cash"]), number(a["cash_buying_power"]))
    reserves = {s: staged_cash_and_shares(db, s) for s in ledgers}
    limits = {
        False: min(Decimal("250"), number(a["nav"]) * Decimal(".05")),
        True: ACCELERATED_LIMIT,
    }
    for s in ledgers:
        opening = setting(db, sleeve_key(s, "capital"))
        if opening is None:
            # Preserve all cash already assigned to the other sleeve, including
            # reservations. The provider may have further reduced buying power.
            other_cash = max(ZERO, ledgers[not s][0])
            other_capital = number(setting(db, sleeve_key(not s, "capital")) or 0)
            limits[s] = min(
                limits[s],
                max(ZERO, liquid - other_cash),
                max(ZERO, ACCELERATED_LIMIT - other_capital),
                number(a["nav"]),
            )
        else:
            limits[s] = min(limits[s], number(opening))
        limits[s] = limits[s].quantize(CENT, rounding=ROUND_DOWN)
    total_reserved = sum(r[0] for r in reserves.values())
    exceeded = {
        s
        for s in ledgers
        if setting(db, sleeve_key(s, "drawdown_halt"))
        or values[s] + reserves[s][0] > limits[s]
        or reserves[s][0] > ledgers[s][0]
    }
    aggregate_exposure = sum(values.values()) + total_reserved
    if exceeded or total_reserved > liquid or aggregate_exposure > ACCELERATED_LIMIT:
        cancel_working(
            db,
            broker,
            a["account_id"],
            now(),
            eligible,
            suspended_sleeves=exceeded,
            suspend_buys=total_reserved > liquid
            or aggregate_exposure > ACCELERATED_LIMIT,
            invalidated_orders=invalidated_orders,
            snapshot=a,
        )
    capital = setting(db, sleeve_key(scope, "capital"))
    cap, value, cash = limits[scope], values[scope], ledgers[scope][0]
    reserve, sell_qty = reserves[scope]
    if not intent:
        require(not stopped, "emergency stop")
        require(
            not issues and not setting(db, "accounting_halt"),
            "critical operational or accounting failure",
        )
        if any(pending_fees(db, s) for s in ledgers):
            return "monitoring_pending_broker_fees"
        return "drawdown_suspension" if setting(db, "drawdown_halt") else "monitoring"
    sym, side, qty, limit = order_terms(intent, now())
    strategy = intent["strategy"]
    require(
        (strategy, intent["decision_id"]) not in invalidated_orders,
        "original strategy decision invalidated",
    )
    other_order = db.execute(
        "SELECT 1 FROM orders WHERE decision_id=? AND (strategy=?)!=?",
        (intent["decision_id"], ACCELERATED, scope),
    ).fetchone()
    require(
        not other_order, "source decision already routed to a different pilot sleeve"
    )
    prev = db.execute(
        "SELECT state,body FROM orders WHERE strategy=? AND decision_id=?",
        (strategy, intent["decision_id"]),
    ).fetchone()
    if prev:
        t = json.loads(prev["body"])
        require(
            (
                t["symbol"],
                t["side"],
                t["quantity"],
                number(t["limit_price"]),
                t["decided_at"],
                t["expires_at"],
                t["rationale"],
            )
            == (
                sym,
                side,
                qty,
                limit,
                stamp(intent["decided_at"]).isoformat(),
                stamp(intent["expires_at"]).isoformat(),
                intent["rationale"],
            ),
            "conflicting terms for original strategy decision",
        )
        return "original_order_" + prev["state"]
    require(not stopped, "emergency stop")
    require(
        not issues and not setting(db, "accounting_halt"),
        "critical operational or accounting failure",
    )
    require(a["write_authorized"] is True, "broker trading permission required")
    require(side == "sell" or strategy in eligible, "strategy has not qualified")
    require(
        side == "sell" or not any(pending_fees(db, s) for s in ledgers),
        "new purchases paused until broker posts actual fill fees",
    )
    require(
        side == "sell" or not setting(db, sleeve_key(scope, "drawdown_halt")),
        "drawdown suspension",
    )
    require(
        not any(s == sym and owner != strategy for owner, s in held),
        "symbol owned by another pilot strategy",
    )
    require(
        number(a["positions"].get(sym, 0)) == held.get((strategy, sym), ZERO),
        "existing brokerage position outside pilot",
    )
    for o in a["orders"]:
        if o["symbol"] == sym and o["status"] not in TERMINAL:
            raise Blocked("existing working order on symbol")
    passive = benchmark(broker, now) if scope else None
    quote = (
        getattr(broker, "experimental_quote", broker.quote) if scope else broker.quote
    )
    q = quotes[sym] if sym in quotes else quote(sym)
    at = now()
    bid, ask = validate_quote(q, sym, at, experimental=scope)
    require(
        stamp(intent["expires_at"]) >= stamp(q["session_close_at"]),
        "source expires before the broker DAY limit; shorter venue order duration unverified",
    )
    fee = number(q["fee_cap_usd"])
    if capital is None:
        require(side == "buy" and cap > 0, "pilot funding unavailable")
        cash = cap
    if side == "buy":
        require(
            not (scope and external_commitment),
            "external working order can consume experimental cash",
        )
        pending_cancel = db.execute(
            "SELECT 1 FROM orders WHERE state IN ('working','acknowledged') AND cancel_sent=1 LIMIT 1"
        ).fetchone()
        require(
            not pending_cancel, "pending pilot cancellation requires reconciliation"
        )
        cash -= unsettled_sale_proceeds(db, at, scope)
        cost = qty * limit + fee
        require(
            limit >= ask and qty <= number(q["ask_size"]),
            "limit order lacks executable ask or depth",
        )
        require(
            cost <= (ACCELERATED_LIMIT if scope else FORMAL_ORDER_LIMIT)
            and cost + reserve <= cash
            and cost + total_reserved <= liquid,
            "cash or order cap insufficient after fee reserve",
        )
        require(
            cost + reserve + value <= cap
            and cost + aggregate_exposure <= ACCELERATED_LIMIT,
            "pilot capital or leverage limit",
        )
        if scope:
            require(
                (ask - bid) / ask <= Decimal(".01"), "spread exceeds experimental limit"
            )
    else:
        require(
            limit <= bid and qty <= number(q["bid_size"]),
            "limit order lacks executable bid or depth",
        )
        require(
            scope or qty * max(ask, limit) + fee <= FORMAL_ORDER_LIMIT,
            "sale exceeds order cap",
        )
        available_for_fee = max(
            ZERO,
            min(
                cash - unsettled_sale_proceeds(db, at, scope) - reserve,
                liquid - total_reserved,
            ),
        )
        require(
            max(ZERO, fee - qty * limit) <= available_for_fee,
            "sale fee deficit exceeds available sleeve cash",
        )
        require(
            qty <= held.get((strategy, sym), ZERO) - sell_qty[(strategy, sym)],
            "sale exceeds reconciled pilot shares",
        )
    client_id = (
        "eqp-"
        + sha256(
            encode([a["account_id"], strategy, intent["decision_id"]]).encode()
        ).hexdigest()[:28]
    )
    ticket = dict(
        account_id=a["account_id"],
        client_id=client_id,
        strategy=strategy,
        decision_id=intent["decision_id"],
        symbol=sym,
        side=side,
        quantity=qty,
        limit_price=str(limit),
        time_in_force="DAY",
        session="regular",
        cash_only=True,
        quote_as_of=stamp(q["as_of"]).isoformat(),
        account_as_of=stamp(a["as_of"]).isoformat(),
        latest_submit_at=min(
            stamp(intent["expires_at"]),
            stamp(q["session_close_at"]),
            stamp(a["as_of"]) + timedelta(seconds=60),
            *(
                stamp(obs["as_of"]) + timedelta(seconds=5)
                for obs in [q, *quotes.values()]
            ),
        ).isoformat(),
        instrument=q["kind"],
        **(
            {"native_payoff": intent["native_payoff"]}
            if scope and intent.get("native_payoff")
            else {}
        ),
        benchmark=passive,
        **({"signal": intent["signal"]} if scope and intent.get("signal") else {}),
        rationale=intent["rationale"],
        decided_at=stamp(intent["decided_at"]).isoformat(),
        expires_at=stamp(intent["expires_at"]).isoformat(),
    )
    fresh(a["as_of"], at, 60, "account")
    for held_sym, held_quote in quotes.items():
        validate_quote(
            held_quote, held_sym, at, experimental=(ACCELERATED, held_sym) in held
        )
    require(
        not os.path.lexists(home / "STOP") and at < stamp(ticket["expires_at"]),
        "emergency stop or expired decision",
    )
    with db:
        if capital is None:
            save(db, sleeve_key(scope, "capital"), str(cap))
            save(db, sleeve_key(scope, "peak"), str(cap))
            save(db, "account", a["account_id"])
        db.execute(
            "INSERT INTO orders(client_id,strategy,decision_id,body,submitted,fee_cap,state) VALUES(?,?,?,?,?,?,'dispatching')",
            (
                client_id,
                strategy,
                ticket["decision_id"],
                encode(ticket),
                at.isoformat(),
                str(fee),
            ),
        )
        event(
            db,
            at,
            "order_reserved",
            dict(
                client_id=client_id,
                quote_as_of=q["as_of"],
                account_as_of=a["as_of"],
                fee_cap_usd=str(fee),
            ),
        )
    # An unknown response remains reserved until its broker-side identity can be recovered.
    try:
        dispatch_at = now()
        require(not os.path.lexists(home / "STOP"), "emergency stop")
        require(
            dispatch_at < stamp(ticket["expires_at"]),
            "decision expired before dispatch",
        )
        validate_quote(q, sym, dispatch_at, experimental=scope)
        fresh(a["as_of"], dispatch_at, 60, "account")
        for held_sym, held_quote in quotes.items():
            validate_quote(
                held_quote,
                held_sym,
                dispatch_at,
                experimental=(ACCELERATED, held_sym) in held,
            )
    except Exception:
        with db:
            db.execute("DELETE FROM orders WHERE client_id=?", (client_id,))
            event(db, now(), "stopped_before_dispatch", dict(client_id=client_id))
        raise
    try:
        oid = broker.submit_limit(ticket)
    except OwnerConfirmationRequired:
        # A funded request was sent. Preserve its reservation and the broker's
        # required owner action until verified order history resolves the outcome.
        with db:
            db.execute(
                "UPDATE orders SET state='awaiting_owner_confirmation' WHERE client_id=?",
                (client_id,),
            )
            event(db, now(), "broker_confirmation_required", dict(client_id=client_id))
        raise
    except OrderRejected as exc:
        with db:
            db.execute(
                "UPDATE orders SET state='rejected' WHERE client_id=?", (client_id,)
            )
            event(
                db, now(), "broker_rejected", dict(client_id=client_id, reason=str(exc))
            )
        return "broker_rejected"
    except BeforeSubmission as exc:
        # Only the transport can prove a preflight stopped before its write request.
        with db:
            db.execute(
                "DELETE FROM orders WHERE client_id=? AND state='dispatching'",
                (client_id,),
            )
            event(
                db,
                now(),
                "broker_preflight_stopped_before_submission",
                dict(client_id=client_id, reason=str(exc)),
            )
        raise
    require(isinstance(oid, str) and oid.strip(), "missing broker acknowledgement")
    with db:
        db.execute(
            "UPDATE orders SET broker_id=?,state='acknowledged' WHERE client_id=?",
            (oid, client_id),
        )
        event(db, now(), "broker_acknowledged", dict(client_id=client_id, order_id=oid))
    return "broker_acknowledged"


def cycle(
    home,
    broker,
    intent=None,
    eligible_strategies=(),
    critical_issues=(),
    now=None,
    *,
    invalidated_orders=(),
    monitor_snapshot=None,
):
    now = now or (lambda: datetime.now(UTC))
    home = root_dir(home)
    with locked(home), closing(open_db(home)) as db:
        try:
            result = run(
                db,
                home,
                broker,
                intent,
                eligible_strategies,
                critical_issues,
                now,
                invalidated_orders,
                monitor_snapshot,
            )
            reason = None
        except Exception as exc:
            result = "suspended"
            reason = (
                str(exc)
                if isinstance(exc, (Blocked, Unavailable))
                else type(exc).__name__
            )
        with db:
            checked = dict(
                at=now().isoformat(),
                status=result,
                reason=reason,
                critical_issues=list(critical_issues),
            )
            if result == "suspended":
                event(db, now(), "suspension", checked)
            save(db, "last_check", checked)
        return snapshot_report(db, home)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("command", choices=["stop", "status"])
    p.add_argument("--home", type=Path, default=HOME)
    args = p.parse_args()
    if args.command == "stop":
        print(stop(args.home))
    else:
        print(json.dumps(status(args.home), indent=2))
