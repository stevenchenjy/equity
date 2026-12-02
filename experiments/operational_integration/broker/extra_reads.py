"""Value-free, on-demand checks for four additional owner-configured read-only tools."""

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal, InvalidOperation

from .adapter import NY, Reader, decode, normalize_record, rows
from .transport import ORIGIN, SERVER, BrokerError, CodexMCP

SYMBOL = "US.QQQ"
EXTRA = {
    "quote_stock_quote": {"code_list"},
    "quote_market_state": {"code_list", "is_contain_ba"},
    "quote_option_volatility": {"symbol", "query_time_period", "hv_time_period"},
    "account_combo_trading_info": {"acc_id", "multi_leg_info", "price", "qty", "side"},
}


def finite(value):
    try:
        return Decimal(str(value)).is_finite()
    except (InvalidOperation, ValueError):
        return False


def select_calls(reader, observed):
    def records(tool, params):
        return rows(reader.read(tool, params)["data"], tool)

    snap = records("quote_market_snapshot", {"code_list": [SYMBOL]})
    if len(snap) != 1 or snap[0].get("code") != SYMBOL:
        raise BrokerError("underlying_identity_unconfirmed")
    spot = Decimal(normalize_record("quote_market_snapshot", snap[0])["last_price"])
    # Tomorrow or later keeps this on-demand test away from same-day expiration cutoffs.
    earliest = (observed.astimezone(NY).date() + timedelta(days=1)).isoformat()
    expiries = records(
        "quote_option_expiration_date",
        {"symbol": SYMBOL, "filter_standard": "STANDARD"},
    )
    eligible = sorted(
        r["strike_time"] for r in expiries if r.get("strike_time", "") >= earliest
    )
    if not eligible:
        raise BrokerError("no_unexpired_standard_expiry")
    chain = records(
        "quote_option_chain",
        {
            "symbol": SYMBOL,
            "start": eligible[0],
            "end": eligible[0],
            "filter_standard": "STANDARD",
        },
    )
    calls = sorted(
        [
            normalize_record("quote_option_chain", r)
            for r in chain
            if r.get("option_standard_type") == "STANDARD"
            and r.get("option_type") == "CALL"
            and r.get("strike_time") == eligible[0]
            and r.get("stock_owner") in ("QQQ", SYMBOL)
        ],
        key=lambda r: Decimal(r["strike"]),
    )
    if len(calls) < 2:
        raise BrokerError("no_verified_call_pair")
    lower = min(
        range(len(calls) - 1), key=lambda i: abs(Decimal(calls[i]["strike"]) - spot)
    )
    lo, hi = calls[lower : lower + 2]
    if Decimal(lo["strike"]) >= Decimal(hi["strike"]):
        raise BrokerError("invalid_vertical_strikes")
    legs = [
        {"code": lo["code"], "side": "BUY", "quantity": 1},
        {"code": hi["code"], "side": "SELL", "quantity": 1},
    ]
    combo = records("quote_combo_option_quote", {"combo_list": [{"legs": legs}]})
    quote = combo[0] if len(combo) == 1 else {}
    if (
        quote.get("rsp_code") != 0
        or quote.get("legs") != legs
        or not finite(quote.get("ask_price"))
        or not 0
        < Decimal(str(quote["ask_price"]))
        < Decimal(hi["strike"]) - Decimal(lo["strike"])
    ):
        raise BrokerError("no_valid_indicative_vertical_debit")
    return legs, str(quote["ask_price"])


