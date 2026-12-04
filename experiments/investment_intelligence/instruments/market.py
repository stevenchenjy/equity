"""Memory-only authenticated observations. No raw response cache or order transport."""

from collections import Counter
from datetime import UTC, date, datetime, time, timedelta
from functools import partial
import json
from time import monotonic

from experiments.operational_integration.broker.adapter import (
    NY,
    Reader,
    decode,
    normalize_record,
    rows,
    venue_books,
)
from experiments.operational_integration.broker.transport import (
    ORIGIN,
    SERVER,
    BrokerError,
)
from experiments.phase_vi.execution.calendar_clock import (
    EARLY,
    latest_completed,
    session,
    stamp,
)

from .economics import PRODUCTS, number, realized_vol


class MeteredTransport:
    """Count actual eligible tool invocations, including the existing reader's retries."""

    def __init__(self, conn, deadline):
        self.conn = conn
        self.tools = conn.tools
        self.auth_status = conn.auth_status
        self.deadline = deadline
        self.attempts = Counter()

    def call(self, tool, params):
        if monotonic() >= self.deadline:
            raise BrokerError("sample_deadline")
        if tool in self.tools and self.auth_status == "authenticated":
            self.attempts[tool] += 1
        response = self.conn.call(tool, params)
        if tool.startswith("quote_"):
            classify_quote_permission(response)
        return response


def classify_quote_permission(response):
    """Recognize the documented denial/partial entitlement without retaining payloads."""
    if not isinstance(response, dict):
        return
    value = response.get("structuredContent")
    if value is None:
        content = response.get("content")
        if (
            not isinstance(content, list)
            or len(content) != 1
            or not isinstance(content[0], dict)
        ):
            return
        raw = content[0].get("text")
        if not isinstance(raw, str) or not any(
            token in raw for token in ("permission_denied", '"skipped"', "-9")
        ):
            return
        try:
            value = json.loads(raw)
        except (TypeError, ValueError):
            return
    if not isinstance(value, dict):
        return
    error = value.get("error") or {}
    if (
        value.get("ret_code") == -9
        or isinstance(error, dict)
        and error.get("code") == "permission_denied"
    ):
        raise BrokerError("permission_denied")
    for payload in (value, value.get("data"), value.get("d")):
        if isinstance(payload, dict) and payload.get("skipped"):
            raise BrokerError("partial_provider_response")


class TimedReader(Reader):
    """Bound subsequent requests across all symbols, including rate-limit retries."""

    def __init__(self, transport, seconds=50):
        self.deadline = monotonic() + seconds
        super().__init__(
            MeteredTransport(transport, self.deadline), provenance="authenticated_mcp"
        )
        self.reads = Counter()
        self.successes = Counter()
        self.failures = Counter()
        self.stop_reason = None

    def read(self, tool, params):
        if monotonic() >= self.deadline:
            self.stop_reason = "sample_deadline"
        if self.stop_reason:
            raise BrokerError(self.stop_reason)
        try:
            self.reads[tool] += 1
            result = super().read(tool, params)
            self.successes[tool] += 1
            return result
        except BrokerError as exc:
            self.failures[exc.code] += 1
            if exc.code in (
                "sample_deadline",
                "transport_timeout",
                "transport_unavailable",
                "authentication_required",
            ):
                self.stop_reason = exc.code
            raise


def clock():
    return datetime.now(UTC).isoformat()


def session_label(at):
    t = stamp(at).astimezone(NY)
    d = t.date()
    if not session(d):
        return "no_regular_session"
    close = time(13 if str(d) in EARLY else 16)
    return (
        "pre_market"
        if t.time() < time(9, 30)
        else "regular_session"
        if t.time() <= close
        else "after_regular_close"
    )


def safe(fn, issues, context):
    try:
        return fn()
    except BrokerError as e:
        reason = e.code
    except (KeyError, ValueError, IndexError, TypeError, ArithmeticError):
        reason = "invalid_or_unrecognized_response"
    issues[context] = reason
    return None


