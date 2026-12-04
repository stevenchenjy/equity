"""Run deterministic account/market reads and write private snapshots plus sanitized health."""

import argparse
import fcntl
import json
import os
import stat
import tempfile
from datetime import date, datetime, timedelta
from decimal import Decimal
from hashlib import sha256
from pathlib import Path

from experiments.phase_vi.execution.calendar_clock import session, stamp

from .adapter import (
    NY,
    Reader,
    canonical,
    normalize_record,
    now,
    rows,
    symbol_check,
    time_windows,
    venue_books,
)
from .transport import PARAMS, BrokerError, CodexMCP

HOME = Path.home() / "Library/Application Support/EquityBrokerResearch"
REPO = Path(__file__).resolve().parents[3]


def private_directory(path):
    path = Path(path).expanduser()
    if (
        not path.is_absolute()
        or path.resolve().is_relative_to(REPO)
        or any(p.is_symlink() for p in [path, *path.parents])
        or any((p / ".git").exists() for p in [path, *path.parents])
    ):
        raise ValueError("use a private absolute destination outside a checkout")
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    st = path.stat()
    if st.st_uid != os.getuid() or stat.S_IMODE(st.st_mode) & 0o077:
        raise ValueError("private directory requires owner-only permissions")
    return path


def write_private(path, filename, data):
    dest = path / filename
    if dest.is_symlink():
        raise ValueError("unsafe private output")
    handle, name = tempfile.mkstemp(dir=path, prefix=".receipt-")
    try:
        with os.fdopen(handle, "wb") as f:
            f.write(canonical(data) + b"\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(name, dest)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def preserve_vintage(root, raw):
    vintages = private_directory(root / "vintages")
    digest = sha256(raw).hexdigest()
    target = vintages / (digest + ".json")
    handle, name = tempfile.mkstemp(dir=vintages, prefix=".vintage-")
    try:
        with os.fdopen(handle, "wb") as f:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
            os.fchmod(f.fileno(), 0o400)
        try:
            os.link(name, target)
        except FileExistsError:
            if target.is_symlink() or sha256(target.read_bytes()).hexdigest() != digest:
                raise ValueError("private vintage conflict")
    finally:
        os.unlink(name)
    return digest


def save_health(dest, output):
    lock = os.open(dest / ".health-lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with os.fdopen(lock, "a") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        path = dest / "health.json"
        prior = (
            json.loads(path.read_text())
            if path.is_file() and not path.is_symlink()
            else {}
        )
        confirmed = dict(prior.get("last_verified_read_at", {}))
        for key, value in output["capability_status"].items():
            if value == "verified_read":
                confirmed[key] = output["recorded_at"]
        output["last_verified_read_at"] = confirmed
        if prior.get("transport") == output.get("transport"):
            for field in ("quote_book_as_of", "probe_status"):
                if prior.get(field) is not None:
                    output.setdefault(field, prior[field])
        write_private(dest, "health.json", output)


def snapshot(reader, tool, args):
    rec = reader.read(tool, args)
    if tool in ("account_funds", "account_trading_info", "account_order_fees"):
        if not isinstance(rec["data"], dict):
            raise BrokerError("invalid_provider_response")
        normalized = rec["data"]
    else:
        normalized = [normalize_record(tool, r) for r in rows(rec["data"], tool)]
    return {
        "received_at": rec["received_at"],
        "payload_sha256": rec["payload_sha256"],
        "rows": normalized,
    }


def capture(fn):
    try:
        return fn()
    except BrokerError as exc:
        return {"complete": False, "status": exc.code}


def account_sync(reader, start, end, *, fee_limit=30):
    recorded = datetime.fromisoformat(reader.clock_now())
    windows = list(time_windows(start, end, recorded))
    account_list = snapshot(reader, "account_authorized_trd_accs", {})
    if len(account_list["rows"]) > 50:
        raise BrokerError("account_count_review")
    out = {
        "schema_version": 1,
        "recorded_at": recorded.isoformat(),
        "source": "authenticated_mcp"
        if reader.provenance == "authenticated_mcp"
        else "fixture",
        "range_start_et": start.isoformat(),
        "range_end_et": end.isoformat(),
        "history_market": "US",
        "accounts": [],
        "complete_history": True,
        "coverage": "US orders/fills, broker cash journal; account/position/funds are current observations, historical NAV unavailable.",
    }
    for account in account_list["rows"]:
        aid = account["acc_id"]
        args = {"acc_id": aid}
        record = {
            "account": account,
            "funds": capture(
                lambda a=args: snapshot(
                    reader, "account_funds", {**a, "currency": "USD"}
                )
            ),
            "positions": capture(
                lambda a=args: snapshot(reader, "account_positions", a)
            ),
            "history": {},
            "order_fees": {},
        }
        for tool in (
            "account_cash_logs",
            "account_fills_history",
            "account_orders_history",
        ):
            sections = []
            for lower, upper in windows:
                times = (
                    {"begin_time": lower, "end_time": upper}
                    if tool == "account_cash_logs"
                    else {"start": str(lower), "end": str(upper), "trd_market": "US"}
                )
                request = {**args, **times, "page_size": 20}
                res = capture(lambda t=tool, a=request: reader.paged(t, a))
                res.update(start_us=lower, end_us=upper)
                sections.append(res)
                if not res["complete"]:
                    out["complete_history"] = False
                    if res["status"] in (
                        "quota_exhausted",
                        "permission_denied",
                        "authentication_required",
                        "missing",
                        "throttled",
                    ):
                        break
            record["history"][tool] = sections
        ids = sorted(
            {
                row["order_id"]
                for page in record["history"]["account_fills_history"]
                for row in page.get("rows", [])
                if row.get("order_id")
            }
        )
        record["fee_coverage"] = {
            "requested": min(fee_limit, len(ids)),
            "distinct_filled_orders": len(ids),
            "complete": len(ids) <= fee_limit,
        }
        for oid in ids[:fee_limit]:
            fee = capture(
                lambda o=oid, a=args: snapshot(
                    reader, "account_order_fees", {**a, "order_id": o}
                )
            )
            record["order_fees"][oid] = fee
            if "status" in fee:
                record["fee_coverage"]["complete"] = False
                if fee["status"] in (
                    "quota_exhausted",
                    "permission_denied",
                    "authentication_required",
                    "missing",
                    "throttled",
                ):
                    break
        out["accounts"].append(record)
    return out


def indicative_vertical(legs, contracts, snapshots, combo):
    unavailable = {
        "conditional_expiry_payoff_computed": False,
        "per_share_net_delta_computed": False,
        "firm_atomic_execution_verified": False,
    }
    if len(contracts) != 2 or len(snapshots) != 2 or len(combo) != 1:
        return unavailable
    labels = [a["code"] for a in legs]
    by_symbol = {v.get("code"): v for v in snapshots}
    row = combo[0]
    if (
        set(labels) != set(by_symbol)
        or row.get("rsp_code", row.get("rspCode")) != 0
        or row.get("legs") != legs
    ):
        return unavailable
    if not all(
        contract.get("option_standard_type") == "STANDARD"
        and contract.get("option_type") == "CALL"
        for contract in contracts
    ):
        return unavailable
    if contracts[0]["expiry"] != contracts[1]["expiry"] or contracts[0].get(
        "stock_owner"
    ) != contracts[1].get("stock_owner"):
        return unavailable
    try:
        lower, upper = (Decimal(c["strike"]) for c in contracts)
        multipliers = {
            Decimal(str(by_symbol[k]["option_contract_multiplier"])) for k in labels
        }
        if len(multipliers) != 1:
            return unavailable
        multiplier = multipliers.pop()
        debit = Decimal(str(row["ask_price"]))
        qty = Decimal(str(row["ask_volume"]))
        if not (multiplier > 0 and qty >= 1 and 0 < debit < upper - lower):
            return unavailable
        max_loss = debit * multiplier
        max_gain = (upper - lower - debit) * multiplier
        deltas = [Decimal(str(by_symbol[k]["delta"])) for k in labels]
        net_delta = deltas[0] - deltas[1]
        return {
            "conditional_expiry_payoff_computed": max_loss > 0 and max_gain > 0,
            "per_share_net_delta_computed": all(0 <= d <= 1 for d in deltas)
            and -1 <= net_delta <= 1,
            "firm_atomic_execution_verified": False,
            "assumes_standard_deliverable_and_holds_to_expiry": True,
        }
    except (KeyError, ValueError, ArithmeticError):
        return unavailable


def quote_probe(reader, symbol):
    symbol_check(symbol)
    today = datetime.fromisoformat(reader.clock_now()).astimezone(NY).date()
    records = {}
    checks = {}

    def run(tool, args, label=None):
        label = label or tool
        try:
            rec = reader.read(tool, args)
            if tool == "quote_order_book":
                normalized = venue_books(
                    rec, args["code"], decision_at=rec["received_at"]
                )
            elif tool == "account_trading_info":
                normalized = rec["data"]
            else:
                normalized = [
                    normalize_record(tool, r) for r in rows(rec["data"], tool)
                ]
            if tool in ("quote_market_snapshot", "quote_stock_basicinfo") and {
                r.get("code") for r in normalized
            } != set(args["code_list"]):
                raise BrokerError("symbol_mismatch")
            rec["normalized"] = normalized
            records[label] = rec
            checks[label] = {
                "status": "verified_read"
                if reader.provenance == "authenticated_mcp"
                else "simulated_read",
                "nonempty": bool(normalized),
            }
            if tool == "quote_market_snapshot":
                age = [
                    (
                        datetime.fromisoformat(rec["received_at"])
                        - datetime.fromisoformat(r["asof"])
                    ).total_seconds()
                    for r in normalized
                ]
                checks[label]["all_prices_within_60_seconds"] = bool(age) and all(
                    0 <= x <= 60 for x in age
                )
            if tool == "quote_order_book":
                checks[label].update(
                    fresh_venue_book=bool(normalized), consolidated_nbbo_verified=False
                )
            return normalized
        except BrokerError as exc:
            checks[label] = {"status": exc.code}
            return []

    run("quote_market_snapshot", {"code_list": [symbol]})
    run("quote_stock_basicinfo", {"code_list": [symbol]})
    run("quote_order_book", {"code": symbol, "num": 1})
    run(
        "quote_history_kline",
        {
            "symbol": symbol,
            "start": str(today - timedelta(days=12)),
            "end": str(today),
            "ktype": 2,
            "autype": 0,
            "num": 12,
            "extended_time": 0,
        },
    )
    expiries = run(
        "quote_option_expiration_date",
        {"symbol": symbol, "filter_standard": "STANDARD"},
    )
    dates = sorted(
        {
            r.get("strike_time", r.get("strikeTime", ""))
            for r in expiries
            if isinstance(r.get("strike_time", r.get("strikeTime")), str)
            and r.get("strike_time", r.get("strikeTime")) >= str(today)
        }
    )
    if dates:
        chain = run(
            "quote_option_chain",
            {
                "symbol": symbol,
                "start": dates[0],
                "end": dates[0],
                "filter_standard": "STANDARD",
            },
        )
        spot = records.get("quote_market_snapshot", {}).get("normalized", [])
        calls = sorted(
            [
                r
                for r in chain
                if r.get("option_type", r.get("optionType")) in ("CALL", "Call", "call")
                and r["expiry"] == dates[0]
            ],
            key=lambda x: Decimal(x["strike"]),
        )
        if spot and len(calls) >= 2:
            index = min(
                range(len(calls) - 1),
                key=lambda i: abs(
                    Decimal(calls[i]["strike"]) - Decimal(spot[0]["last_price"])
                ),
            )
            pair = [calls[index]["code"], calls[index + 1]["code"]]
            marks = run("quote_market_snapshot", {"code_list": pair}, "option_snapshot")
            checks["option_snapshot"]["greeks_and_iv_present"] = bool(marks) and all(
                row.get("option_valid")
                and all(
                    row.get(k) is not None
                    for k in (
                        "option_implied_volatility",
                        "delta",
                        "gamma",
                        "theta",
                        "vega",
                    )
                )
                for row in marks
            )
            for i, leg in enumerate(pair):
                run(
                    "quote_order_book",
                    {"code": leg, "num": 1},
                    f"option_leg_{i + 1}_book",
                )
            legs = [
                {"code": pair[0], "side": "BUY", "quantity": 1},
                {"code": pair[1], "side": "SELL", "quantity": 1},
            ]
            combo = run("quote_combo_option_quote", {"combo_list": [{"legs": legs}]})
            checks["quote_combo_option_quote"]["firm_atomic_execution_verified"] = False
            if combo:
                checks["quote_combo_option_quote"]["combo_business_success"] = all(
                    row.get("rsp_code", row.get("rspCode")) == 0 for row in combo
                )
                checks["quote_combo_option_quote"].update(
                    indicative_vertical(
                        legs, [calls[index], calls[index + 1]], marks, combo
                    )
                )
    accounts = capture(lambda: snapshot(reader, "account_authorized_trd_accs", {}))
    if accounts.get("rows"):
        acct = accounts["rows"][0]
        run(
            "trading_margin_ratio",
            {"security_firm": acct["security_firm"], "codes": symbol},
        )
        run(
            "account_trading_info",
            {"acc_id": acct["acc_id"], "code": symbol, "order_type": "LIMIT"},
            "account_buying_limits",
        )
    return {
        "schema_version": 1,
        "recorded_at": reader.clock_now(),
        "symbol": symbol,
        "records": records,
        "checks": checks,
        "archival_rights_verified": False,
        "execution_rights_verified": False,
    }


def health(auth, status, transport="codex_app_server"):
    return {
        "schema_version": 1,
        "recorded_at": now(),
        "auth_status": auth,
        "transport": transport,
        "capability_status": status,
        "private_values_emitted": False,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    for command in ("health", "accounts", "quotes"):
        cmd = sub.add_parser(command)
        cmd.add_argument("--private-dir", type=Path, default=HOME)
        if command == "accounts":
            cmd.add_argument("--start", type=date.fromisoformat, required=True)
            cmd.add_argument("--as-of", type=date.fromisoformat, required=True)
            cmd.add_argument(
                "--fee-limit",
                type=int,
                default=30,
                choices=range(101),
                metavar="0..100",
            )
        if command == "quotes":
            cmd.add_argument("--symbol", default="US.QQQ")
            cmd.add_argument(
                "--archive-entitled",
                action="store_true",
                help="owner has verified rights for the selected private retention",
            )
    args = parser.parse_args()
    dest = private_directory(args.private_dir)
    status = {k: "unverified" for k in PARAMS}
    auth = "unverified"
    summary = {}
    quote_times = {}
    transport = (
        "dedicated_moomoo_mcp"
        if os.environ.get("EQUITY_PUBLISHER_MOOMOO") == "dedicated"
        else "codex_app_server"
    )
    try:
        with CodexMCP() as conn:
            auth = conn.auth_status
            reader = Reader(conn, provenance="authenticated_mcp")
            status = reader.status
            if auth != "authenticated":
                raise BrokerError(auth)
            if args.cmd == "health":
                # Discovery shows a configured OAuth identity. These inexpensive business
                # reads separately establish that the intended grant still works.
                snapshot(reader, "account_authorized_trd_accs", {})
                check = snapshot(
                    reader, "quote_market_snapshot", {"code_list": ["US.QQQ"]}
                )
                if {q.get("code") for q in check["rows"]} != {"US.QQQ"}:
                    raise BrokerError("symbol_mismatch")
                if transport == "dedicated_moomoo_mcp":
                    from experiments.investment_intelligence.instruments.market import (
                        book,
                    )

                    top = book(reader, "QQQ")
                    quote_times["quote_book_as_of"] = top["asof"]
                    cutoff = stamp(top["available_at"])
                    local = cutoff.astimezone(NY)
                    if (
                        session(local.date())
                        and 8 * 60 + 30 <= local.hour * 60 + local.minute < 960
                        and not 0
                        <= (cutoff - stamp(top["asof"])).total_seconds()
                        <= 15 * 60
                    ):
                        raise BrokerError("stale_quote_book")
                summary = {"effective_read_scopes_verified": True}
            elif args.cmd == "accounts":
                data = account_sync(
                    reader, args.start, args.as_of, fee_limit=args.fee_limit
                )
                if reader.auth_lost:
                    raise BrokerError("authentication_required")
                preserve_vintage(dest, canonical(data) + b"\n")
                write_private(dest, "accounts.json", data)
                summary = {
                    "complete_history": data["complete_history"],
                    "extract_written": True,
                }
            elif args.cmd == "quotes":
                data = quote_probe(reader, args.symbol)
                if reader.auth_lost:
                    raise BrokerError("authentication_required")
                summary = {
                    "checks": data["checks"],
                    "market_payload_archived": args.archive_entitled,
                }
                if args.archive_entitled:
                    write_private(dest, "quotes.json", data)
                write_private(dest, "market_capabilities.json", summary)
    except BrokerError as exc:
        summary = {"status": exc.code}
        auth = (
            "authentication_required" if exc.code == "authentication_required" else auth
        )
        if exc.code.startswith("transport_"):
            auth = "transport_unavailable"
    output = health(auth, status, transport) | quote_times
    if args.cmd == "health" and transport == "dedicated_moomoo_mcp":
        output["probe_status"] = summary.get("status", "completed")
    save_health(dest, output)
    print(json.dumps({**output, **summary}, sort_keys=True))
    return int("status" in summary and summary["status"] not in ("authenticated",))


if __name__ == "__main__":
    raise SystemExit(main())
