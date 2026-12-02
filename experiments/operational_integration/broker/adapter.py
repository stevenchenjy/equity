"""Typed reads and evidence binding for the actual Moomoo MCP payload shapes."""

import hashlib
import json
import re
import time as clock
from datetime import UTC, datetime, time, timedelta
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo

from experiments.phase_vi_hardening.broker.source import top_of_book

from .transport import PARAMS, BrokerError, allowed, business_error

NY = ZoneInfo("America/New_York")
WRAP = {
    "account_authorized_trd_accs": "accounts",
    "account_positions": "positions",
    "account_orders_history": "orders",
    "account_fills_history": "order_fills",
    "account_cash_logs": "cash_logs",
    "quote_history_kline": "kline_list",
    "quote_option_chain": "option_chain",
    "quote_option_expiration_date": "expiration_list",
    "quote_market_snapshot": "snapshot_list",
    "quote_stock_basicinfo": "basic_list",
    "trading_margin_ratio": "margin_ratios",
    "quote_combo_option_quote": "quote_list",
}


def now():
    return datetime.now(UTC).isoformat()


def canonical(data):
    return json.dumps(
        data, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode()


def decode(result):
    if not isinstance(result, dict):
        raise BrokerError("invalid_provider_response")
    if result.get("isError"):
        raise business_error(result.get("content"))
    encoded = result.get("structuredContent")
    if encoded is None:
        content = result.get("content")
        if (
            not isinstance(content, list)
            or len(content) != 1
            or content[0].get("type") != "text"
        ):
            raise BrokerError("invalid_provider_response")
        try:
            encoded = json.loads(content[0]["text"])
        except (ValueError, TypeError, KeyError) as exc:
            raise business_error(content[0].get("text")) from exc
    if not isinstance(encoded, dict):
        raise BrokerError("invalid_provider_response")
    if "s" in encoded:
        if encoded["s"] != "ok" or "d" not in encoded:
            raise business_error(encoded)
        return encoded["d"]
    if (
        type(encoded.get("ret_code")) is not int
        or encoded["ret_code"] != 0
        or "data" not in encoded
        or encoded.get("error")
        or encoded.get("skipped")
    ):
        raise business_error(encoded)
    if isinstance(encoded["data"], dict) and encoded["data"].get("skipped"):
        raise BrokerError("partial_provider_response")
    return encoded["data"]


def rows(data, tool):
    if isinstance(data, dict):
        data = data.get(WRAP[tool])
    if not isinstance(data, list) or any(not isinstance(r, dict) for r in data):
        raise BrokerError("invalid_provider_response")
    return data


def decimal_text(value):
    try:
        v = Decimal(str(value))
    except (ValueError, InvalidOperation) as exc:
        raise BrokerError("invalid_provider_response") from exc
    if not v.is_finite():
        raise BrokerError("invalid_provider_response")
    return format(v, "f")


def event_time(value, divisor):
    if type(value) not in (int, str) or not str(value).isdigit():
        raise BrokerError("invalid_provider_clock")
    num = int(value)
    seconds, rem = divmod(num, divisor)
    if not 946684800 <= seconds < 4102444800:
        raise BrokerError("invalid_provider_clock")
    return (
        datetime.fromtimestamp(seconds, UTC)
        .replace(microsecond=rem * (1000000 // divisor))
        .isoformat()
    )


def normalize_record(tool, row):
    item = dict(row)
    for key in (
        "account_id",
        "acc_id",
        "order_id",
        "deal_id",
        "position_id",
        "sub_acc_id",
    ):
        if key in item and item[key] is not None:
            item[key] = str(item[key])
    if tool == "account_authorized_trd_accs":
        aid = item.get("acc_id", item.get("account_id"))
        if not aid or not aid.isdigit():
            raise BrokerError("invalid_provider_response")
        # The owner only needs the opaque account/entity identifiers and enabled markets.
        return {
            "acc_id": aid,
            **{
                k: item[k]
                for k in ("security_firm", "enable_market", "acc_type")
                if k in item
            },
        }
    if tool in ("account_orders_history", "account_fills_history"):
        identity = "deal_id" if tool == "account_fills_history" else "order_id"
        if not item.get(identity):
            raise BrokerError("missing_stable_identity")
        item["event_at_utc"] = event_time(item.get("create_time"), 1000000)
        for key in ("qty", "price", "dealt_qty", "dealt_avg_price"):
            if key in item:
                item[key] = decimal_text(item[key])
    elif tool == "account_cash_logs":
        item["cash_change"] = decimal_text(item.get("cash_change"))
        if not item.get("created_time"):
            raise BrokerError("invalid_provider_clock")
        item["timezone_status"] = "unspecified_by_provider"
    elif tool == "quote_market_snapshot":
        item["asof"] = event_time(item.get("update_time"), 1000)
        item["last_price"] = decimal_text(item.get("last_price"))
        if Decimal(item["last_price"]) <= 0:
            raise BrokerError("missing_market_value")
    elif tool == "quote_history_kline":
        item["asof"] = event_time(item.get("time_key", item.get("timeKey")), 1000)
        for k in ["open", "high", "low", "close"]:
            item[k] = decimal_text(item.get(k))
            if Decimal(item[k]) <= 0:
                raise BrokerError("missing_market_value")
    elif tool == "quote_option_chain":
        if not item.get("code"):
            raise BrokerError("missing_contract_identity")
        item["expiry"] = item.get("strike_time", item.get("strikeTime"))
        item["strike"] = decimal_text(item.get("strike_price", item.get("strikePrice")))
        if not item["expiry"] or Decimal(item["strike"]) <= 0:
            raise BrokerError("missing_contract_identity")
    return item


class Reader:
    def __init__(
        self, transport, *, provenance="fixture", sleep=clock.sleep, clock_now=now
    ):
        self.transport = transport
        self.provenance = provenance
        self.sleep = sleep
        self.clock_now = clock_now
        self.auth_lost = False
        self.status = (
            {
                k: ("available_unverified" if k in transport.tools else "missing")
                for k in PARAMS
            }
            if transport.auth_status == "authenticated"
            else {k: transport.auth_status for k in PARAMS}
        )

    def read(self, tool, params):
        allowed(tool, params)
        if self.auth_lost:
            self.status[tool] = "authentication_required"
            raise BrokerError("authentication_required")
        for attempt in range(3):
            try:
                result = self.transport.call(tool, params)
                received = self.clock_now()
                payload = decode(result)
                self.status[tool] = (
                    "verified_read"
                    if self.provenance == "authenticated_mcp"
                    else "simulated_read"
                )
                return {
                    "tool": tool,
                    "received_at": received,
                    "provenance": self.provenance,
                    "payload_sha256": hashlib.sha256(canonical(result)).hexdigest(),
                    "data_sha256": hashlib.sha256(canonical(payload)).hexdigest(),
                    "data": payload,
                }
            except BrokerError as exc:
                self.status[tool] = exc.code
                if exc.code == "authentication_required":
                    self.auth_lost = True
                if (
                    exc.code not in ("throttled", "temporary_failure")
                    or attempt == 2
                    or exc.retry_after > 8
                ):
                    raise
                self.sleep(max(exc.retry_after, 2**attempt))

    def paged(self, tool, args, *, max_pages=100):
        output = []
        hashes = []
        cursors = set()
        id_rows = {}
        dups = 0
        for _ in range(max_pages):
            rec = self.read(tool, args)
            data = rec["data"]
            page = rows(data, tool)
            if not isinstance(data, dict) or type(data.get("completed")) is not bool:
                raise BrokerError("pagination_incomplete")
            for raw in page:
                item = normalize_record(tool, raw)
                key = (
                    item.get(
                        "deal_id" if tool == "account_fills_history" else "order_id"
                    )
                    if tool != "account_cash_logs"
                    else None
                )
                if key is not None and key in id_rows:
                    if id_rows[key] != item:
                        raise BrokerError("conflicting_duplicate")
                    dups += 1
                    continue
                if key is not None:
                    id_rows[key] = item
                output.append(item)
            hashes.append(rec["payload_sha256"])
            if data["completed"]:
                return {
                    "complete": True,
                    "rows": output,
                    "page_sha256": hashes,
                    "received_at": rec["received_at"],
                    "duplicate_ids": dups,
                }
            cursor = data.get("page_flag")
            if not isinstance(cursor, str) or not cursor or cursor in cursors:
                raise BrokerError("pagination_incomplete")
            cursors.add(cursor)
            args = {**args, "page_flag": cursor}
        raise BrokerError("pagination_incomplete")


def time_windows(start, end, recorded):
    if end < start or end > recorded.astimezone(NY).date():
        raise ValueError("invalid historical window")
    step = timedelta(days=30)
    while start <= end:
        end_day = min(start + step - timedelta(days=1), end)
        lower = datetime.combine(start, time.min, NY)
        upper = min(
            datetime.combine(end_day + timedelta(days=1), time.min, NY).astimezone(UTC)
            - timedelta(microseconds=1),
            recorded,
        )
        epoch = datetime(1970, 1, 1, tzinfo=UTC)
        yield (
            int((lower - epoch) // timedelta(microseconds=1)),
            int((upper - epoch) // timedelta(microseconds=1)),
        )
        start = end_day + timedelta(days=1)


def venue_books(record, symbol, *, decision_at, max_age_seconds=60):
    if record.get("tool") != "quote_order_book" or record.get("provenance") not in (
        "authenticated_mcp",
        "fixture",
    ):
        raise BrokerError("unbound_quote_receipt")
    received = datetime.fromisoformat(record["received_at"])
    decision = datetime.fromisoformat(decision_at)
    if received.tzinfo is None or decision.tzinfo is None or received > decision:
        raise BrokerError("late_quote_receipt")
    payload = record["data"]
    if hashlib.sha256(canonical(payload)).hexdigest() != record.get("data_sha256"):
        raise BrokerError("unbound_quote_receipt")
    raw = canonical({"ret_code": 0, "data": payload})
    if (
        not isinstance(payload, list)
        or len(payload) != 1
        or payload[0].get("code") != symbol
    ):
        raise BrokerError("symbol_mismatch")
    books = []
    for venue in payload[0].get("books", []):
        try:
            book = top_of_book(
                200,
                raw,
                symbol=symbol,
                exchange=venue["exchange"],
                received_at=received,
            )
        except (TypeError, KeyError, ValueError):
            continue
        age = (decision - datetime.fromisoformat(book["asof"])).total_seconds()
        if 0 <= age <= max_age_seconds:
            book.update(
                provenance=record["provenance"],
                provider_receipt_sha256=record["payload_sha256"],
                consolidated_nbbo_verified=False,
                archival_rights_verified=False,
            )
            books.append(book)
    if not books:
        raise BrokerError("missing_or_stale_venue_book")
    return books


def symbol_check(symbol):
    if not re.fullmatch(r"US\.[A-Z0-9][A-Z0-9.\-]{0,34}", symbol):
        raise ValueError("expected one US-qualified symbol")
    return symbol


class MoomooResearchView:
    """Read-only Phase VI BrokerResearchInterface over one synchronized account/quote observation."""

    def __init__(self, account, market, *, account_id, simulator=None):
        from copy import deepcopy

        if account.get("account", {}).get("acc_id") != account_id:
            raise BrokerError("account_binding_mismatch")
        self._account = deepcopy(account)
        self._market = deepcopy(market)
        self._simulator = simulator

    def market_data(self, symbol):
        from copy import deepcopy

        record = self._market.get("records", {}).get("quote_market_snapshot", {})
        return next(
            (
                deepcopy(r)
                for r in record.get("normalized", [])
                if r.get("code") == symbol
            ),
            None,
        )

    def balances(self):
        from copy import deepcopy

        return deepcopy(self._account["funds"])

    def positions(self):
        from copy import deepcopy

        return deepcopy(self._account["positions"])

    def buying_power(self):
        funds = self._account["funds"]
        return {
            "currency": funds.get("rows", {}).get("currency"),
            "power": funds.get("rows", {}).get("power"),
            "received_at": funds.get("received_at"),
        }

    def _terms(self, symbol):
        row = self._market.get("records", {}).get("trading_margin_ratio", {})
        return next(
            (v for v in row.get("normalized", []) if v.get("code") == symbol), {}
        )

    def eligibility(self, symbol):
        row = self._terms(symbol)
        return {
            "long_permitted_indicator": row.get("is_long_permit"),
            "short_permitted_indicator": row.get("is_short_permit"),
            "fractional_eligibility": "unverified",
            "options_approval": "unverified",
        }

    def option_chain(self, underlying):
        from copy import deepcopy

        if self._market.get("symbol") != underlying:
            return []
        return deepcopy(
            self._market.get("records", {})
            .get("quote_option_chain", {})
            .get("normalized", [])
        )

    def short_availability(self, symbol):
        r = self._terms(symbol)
        return {
            "indicative_units": r.get("short_pool_remain"),
            "indicative_fee_provider_units": r.get("short_fee_rate"),
            "locate_confirmed": False,
            "recall_terms_verified": False,
        }

    def margin_requirements(self, symbol):
        r = self._terms(symbol)
        return {
            k: r.get(k)
            for k in (
                "im_long_ratio",
                "im_short_ratio",
                "mm_long_ratio",
                "mm_short_ratio",
            )
        } | {"debit_rate_verified": False}

    def preview_order(self, order):
        if self._simulator is None:
            return {"status": "unavailable", "reason": "local_simulator_required"}
        return self._simulator.preview_order(order)

    def order_status(self, order_id):
        from copy import deepcopy

        for dated in self._account["history"]["account_orders_history"]:
            for row in dated.get("rows", []):
                if row.get("order_id") == str(order_id):
                    return deepcopy(row)
        return None

    def reconcile(self, records):
        observed = {
            row["deal_id"]: row
            for dated in self._account["history"]["account_fills_history"]
            for row in dated.get("rows", [])
        }
        expected = {str(row["deal_id"]): row for row in records}
        conflicts = [
            key
            for key in sorted(expected.keys() & observed.keys())
            if any(
                str(observed[key].get(k)) != str(v) for k, v in expected[key].items()
            )
        ]
        return {
            "matched_ids": sorted((expected.keys() & observed.keys()) - set(conflicts)),
            "conflicts": conflicts,
            "unmatched_ids": sorted(expected.keys() - observed.keys()),
        }