def list_read(r, tool, args):
    rec = r.read(tool, args)
    return rec["received_at"], rows(rec["data"], tool)


def snapshot_batch(r, names):
    at, values = list_read(
        r, "quote_market_snapshot", {"code_list": ["US." + s for s in names]}
    )
    out = {}
    for item in values:
        key = item.get("code", "").removeprefix("US.")
        if key not in names or key in out:
            raise BrokerError("snapshot_symbol_binding_failed")
        # Zero last trade does not preclude a valid book on an untraded option.
        rawtime = item.get("update_time")
        asof = (
            datetime.fromtimestamp(rawtime / 1000, UTC).isoformat()
            if type(rawtime) is int and rawtime > 0
            else None
        )
        if asof and stamp(asof) > stamp(at):
            raise BrokerError("future_provider_snapshot")
        out[key] = {"received_at": at, "asof": asof, "raw": item}
    return out


def contract_snapshots(reader, groups, issues):
    if not groups:
        return {}, 0
    names = [n for group in groups.values() for n in group]
    result = safe(partial(snapshot_batch, reader, names), issues, "contract_snapshots")
    if result is not None:
        return result, len(groups) - 1
    # A skipped/denied group must not suppress the other underlyings. Global
    # auth, transport, quota and cooldown failures stay bounded by the reader.
    recoverable = {
        "permission_denied",
        "partial_provider_response",
        "snapshot_symbol_binding_failed",
        "future_provider_snapshot",
        "invalid_provider_response",
    }
    if len(groups) == 1 or issues["contract_snapshots"] not in recoverable:
        return {}, 0
    recovered = {}
    for symbol, contracts in groups.items():
        rows = safe(
            partial(snapshot_batch, reader, contracts),
            issues,
            symbol + "/contract_snapshots",
        )
        if rows:
            recovered.update(rows)
    return recovered, 0


def book(r, symbol):
    rec = r.read("quote_order_book", {"code": "US." + symbol, "num": 1})
    received = rec["received_at"]
    # A dated stale observation can inform a historical indication, never a firm fill.
    all_books = venue_books(
        rec, "US." + symbol, decision_at=received, max_age_seconds=7 * 86400
    )
    if not all_books:
        raise BrokerError("no_valid_two_sided_venue_book")
    v = min(
        all_books,
        key=lambda b: (-stamp(b["asof"]).timestamp(), b["ask"] - b["bid"], b["venue"]),
    )
    return {
        k: v[k]
        for k in ("bid", "ask", "bid_size", "ask_size", "venue", "asof", "available_at")
    } | {"consolidated_nbbo_verified": False}


def bars(r, s, d):
    rec, series = list_read(
        r,
        "quote_history_kline",
        {
            "symbol": "US." + s,
            "start": str(d - timedelta(days=45)),
            "end": str(d),
            "num": 46,
            "ktype": 2,
            "autype": 0,
            "extended_time": 0,
        },
    )
    closes = {}
    for item in series:
        v = normalize_record("quote_history_kline", item)
        k = datetime.strptime(str(v["date"]), "%Y%m%d").date()
        if (
            k in closes
            or k > d
            or not session(k)
            or stamp(v["asof"]).astimezone(NY).date() != k
        ):
            raise BrokerError("historical_session_binding_failed")
        closes[k] = float(v["close"])
    if not closes:
        raise BrokerError("no_session_close")
    last = max(closes)
    return {
        "price": closes[last],
        "date": str(last),
        "asof": datetime.combine(
            last, time(13 if str(last) in EARLY else 16), NY
        ).isoformat(),
        "received_at": rec,
        "sessions": len(closes),
        "annualized_realized_vol": realized_vol(
            [v for _, v in sorted(closes.items())][-21:]
        ),
        "last_expected_session_matches": last == d,
        "price_basis": "unadjusted regular-session daily close; vendor finality unflagged",
    }


