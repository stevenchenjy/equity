"""Narrow owner-authorized Moomoo REST interface for the isolated cash pilot."""

from collections import defaultdict
from contextlib import closing
from datetime import datetime, timedelta, UTC
from decimal import Decimal as D
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
from . import broker_auth as auth, broker_market
from .broker_auth import Unavailable
from .execution import ACCELERATED, ACCELERATED_LIMIT
from experiments.phase_vi.shadow.common import close, NY, stamp
from experiments.phase_vi_hardening.reporting import custody
from experiments.phase_vi.shadow.market import atomic
from experiments.phase_vi.execution.calendar_clock import regular
from experiments.phase_vi_hardening.broker.source import top_of_book

PREFIX = "eqp-"
SYMBOL = re.compile(r"[A-Z][A-Z0-9.-]{0,9}")
STATUS = {
    k: "working"
    for k in (
        "SUBMITTED",
        "SUBMITTING",
        "WAITING_SUBMIT",
        "FILLED_PART",
        "CANCELLING_PART",
        "CANCELLING_ALL",
    )
}
STATUS.update(
    FILLED_ALL="filled",
    CANCELLED_PART="cancelled",
    CANCELLED_ALL="cancelled",
    FAILED="rejected",
    DISABLED="rejected",
    DELETED="cancelled",
)


def insist(test, message):
    if not test:
        raise Unavailable(message)


def amount(value):
    number = D(str(value))
    insist(number.is_finite(), "invalid_broker_number")
    return number


def data(raw):
    records = (raw, raw.get("d"), raw.get("data"))
    if any(
        isinstance(record, dict)
        and any(record.get(k) for k in ("need_order_confirm", "confirm_id", "jump_url"))
        for record in records
    ):
        raise auth.OwnerConfirmationRequired("broker_owner_confirmation_required")
    if raw.get("s") == "ok" and not raw.get("errcode"):
        return raw["d"]
    if type(raw.get("ret_code")) is int and raw["ret_code"] == 0:
        return raw["data"]
    raise Unavailable("broker_business_error")


def one(values, code):
    rows = [r for r in values if r.get("code") == code]
    insist(len(rows) == 1, "broker_symbol_unverified")
    return rows[0]


def symbol_for(code):
    insist(
        isinstance(code, str) and code.startswith("US.") and SYMBOL.fullmatch(code[3:]),
        "non_standard_us_symbol",
    )
    return code[3:]


def order_key(value):
    # REST order IDs are opaque alphanumeric strings, including the ID used in
    # the service documentation. Validate each before using it as a path segment.
    insist(type(value) in (int, str), "invalid_broker_order_id")
    key = str(value)
    insist(
        re.fullmatch(r"[A-Za-z0-9]{1,128}", key) and key.strip("0"),
        "invalid_broker_order_id",
    )
    return key


def normalize_order(row):
    status = STATUS.get((row.get("order_status") or row.get("status", "")).upper())
    side = (row.get("trd_side") or row.get("side", "")).lower()
    insist(status and side, "unknown_broker_order_status")
    return dict(
        order_id=order_key(row["order_id"]),
        client_id=row.get("remark") or None,
        symbol=symbol_for(row["code"]),
        side=side,
        quantity=str(amount(row["qty"])),
        limit_price=str(amount(row["price"])),
        filled_quantity=str(amount(row["dealt_qty"])),
        status=status,
        cancellable=(row.get("order_status") or row.get("status", "")).upper()
        in {"SUBMITTED", "FILLED_PART"},
    )


def fees_for_fills(fills, fee):
    """Allocate the actual final order-level fee once, deterministically across its fills."""
    fills.sort(key=lambda r: (r["at"], r["fill_id"]))
    total = sum(amount(f["quantity"]) for f in fills)
    assigned = D(0)
    for i, row in enumerate(fills):
        part = (
            fee - assigned
            if i == len(fills) - 1
            else fee * amount(row["quantity"]) / total
        )
        row["fee_usd"] = str(part)
        assigned += part