def probe(conn):
    if conn.auth_status != "authenticated":
        raise BrokerError("authentication_required")
    result = conn.rpc.request(
        "mcpServerStatus/list",
        {
            "threadId": conn.thread,
            "serverName": SERVER,
            "detail": "toolsAndAuthOnly",
            "limit": 1,
        },
    )
    servers = result.get("data", [])
    if (
        len(servers) != 1
        or servers[0].get("httpOrigin") != ORIGIN
        or servers[0].get("name") != SERVER
        or servers[0].get("authStatus") != "oAuth"
    ):
        raise BrokerError("unverified_server_origin")
    advertised = servers[0]["tools"]
    checks = {}
    observed = datetime.now(UTC)
    reader = Reader(conn, provenance="authenticated_mcp")

    def once(tool, args, validate):
        if tool not in EXTRA or set(args) != EXTRA[tool] or tool not in advertised:
            raise BrokerError("unexpected_tool_or_parameters")
        schema = advertised[tool]["inputSchema"]
        params = set(schema.get("properties", {}))
        if not set(args) <= params or not set(schema.get("required", ())) <= set(args):
            raise BrokerError("input_schema_changed")
        try:
            answer = decode(
                conn.rpc.request(
                    "mcpServer/tool/call",
                    {
                        "threadId": conn.thread,
                        "server": SERVER,
                        "tool": tool,
                        "arguments": args,
                    },
                )
            )
            flags = validate(answer)
            checks[tool] = {"status": "verified_read", **flags}
        except BrokerError as e:
            checks[tool] = {"status": e.code}
            if e.code == "authentication_required":
                raise

    def quotes(data, wrapper):
        ordered = data.get(wrapper) if isinstance(data, dict) else data
        if (
            not isinstance(ordered, list)
            or len(ordered) != 1
            or ordered[0].get("code") != SYMBOL
        ):
            raise BrokerError("symbol_or_response_shape_unconfirmed")
        return ordered[0]

    def state(data):
        row = quotes(data, "market_state_list")
        return {
            "recognized_market_state": row.get("market_state") not in (None, "", "NONE")
        }

    def stock(data):
        row = quotes(data, "quote_list")
        return {
            "positive_last_price": finite(row.get("last_price"))
            and Decimal(str(row["last_price"])) > 0,
            "provider_date_and_time_present": bool(
                row.get("data_date") and row.get("data_time")
            ),
        }

    once("quote_market_state", {"code_list": [SYMBOL], "is_contain_ba": True}, state)
    once("quote_stock_quote", {"code_list": [SYMBOL]}, stock)
    try:
        legs, debit = select_calls(reader, observed)
    except BrokerError as e:
        for name in ("quote_option_volatility", "account_combo_trading_info"):
            checks[name] = {"status": e.code}
        return {"recorded_at": observed.isoformat(), "checks": checks}

    def vol(data):
        items = data.get("item_list") if isinstance(data, dict) else None
        if not isinstance(items, list):
            raise BrokerError("unexpected_volatility_schema")
        return {
            "nonempty": bool(items),
            "timestamp_iv_and_hv_present": any(
                r.get("timestamp") is not None
                and finite(r.get("implied_volatility"))
                and finite(r.get("history_volatility"))
                for r in items
            ),
        }

    once(
        "quote_option_volatility",
        {"symbol": legs[0]["code"], "query_time_period": 1, "hv_time_period": 30},
        vol,
    )
    accts = rows(
        reader.read("account_authorized_trd_accs", {})["data"],
        "account_authorized_trd_accs",
    )
    if len(accts) != 1:
        raise BrokerError("explicit_account_selection_required")
    aid = normalize_record("account_authorized_trd_accs", accts[0])["acc_id"]
    info = {
        "option_strategy": "VerticalSpread",
        "underlying_symbol": "QQQ",
        "leg_infos": [
            {"leg_code": leg["code"], "leg_side": leg["side"], "leg_ratio_qty": "1"}
            for leg in legs
        ],
    }

    def preview(data):
        if not isinstance(data, dict) or not any(
            k in data
            for k in ("option_buying_power", "buying_power_decrease", "margin_previews")
        ):
            raise BrokerError("unexpected_preview_schema")
        return {
            "buying_power_field_numeric": finite(data.get("option_buying_power")),
            "buying_power_change_numeric": finite(data.get("buying_power_decrease")),
            "margin_preview_rows_present": bool(data.get("margin_previews")),
            "order_or_option_approval_verified": False,
            "order_submitted": False,
        }

    once(
        "account_combo_trading_info",
        {
            "acc_id": aid,
            "multi_leg_info": info,
            "price": debit,
            "qty": "1",
            "side": "BUY",
        },
        preview,
    )
    return {
        "recorded_at": observed.isoformat(),
        "checks": checks,
        "preview_basis": "one_unexpired_standard_QQQ_debit_vertical_at_observed_indicative_ask",
        "raw_data_retained": False,
    }


if __name__ == "__main__":
    with CodexMCP() as connection:
        print(json.dumps(probe(connection), sort_keys=True))