def select_chain(r, s, spot, oday):
    exp_at, raw_exp = list_read(
        r,
        "quote_option_expiration_date",
        {"symbol": "US." + s, "filter_standard": "STANDARD"},
    )
    expiries = []
    for x in raw_exp:
        d = date.fromisoformat(x["strike_time"])
        days = (d - oday).days
        if 7 <= days <= 60:
            expiries.append(d)
    if not expiries:
        raise BrokerError("no_standard_expiry_7_to_60_days")
    expiry = min(expiries, key=lambda d: (abs((d - oday).days - 30), d))
    chain_at, chain = list_read(
        r,
        "quote_option_chain",
        {
            "symbol": "US." + s,
            "start": str(expiry),
            "end": str(expiry),
            "filter_standard": "STANDARD",
        },
    )
    ls = [
        normalize_record("quote_option_chain", v)
        for v in chain
        if v.get("stock_owner") in (s, "US." + s)
        and v.get("option_standard_type") == "STANDARD"
        and v.get("strike_time") == str(expiry)
        and v.get("option_type") in ("CALL", "PUT")
    ]
    calls = sorted(
        (v for v in ls if v["option_type"] == "CALL"), key=lambda v: float(v["strike"])
    )
    puts = [v for v in ls if v["option_type"] == "PUT"]
    if len(calls) < 2 or not puts:
        raise BrokerError("required_same_expiry_contracts_unavailable")
    idx = min(
        range(len(calls) - 1), key=lambda j: abs(float(calls[j]["strike"]) - spot)
    )
    low = calls[idx]
    high = min(
        (v for v in calls[idx + 1 :] if float(v["strike"]) > float(low["strike"])),
        key=lambda v: abs(float(v["strike"]) - 1.05 * spot),
    )
    put = min(puts, key=lambda v: abs(float(v["strike"]) - 0.95 * spot))
    return {
        "expiry": str(expiry),
        "days_to_expiry": (expiry - oday).days,
        "expirations_received_at": exp_at,
        "chain_received_at": chain_at,
        "selection": "Standard 7–60 DTE, nearest 30 days. ATM call, approximately 5% OTM higher call and 5% OTM put.",
    }, [low, high, put]


def option_row(term, snapshot, venue):
    name = term["code"].removeprefix("US.")
    p = snapshot["raw"]
    m = number(p.get("option_contract_multiplier"))
    size = number(p.get("option_contract_size"))
    strike = float(term["strike"])
    reported = number(p.get("option_strike_price"))
    if (
        not p.get("option_valid")
        or not m
        or not m.is_integer()
        or size != m
        or abs(strike - (reported or 0)) > 0.0001
        or not snapshot.get("asof")
    ):
        raise BrokerError("contract_identity_or_multiplier_unconfirmed")
    q = {
        k: number(p.get(k))
        for k in (
            "delta",
            "gamma",
            "theta",
            "vega",
            "volume",
            "option_open_interest",
            "option_implied_volatility",
        )
    }
    iv = q["option_implied_volatility"]
    ask = venue["ask"] if venue else number(p.get("ask_price"))
    bid = venue["bid"] if venue else number(p.get("bid_price"))
    return {
        "code": name,
        "underlying": term["stock_owner"].removeprefix("US."),
        "kind": term["option_type"].lower(),
        "style": p.get("option_area_type"),
        "standard": True,
        "suspension": p.get("suspension"),
        "security_status": p.get("sec_status"),
        "expiry": term["expiry"],
        "strike": strike,
        "multiplier": int(m),
        "ask": ask,
        "bid": bid,
        "bid_size": venue["bid_size"] if venue else None,
        "ask_size": venue["ask_size"] if venue else None,
        "venue": venue["venue"] if venue else "snapshot_unspecified",
        "asof": venue["asof"] if venue else snapshot["asof"],
        "received_at": venue["available_at"] if venue else snapshot["received_at"],
        "snapshot_asof": snapshot["asof"],
        "snapshot_received_at": snapshot["received_at"],
        "open_interest": q["option_open_interest"],
        "iv_decimal": iv / 100 if iv is not None and iv > 0 else None,
        "iv_units_assumption": "Provider displayed percentage points; divided by 100 for European model.",
        "firm_size_source": bool(venue),
        **q,
    }