class Broker:
    def __init__(self, home):
        self.home = Path(home)
        self.account = None
        self.checked = None
        self.market = {}
        self.positions = {}
        self.working = {}

    def _request(self, path, **kwargs):
        grant = auth.credential()
        return auth.request("/api/v1.0/" + path, token=grant["access_token"], **kwargs)

    def _account(self, suffix, **kwargs):
        insist(self.account is not None, "pilot_account_not_bound")
        return data(self._request("accounts/" + self.account + "/" + suffix, **kwargs))

    def _pages(self, path, key, params):
        cursor = None
        seen = set()
        while True:
            result = self._account(
                path,
                query={
                    **params,
                    "page_size": 20,
                    **({"page_flag": cursor} if cursor else {}),
                },
            )
            records = result[key]
            insist(isinstance(records, list), "invalid_account_page")
            yield from records
            if result.get("completed") is True:
                return
            cursor = result.get("page_flag")
            insist(cursor and cursor not in seen, "incomplete_broker_pagination")
            seen.add(cursor)

    def _daily_cache(self, label, at, binding, load):
        # Historical receipts are reopened once per Eastern date. Current orders,
        # buying power, open positions and recent fills always come from live reads.
        root = custody.private_directory(
            self.home, self.home / "broker-history", create=True
        )
        file = root / label
        context = [self.account, at.astimezone(NY).date().isoformat(), binding]
        raw = custody.read(file, private=True, missing=True)
        if raw:
            saved = json.loads(raw)
            payload = json.dumps(
                [saved["context"], saved["value"]], sort_keys=True
            ).encode()
            insist(
                saved["sha256"] == hashlib.sha256(payload).hexdigest(),
                "private_broker_receipt_mismatch",
            )
            if saved["context"] == context:
                return saved["value"]
        value = load()
        digest = hashlib.sha256(
            json.dumps([context, value], sort_keys=True).encode()
        ).hexdigest()
        atomic(
            file, json.dumps(dict(context=context, value=value, sha256=digest)).encode()
        )
        return value

    def _history(self, path, key, start, end):
        boundary = datetime.combine(
            end.astimezone(NY).date() - timedelta(days=1), datetime.min.time(), NY
        ).astimezone(UTC)
        if start < boundary:
            previous_end = boundary - timedelta(microseconds=1)
            yield from self._daily_cache(
                path + ".json",
                end,
                [start.isoformat(), previous_end.isoformat()],
                lambda: list(self._history_pages(path, key, start, previous_end)),
            )
            start = boundary
        yield from self._history_pages(path, key, start, end)

    def _history_pages(self, path, key, start, end):
        while start <= end:
            stop = min(start + timedelta(days=29), end)
            yield from self._pages(
                path,
                key,
                {
                    "trd_market": "US",
                    "start": int(start.timestamp() * 1e6),
                    "end": int(stop.timestamp() * 1e6),
                },
            )
            start = stop + timedelta(microseconds=1)

    def _ledger_ids(self):
        path = self.home / "execution.sqlite3"
        if not path.exists():
            return set()
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
            return {
                str(r[0])
                for r in db.execute(
                    "SELECT broker_id FROM orders WHERE broker_id IS NOT NULL"
                )
            }

    def snapshot(self):
        start = datetime.now(UTC)
        grant = auth.credential()
        accs = data(self._request("accounts/authorized_trd_accs"))["accounts"]
        scoped = [
            s.removeprefix("accid:")
            for s in grant["scope"].split()
            if s.startswith("accid:")
        ]
        insist(
            len(scoped) == 1 and scoped[0].isdigit(),
            "one_specific_account_consent_required",
        )
        selected = [
            a
            for a in accs
            if str(a.get("account_id")) == scoped[0]
            and a.get("security_firm") == "FUTUINC"
            and 2 in a["enable_market"]
        ]
        insist(len(selected) == 1, "eligible_moomoo_us_account_unavailable")
        self.account = scoped[0]
        funds = self._account("funds", query={"currency": "USD"})
        insist(funds["currency"] == "USD", "account_currency_unverified")
        inventory = self._account("positions")
        positions = {}
        for pos in inventory if isinstance(inventory, list) else inventory["positions"]:
            # Other exchanges cannot appear as US pilot inventory.
            code = str(pos["code"])
            key = code[3:] if code.startswith("US.") else code
            side = pos.get("position_side", "").upper()
            insist(
                side in ("LONG", "SHORT") and key not in positions,
                "ambiguous_broker_holdings",
            )
            positions[key] = str(
                abs(amount(pos["qty"])) * (1 if side == "LONG" else -1)
            )
        origin = datetime.fromtimestamp(grant["created"], UTC) - timedelta(seconds=2)
        history = list(self._history("orders_history", "orders", origin, start))
        working = list(self._pages("orders", "orders", {"trd_market": "US"}))
        known = self._ledger_ids()
        orders = {}
        for row in [*history, *working]:
            oid = order_key(row["order_id"])
            is_pilot = oid in known or str(row.get("remark", "")).startswith(PREFIX)
            if is_pilot or row in working:
                orders[oid] = normalize_order(row)
        self.working = {
            k: v
            for k, v in orders.items()
            if str(v["client_id"]).startswith(PREFIX) and v["status"] == "working"
        }
        pilot = {
            k for k, v in orders.items() if str(v["client_id"]).startswith(PREFIX)
        } | known
        relevant_symbols = {v["symbol"] for k, v in orders.items() if k in pilot}
        fills = []
        if pilot:
            by_order = defaultdict(dict)
            for f in [
                *self._history("fills_history", "order_fills", origin, start),
                *self._pages("order_fills", "order_fills", {"trd_market": "US"}),
            ]:
                oid = order_key(f["order_id"])
                if (
                    oid not in pilot
                    and str(f.get("code", "")).removeprefix("US.")
                    not in relevant_symbols
                ):
                    continue
                fid = str(f["deal_id"])
                when = datetime.fromtimestamp(int(f["create_time"]) / 1e6, UTC)
                normalized = dict(
                    order_id=oid,
                    fill_id=fid,
                    at=when.isoformat(),
                    quantity=str(amount(f["qty"])),
                    price=str(amount(f["price"])),
                    symbol=symbol_for(f["code"]),
                    side=(f.get("trd_side") or f["side"]).lower(),
                )
                insist(
                    fid not in by_order[oid] or by_order[oid][fid] == normalized,
                    "conflicting_broker_fill",
                )
                by_order[oid][fid] = normalized
            for oid, parts in by_order.items():
                rows = list(parts.values())
                if (
                    oid not in pilot
                    or oid not in orders
                    or orders[oid]["status"] == "working"
                ):
                    for r in rows:
                        r["fee_usd"] = None
                else:

                    def fetch_fee():
                        value = self._account("orders/" + oid + "/fees")
                        if value.get("total_fee") is None:
                            raise Unavailable("broker_fee_not_posted")
                        return value

                    try:
                        if max(stamp(r["at"]) for r in rows) < start - timedelta(
                            days=2
                        ):
                            fees = self._daily_cache(
                                "fees-" + oid + ".json",
                                start,
                                sorted(r["fill_id"] for r in rows),
                                fetch_fee,
                            )
                        else:
                            fees = fetch_fee()
                        if fees.get("total_fee") is None:
                            raise Unavailable("broker_fee_not_posted")
                    except auth.OwnerConfirmationRequired:
                        raise
                    except Unavailable:
                        # The broker can publish executions before its final fee.
                        # Keep the genuine fill identity and retry fees next cycle.
                        for r in rows:
                            r["fee_usd"] = None
                        fills.extend(rows)
                        continue
                    insist(
                        str(fees["order_id"]) == oid
                        and fees["currency"] == "USD"
                        and amount(fees["total_fee"]) >= 0,
                        "final_order_fees_unverified",
                    )
                    fees_for_fills(rows, amount(fees["total_fee"]))
                fills.extend(rows)
        power = amount(funds["us_net_cash_power"])
        cash = max(
            D(0),
            min(
                power, amount(funds["us_cash"]), amount(funds["us_avl_withdrawal_cash"])
            ),
        )
        self.positions = positions
        self.checked = start
        return dict(
            account_id=self.account,
            broker="moomoo",
            environment="live",
            currency="USD",
            verified=True,
            complete=True,
            write_authorized=True,
            as_of=start.isoformat(),
            nav=str(amount(funds["total_assets"])),
            cash_usd=str(amount(funds["us_cash"])),
            withdrawable_usd=str(amount(funds["us_avl_withdrawal_cash"])),
            available_short_power=(
                str(amount(funds["max_power_short"]))
                if funds.get("max_power_short") is not None
                else None
            ),
            reported_settled_cash=str(amount(funds["settled_cash"]))
            if funds.get("settled_cash") is not None
            else None,
            reported_settled_cash_source="Moomoo USD account funds"
            if funds.get("settled_cash") is not None
            else "Moomoo USD funds did not return a labeled settled-cash balance",
            settled_cash=str(
                min(cash, max(D(0), amount(funds["settled_cash"])))
                if funds.get("settled_cash") is not None
                else cash
            ),
            settled_cash_basis="lower bound from positive US cash, US cash-only power and US withdrawable cash",
            cash_buying_power=str(max(D(0), power)),
            positions=positions,
            orders=list(orders.values()),
            fills=fills,
        )

    def _quote_data(self, path, payload):
        return data(self._request("quote/" + path, method="POST", payload=payload))

    def comparable_fees(self, at):
        """Retain finalized US cash-equity fee observations from this consented account."""

        def collect():
            rows = []
            start = at - timedelta(days=90)
            for r in self._history_pages("orders_history", "orders", start, at):
                side = (r.get("trd_side") or r.get("side") or "").lower()
                if r.get("order_status") != "FILLED_ALL" or side not in ("buy", "sell"):
                    continue
                sym = symbol_for(r["code"])
                qty = amount(r["dealt_qty"])
                if (
                    not qty
                    or qty != qty.to_integral_value()
                    or not r.get("dealt_avg_price")
                ):
                    continue
                basic = one(
                    self._quote_data("stock-basicinfo", {"code_list": [r["code"]]})[
                        "basic_list"
                    ],
                    r["code"],
                )
                try:
                    kind = broker_market.eligibility(sym, basic, at)
                except Unavailable:
                    continue
                oid = order_key(r["order_id"])
                f = self._account("orders/" + oid + "/fees")
                if (
                    str(f.get("order_id")) != oid
                    or f.get("currency") != "USD"
                    or f.get("total_fee") is None
                ):
                    continue
                fee, px = amount(f["total_fee"]), amount(r["dealt_avg_price"])
                if fee >= 0 and px > 0:
                    rows.append(
                        dict(
                            side=side,
                            quantity=str(qty),
                            price=str(px),
                            fee=str(fee),
                            kind=kind,
                        )
                    )
            return rows

        return self._daily_cache(
            "cash-fee-observations.json", at, "final-us-equity-90d-v1", collect
        )

    def experimental_quote(self, symbol):
        return self.quote(symbol, experimental=True)

    def quote(self, symbol, *, experimental=False):
        insist(SYMBOL.fullmatch(symbol), "invalid_us_symbol")
        now = datetime.now(UTC)
        day = now.astimezone(NY).date()
        try:
            regular(now)
        except ValueError:
            raise Unavailable("outside_regular_us_session") from None
        code = "US." + symbol
        basic = one(
            self._quote_data("stock-basicinfo", {"code_list": [code]})["basic_list"],
            code,
        )
        kind = broker_market.eligibility(symbol, basic, now)
        insist(
            experimental
            or kind == "ordinary_stock"
            or (kind == "unleveraged_etf" and symbol in {"SPY", "QQQ"}),
            "outside_formal_instrument_authority",
        )
        broker_market.verify_fee_schedules(day)
        fee_samples = []
        if experimental:
            try:
                fee_samples = self.comparable_fees(now)
            except (Unavailable, ValueError, KeyError, OSError, ArithmeticError):
                pass
        state = one(
            self._quote_data(
                "market-state", {"code_list": [code], "is_contain_ba": True}
            )["market_state_list"],
            code,
        )
        instant = datetime.now(UTC)
        active = any(
            s["begin_timestamp"] <= instant.timestamp() < s["end_timestamp"]
            and s["trade_section_type"] in (12, 21, 22)
            for s in state["trade_section"]
        )
        insist(
            str(state["time_date"]) == day.strftime("%Y%m%d")
            and state["market_state"] in ("MORNING", "AFTERNOON", "FUTURE_OPEN")
            and active,
            "provider_regular_session_unverified",
        )
        raw = self._request(
            "quote/order-book", method="POST", payload={"code": code, "num": 1}
        )
        rows = data(raw)
        received = datetime.now(UTC)
        book_raw = json.dumps(raw).encode()
        choices = []
        for v in one(rows, code)["books"]:
            try:
                b = top_of_book(
                    200,
                    book_raw,
                    symbol=code,
                    exchange=v["exchange"],
                    received_at=received.isoformat(),
                )
            except ValueError:
                continue
            if 0 <= (received - stamp(b["asof"])).total_seconds() <= 5:
                choices.append(b)
        insist(choices, "fresh_two_sided_venue_book_unavailable")
        b = max(choices, key=lambda x: (x["asof"], x["bid"] - x["ask"]))
        q = dict(
            symbol=symbol,
            kind=kind,
            verified=True,
            as_of=b["asof"],
            regular_session=True,
            executable=True,
            bid=b["bid"],
            ask=b["ask"],
            bid_size=b["bid_size"],
            ask_size=b["ask_size"],
            session_close_at=close(day).isoformat(),
            fee_cap_usd=str(
                broker_market.fee_reserve(
                    b["bid"],
                    day,
                    ACCELERATED_LIMIT if experimental else 100,
                    self.positions.get(symbol, 0) if experimental else 0,
                )
            ),
            leverage=broker_market.RESET_ETFS.get(symbol, (1, False))[0],
            inverse=broker_market.RESET_ETFS.get(symbol, (1, False))[1],
            currency="USD",
        )
        if experimental:
            q["fee_samples"] = fee_samples
        self.market[symbol] = q
        return q

    def _reserved(self, client, body):
        with closing(
            sqlite3.connect(
                (self.home / "execution.sqlite3").as_uri() + "?mode=ro", uri=True
            )
        ) as db:
            row = db.execute(
                "SELECT body FROM orders WHERE client_id=? AND state='dispatching'",
                (client,),
            ).fetchone()
        return row and json.loads(row[0]) == body

    def _preflight(self, ticket):
        client = ticket["client_id"]
        side = ticket["side"]
        sym = ticket["symbol"]
        qty = ticket["quantity"]
        price = amount(ticket["limit_price"])
        now = datetime.now(UTC)
        insist(
            re.fullmatch("eqp-[0-9a-f]{28}", client) and self._reserved(client, ticket),
            "missing_original_reserved_order",
        )
        insist(
            self.account
            and self.account == ticket["account_id"]
            and side in ("buy", "sell")
            and SYMBOL.fullmatch(sym)
            and type(qty) is int
            and qty >= 1
            and price > 0
            and (
                ticket["strategy"] == ACCELERATED
                and (side == "sell" or price * qty <= ACCELERATED_LIMIT)
                or price * qty <= 100
            )
            and ticket["cash_only"] is True
            and ticket["time_in_force"] == "DAY"
            and ticket["session"] == "regular",
            "outside_authorized_pilot_order",
        )
        maximum = self._account(
            "acctradinginfo",
            query={
                "code": "US." + sym,
                "order_type": "LIMIT",
                "price": str(price),
                "session": "RTH",
            },
        )
        insist(
            qty
            <= amount(
                maximum["max_cash_buy" if side == "buy" else "max_position_sell"]
            ),
            "insufficient_cash_buying_power_or_sellable_shares",
        )
        now = datetime.now(UTC)
        q = self.market[sym]
        if side == "buy" and ticket["strategy"] == ACCELERATED:
            if ticket.get("signal"):
                from .signals import validate_buy

                validate_buy(ticket["signal"], q, now, qty, price)
            insist(
                (amount(q["ask"]) - amount(q["bid"])) / amount(q["ask"]) <= D(".01"),
                "spread_exceeds_experimental_limit",
            )
            insist(
                price * qty + amount(q["fee_cap_usd"]) <= ACCELERATED_LIMIT,
                "accelerated_order_exceeds_cash_authorization",
            )
        insist(
            self.checked
            and 0 <= (now - self.checked).total_seconds() <= 60
            and 0 <= (now - stamp(q["as_of"])).total_seconds() <= 5
            and now
            < min(
                stamp(ticket["expires_at"]),
                stamp(ticket["latest_submit_at"]),
                stamp(q["session_close_at"]),
            )
            and not os.path.lexists(self.home / "STOP"),
            "broker_preflight_expired_or_suspended",
        )
        return dict(
            code="US." + sym,
            side=side.upper(),
            order_type="LIMIT",
            price=str(price),
            qty=str(qty),
            time_in_force="DAY",
            session="RTH",
            remark=client,
            client_request_id=client,
        )

    def submit_limit(self, ticket):
        try:
            payload = self._preflight(ticket)
            token = auth.credential()["access_token"]
            latest = stamp(ticket["latest_submit_at"])
            insist(
                datetime.now(UTC) < latest and not os.path.lexists(self.home / "STOP"),
                "pilot_stopped_before_submission",
            )
        except Exception as exc:
            raise auth.BeforeSubmission(
                str(exc) if isinstance(exc, Unavailable) else "invalid_pilot_preflight"
            ) from None
        # From this point a lost reply has ambiguous acceptance. Never retry a write here.
        raw = auth.request(
            "/api/v1.0/accounts/" + self.account + "/orders",
            method="POST",
            payload=payload,
            token=token,
        )
        try:
            result = data(raw)
        except auth.OwnerConfirmationRequired:
            raise
        except Unavailable:
            if (
                raw.get("s") == "error"
                and raw.get("errcode") == 344
                and raw.get("need_order_confirm") is False
                and not raw.get("d")
            ):
                raise auth.OrderRejected("broker_market_not_activated_344") from None
            raise
        return order_key(result.get("order_id"))

    def cancel_order(self, account_id, order_id):
        order_id = order_key(order_id)
        insist(
            account_id == self.account and order_id in self.working,
            "cancellation_not_owned_by_pilot",
        )
        rid = hashlib.sha256(
            ("cancel/" + self.working[order_id]["client_id"]).encode()
        ).hexdigest()[:32]
        self._account(
            "orders/" + order_id,
            method="DELETE",
            query={"exchange": "US"},
            payload={"client_request_id": rid},
        )