def provider_sessions(reader, names):
    """Use the specifically authorized market-state read for all requested symbols."""
    tool = "quote_market_state"
    conn = reader.transport.conn
    params = {"code_list": ["US." + s for s in names], "is_contain_ba": True}
    if reader.stop_reason or monotonic() >= reader.deadline:
        raise BrokerError(reader.stop_reason or "sample_deadline")
    dedicated = getattr(conn, "transport_name", None) == "dedicated_moomoo_mcp"
    if not dedicated:
        directory = conn.rpc.request(
            "mcpServerStatus/list",
            {
                "threadId": conn.thread,
                "serverName": SERVER,
                "detail": "toolsAndAuthOnly",
                "limit": 1,
            },
        )
        servers = directory.get("data", [])
        if (
            len(servers) != 1
            or servers[0].get("httpOrigin") != ORIGIN
            or servers[0].get("name") != SERVER
        ):
            raise BrokerError("unverified_server_origin")
        if servers[0].get("authStatus") != "oAuth":
            raise BrokerError("authentication_required")
        schema = servers[0].get("tools", {}).get(tool, {}).get("inputSchema", {})
        if not set(params) <= schema.get("properties", {}).keys() or not set(
            schema.get("required", ())
        ) <= set(params):
            raise BrokerError("missing_or_changed_market_state_tool")
    if monotonic() >= reader.deadline:
        raise BrokerError("sample_deadline")
    reader.reads[tool] += 1
    reader.transport.attempts[tool] += 1
    try:
        response = (
            conn.market_sessions(params)
            if dedicated
            else conn.rpc.request(
                "mcpServer/tool/call",
                {
                    "threadId": conn.thread,
                    "server": SERVER,
                    "tool": tool,
                    "arguments": params,
                },
            )
        )
        classify_quote_permission(response)
        payload = decode(response)
    except BrokerError as exc:
        reader.failures[exc.code] += 1
        raise
    received = clock()
    reader.successes[tool] += 1
    if not isinstance(payload, dict) or not isinstance(
        payload.get("market_state_list"), list
    ):
        raise BrokerError("invalid_market_state_response")
    result = {}
    for row in payload["market_state_list"]:
        symbol = row.get("code", "").removeprefix("US.")
        if symbol not in names or symbol in result:
            raise BrokerError("market_state_symbol_binding_failed")
        sections = row.get("trade_section") or []
        instant = stamp(received).timestamp()
        active_sections = [
            x.get("trade_section_type")
            for x in sections
            if isinstance(x, dict)
            and type(x.get("begin_timestamp")) is int
            and type(x.get("end_timestamp")) is int
            and x["begin_timestamp"] <= instant < x["end_timestamp"]
        ]
        result[symbol] = {
            "state": row.get("market_state"),
            "regular_section_active": any(k in (12, 21, 22) for k in active_sections)
            if active_sections
            else None,
            "date": row.get("time_date"),
            "received_at": received,
        }
    return result


def combo_quotes(reader, groups, issues):
    """Bind by exact echoed legs. A provider can reorder a batch or reject one spread."""

    def query(orders):
        return list_read(
            reader,
            "quote_combo_option_quote",
            {"combo_list": [{"legs": legs} for legs in orders]},
        )

    if not groups:
        return {}, 0
    sample = safe(partial(query, groups.values()), issues, "combo_quotes")
    saved = max(0, len(groups) - 1)
    if sample is None:
        # Mixed permissions can make the whole batch partial. Isolate just those failures.
        if len(groups) < 2 or issues["combo_quotes"] not in {
            "partial_provider_response",
            "permission_denied",
            "invalid_provider_response",
        }:
            return {}, 0
        received = {
            s: safe(partial(query, [legs]), issues, s + "/combo")
            for s, legs in groups.items()
        }
        saved = 0
    else:
        received = dict.fromkeys(groups, sample)
    out = {}
    for symbol, order in groups.items():
        reply = received[symbol]
        if reply is None:
            continue
        at, quotes = reply
        matched = [q for q in quotes if q.get("legs") == order]
        tag = symbol + "/combo"
        if len(matched) != 1:
            issues[tag] = "unmatched_combo"
            continue
        q = matched[0]
        if q.get("rsp_code") != 0:
            issues[tag] = (
                "permission_denied" if q.get("rsp_code") == -9 else "combo_rejected"
            )
            continue
        out[symbol] = {
            "ask": number(q.get("ask_price")),
            "bid": number(q.get("bid_price")),
            "bid_size": number(q.get("bid_volume")),
            "ask_size": number(q.get("ask_volume")),
            "received_at": at,
            "exchange_asof": None,
            "firm_atomic_verified": False,
        }
    return out, saved


def collect(conn, symbols):
    reader = TimedReader(conn)
    issues = {}
    t0 = clock()
    d = latest_completed(t0)
    oday = stamp(t0).astimezone(NY).date()
    full = sorted(
        {*symbols, *[info[0] for s in symbols for info in PRODUCTS.get(s, {}).values()]}
    )
    snaps = (
        safe(lambda: snapshot_batch(reader, full), issues, "underlying_snapshots") or {}
    )
    assets = {}
    opts = {}
    margins = {}
    limits = {}
    for s in full:
        snap = snaps.get(s)
        b = (
            safe(partial(book, reader, s), issues, s + "/book")
            if s not in symbols
            else None
        )
        regular = safe(partial(bars, reader, s, d), issues, s + "/regular_closes")
        mark = number(snap["raw"].get("last_price")) if snap else None
        if mark and mark > 0 and snap["asof"]:
            assets[s] = {
                "mark": mark,
                "asof": snap["asof"],
                "received_at": snap["received_at"],
                "mark_basis": "broker_snapshot_last_price",
                "snapshot_session_field": snap["raw"].get("data_date"),
                "suspension": snap["raw"].get("suspension"),
                "security_status": snap["raw"].get("sec_status"),
                "after_hours_quote_field": number(snap["raw"].get("after_price")),
                "regular_close": regular,
                "book": b,
            }
        elif regular:
            assets[s] = {
                "mark": regular["price"],
                "asof": regular["asof"],
                "received_at": regular["received_at"],
                "mark_basis": "last_completed_regular_close",
                "regular_close": regular,
                "book": b,
            }

    def accounts():
        return [
            normalize_record("account_authorized_trd_accs", a)
            for a in list_read(reader, "account_authorized_trd_accs", {})[1]
        ]

    accounts = safe(accounts, issues, "account_visibility") or []
    if len(accounts) == 1:
        a = accounts[0]
        tm, rs = safe(
            lambda: list_read(
                reader,
                "trading_margin_ratio",
                {
                    "security_firm": a["security_firm"],
                    "codes": ",".join("US." + s for s in symbols),
                },
            ),
            issues,
            "margin_terms",
        ) or (None, [])
        margins = {
            v["code"].removeprefix("US."): {**v, "received_at": tm}
            for v in rs
            if v.get("code", "").removeprefix("US.") in symbols
        }
        for s in symbols:
            if s in assets:
                val = safe(
                    partial(
                        reader.read,
                        "account_trading_info",
                        {
                            "acc_id": a["acc_id"],
                            "code": "US." + s,
                            "order_type": "LIMIT",
                            "price": str(assets[s]["mark"]),
                        },
                    ),
                    issues,
                    s + "/account_limits",
                )
                limits[s] = (
                    {
                        "received_at": val["received_at"],
                        "data": {
                            k: number(val["data"].get(k))
                            for k in (
                                "max_cash_buy",
                                "max_cash_and_margin_buy",
                                "max_sell_short",
                                "max_buy_back",
                            )
                        },
                    }
                    if val and isinstance(val["data"], dict)
                    else {}
                )
    selected = {}
    for s in symbols:
        if s not in assets:
            continue
        sel = safe(
            partial(select_chain, reader, s, assets[s]["mark"], oday),
            issues,
            s + "/chain",
        )
        if sel:
            selected[s] = sel
    # Batch contracts for all subjects; individual venue books are still read for each leg.
    groups = {
        s: [v["code"].removeprefix("US.") for v in terms]
        for s, (_, terms) in selected.items()
    }
    quotes, saved = contract_snapshots(reader, groups, issues)
    market_states = (
        safe(
            partial(
                provider_sessions,
                reader,
                [*symbols, *(n for names in groups.values() for n in names)],
            ),
            issues,
            "provider_market_states",
        )
        or {}
    )
    for s in symbols:
        underlying_book = safe(partial(book, reader, s), issues, s + "/book")
        if s in assets:
            assets[s]["book"] = underlying_book
        if s not in selected:
            continue
        meta, terms = selected[s]
        names = [v["code"].removeprefix("US.") for v in terms]
        legs = {}
        for role, term, name in zip(
            ("call", "higher_call", "put"), terms, names, strict=True
        ):
            if not quotes.get(name):
                issues[s + "/" + role + "_contract"] = "missing_contract_snapshot"
                continue
            venue = safe(partial(book, reader, name), issues, s + "/" + role + "_book")
            leg = safe(
                partial(option_row, term, quotes[name], venue),
                issues,
                s + "/" + role + "_contract",
            )
            if leg:
                legs[role] = leg
        opts[s] = {**meta, "legs": legs}
    orders = {
        s: [
            {"code": "US." + opt["legs"][role]["code"], "side": side, "quantity": 1}
            for role, side in (("call", "BUY"), ("higher_call", "SELL"))
        ]
        for s, opt in opts.items()
        if {"call", "higher_call"} <= opt["legs"].keys()
    }
    combos, combo_saved = combo_quotes(reader, orders, issues)
    for s, opt in opts.items():
        opt["combo"] = combos.get(s)
    completed = clock()
    for v in assets.values():
        if v.get("book"):
            v["book"]["fresh_at_completion"] = (
                0 <= (stamp(completed) - stamp(v["book"]["asof"])).total_seconds() <= 5
            )
    for v in opts.values():
        for leg in v["legs"].values():
            leg["fresh_at_completion"] = (
                leg["firm_size_source"]
                and 0 <= (stamp(completed) - stamp(leg["asof"])).total_seconds() <= 5
            )
    return {
        "assets": assets,
        "market_states": market_states,
        "provenance": "authenticated_mcp",
        "request_telemetry": {
            "business_tool_attempts": sum(reader.transport.attempts.values()),
            "attempts_by_tool": dict(reader.transport.attempts),
            "logical_reads": sum(reader.reads.values()),
            "successful_reads": sum(reader.successes.values()),
            "failed_reads_by_code": dict(reader.failures),
            "processing_issues_by_code": dict(Counter(issues.values())),
            "contract_snapshot_requests_saved_by_batch": saved,
            "combo_requests_saved_by_batch": combo_saved,
            "model_calls": 0,
        },
        "options": opts,
        "margins": margins,
        "limits": limits,
        "sample_started_at": t0,
        "completed_at": completed,
        "session": session_label(completed),
        "issues": issues,
        "auth_status": "authentication_required"
        if reader.auth_lost
        else conn.auth_status,
    }
