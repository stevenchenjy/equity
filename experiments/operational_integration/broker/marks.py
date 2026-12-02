"""Private derived US account position values, using broker fills and nominal daily closes."""

import argparse
import fcntl
import json
import os
import re
from collections import defaultdict
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from hashlib import sha256
from pathlib import Path

from experiments.phase_vi.execution.calendar_clock import (
    EARLY,
    latest_completed,
    session,
)
from experiments.phase_vi_hardening.reporting import custody

from .adapter import (
    NY,
    Reader,
    canonical,
    decimal_text,
    normalize_record,
    rows,
    symbol_check,
)
from .collect import HOME, preserve_vintage, private_directory, write_private
from .transport import BrokerError, CodexMCP

ACTIONS = {
    "quote_corporate_actions_dividends": ("dividend_list", "ex_date"),
    "quote_corporate_actions_stock_splits": ("split_list", "ex_date_str"),
    "quote_corporate_actions_rehab": ("rehabs", "ex_div_date"),
}


def day_of(text):
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%b %d, %Y", "%Y%m%d"):
        try:
            return datetime.strptime(str(text), fmt).date()
        except ValueError:
            continue
    raise BrokerError("unrecognized_corporate_action_date")


def date_grid(first, last):
    return [
        first + timedelta(days=i)
        for i in range((last - first).days + 1)
        if session(first + timedelta(days=i))
    ]


def previous(d):
    d -= timedelta(days=1)
    while not session(d):
        d -= timedelta(days=1)
    return d


def bars(reader, symbol, dates):
    symbol_check(symbol)
    prices = {}
    digests = []
    for ix in range(0, len(dates), 225):
        block = dates[ix : ix + 225]
        rec = reader.read(
            "quote_history_kline",
            {
                "symbol": symbol,
                "start": str(block[0]),
                "end": str(block[-1]),
                "ktype": 2,
                "autype": 0,
                "num": len(block) + 1,
                "extended_time": 0,
            },
        )
        digests.append(rec["payload_sha256"])
        for raw in rows(rec["data"], "quote_history_kline"):
            item = normalize_record("quote_history_kline", raw)
            d = day_of(item["date"])
            if (
                d not in block
                or d in prices
                or datetime.fromisoformat(item["asof"]).astimezone(NY).date() != d
            ):
                raise BrokerError("ambiguous_bar_session")
            prices[d] = Decimal(item["close"])
    return prices, {
        "range_start": str(dates[0]),
        "range_end": str(dates[-1]),
        "requested_sessions": len(dates),
        "observed_sessions": len(prices),
        "missing_dates": [str(d) for d in dates if d not in prices],
        "source_page_sha256": digests,
    }


def actions(reader, symbol, first, last):
    events = {}
    meta = {}
    for tool, (wrapper, when) in ACTIONS.items():
        args = {"symbol": symbol}
        args.update({"divi_mode": "exclude_divi"} if tool.endswith("rehab") else {})
        try:
            rec = reader.read(tool, args)
            data = rec["data"].get(wrapper)
            if not isinstance(data, list):
                raise BrokerError("invalid_provider_response")
            filtered = []
            undated = 0
            for event in data:
                if not event.get(when):
                    undated += 1
                    continue
                d = day_of(event[when])
                if first <= d <= last:
                    filtered.append((d, event))
            events[tool] = filtered
            meta[tool] = {
                "status": "verified_read" if not undated else "some_events_undated",
                "source_sha256": rec["payload_sha256"],
                "dates": [str(d) for d, _ in filtered],
                "undated": undated,
            }
        except BrokerError as e:
            meta[tool] = {"status": e.code}
            events[tool] = []
    return events, meta


def us_account(reader, account, cutoff):
    history = account["history"]
    fills = [r for pg in history["account_fills_history"] for r in pg.get("rows", [])]
    cash = [r for pg in history["account_cash_logs"] for r in pg.get("rows", [])]
    positions = account["positions"].get("rows", [])
    tradable = [r for r in fills if r.get("status") == "OK"]
    warnings = []
    if len(tradable) != len(fills):
        warnings.append("nonstandard_fill_status_requires_review")
    if not all(pg.get("complete") for key in history for pg in history[key]):
        warnings.append("incomplete_history")
    if "rows" not in account["positions"]:
        warnings.append("ending_positions_unavailable")
    cash_dates = [
        datetime.strptime(r["created_time"], "%m/%d/%Y %H:%M:%S").date() for r in cash
    ]

    def fill_day(f):
        local = datetime.fromisoformat(f["event_at_utc"]).astimezone(NY)
        day = local.date()
        if local.time() > time(13 if str(day) in EARLY else 16):
            day += timedelta(days=1)
        while not session(day):
            day += timedelta(days=1)
        return day

    starts = cash_dates + [fill_day(f) for f in tradable]
    if not starts:
        raise BrokerError("missing_account_inception")
    first = min(starts)
    dates = date_grid(first, cutoff)
    sids = sorted({r["code"] for r in tradable + positions})
    if not dates:
        raise BrokerError("no_completed_session_in_covered_range")
    if len(sids) > 100:
        raise BrokerError("symbol_count_review")
    moves = defaultdict(lambda: defaultdict(Decimal))
    overnight_transfers = defaultdict(set)
    ending = defaultdict(Decimal)
    after_cutoff = defaultdict(Decimal)
    for pos in positions:
        k = pos["code"]
        n = Decimal(decimal_text(pos["qty"]))
        side = pos.get("position_side")
        if side not in ("SHORT", "LONG") or pos.get("currency") != "USD":
            raise BrokerError("unsupported_position_or_currency")
        ending[k] += -abs(n) if side == "SHORT" else n
    for f in tradable:
        d = fill_day(f)
        side = f["trd_side"]
        size = Decimal(f["qty"])
        if (
            side not in ("BUY", "BUY_BACK", "SELL", "SELL_SHORT")
            or size < 0
            or d < dates[0]
        ):
            raise BrokerError("unsupported_fill_or_session")
        signed = size if side in ("BUY", "BUY_BACK") else -size
        if d > datetime.fromisoformat(f["event_at_utc"]).astimezone(NY).date():
            overnight_transfers[d].add(f["code"])
        if d > cutoff:
            after_cutoff[f["code"]] += signed
        else:
            moves[d][f["code"]] += signed
    market = {}
    sources = {}
    corp = {}
    events_by_symbol = {}
    unpaid = []
    entitlements = []
    unknown_entitlements = []
    for s in sids:
        market[s], sources[s] = bars(reader, s, dates)
        ev, corp[s] = actions(reader, s, first, cutoff)
        events_by_symbol[s] = ev
        if any(z["status"] != "verified_read" for z in corp[s].values()):
            warnings.append("corporate_action_coverage_unconfirmed")
        sources[s]["cash_dividend_dates"] = [
            str(d) for d, _ in ev["quote_corporate_actions_dividends"]
        ]
    qty = defaultdict(Decimal)
    daily = []
    for d in dates:
        for k in sids:
            if qty[k] and str(d) in corp[k]["quote_corporate_actions_stock_splits"].get(
                "dates", []
            ):
                warnings.append("holding_split_requires_deliverable_reconciliation")
            ev = events_by_symbol[k]
            if k in overnight_transfers[d] and any(
                ex == d for ex, _ in ev["quote_corporate_actions_dividends"]
            ):
                warnings.append(
                    "overnight_ex_date_entitlement_requires_broker_trade_date"
                )
                for ex, dividend in ev["quote_corporate_actions_dividends"]:
                    if ex == d:
                        # A timestamp alone cannot distinguish the broker's assigned trade date.
                        payable = (
                            day_of(dividend["dividend_payable_date"])
                            if dividend.get("dividend_payable_date")
                            else date.max
                        )
                        unknown_entitlements.append((d, payable))
            elif qty[k]:
                dividends = [
                    e
                    for event_day, e in ev["quote_corporate_actions_dividends"]
                    if event_day == d
                ]
                for event_day, action in ev["quote_corporate_actions_rehab"]:
                    if event_day == d and (
                        action.get("action_types") != ["DIVIDEND"] or not dividends
                    ):
                        warnings.append(
                            "holding_action_requires_account_reconciliation"
                        )
                for dividend in dividends:
                    if dividend.get("currency") != "USD" or not dividend.get(
                        "dividend_payable_date"
                    ):
                        warnings.append("holding_dividend_terms_unconfirmed")
                        continue
                    payable = day_of(dividend["dividend_payable_date"])
                    gross = qty[k] * Decimal(
                        decimal_text(dividend["dividend_per_share"])
                    )
                    unpaid.append((payable, gross))
                    entitlements.append(
                        {
                            "symbol": k,
                            "ex_date": str(d),
                            "payable_date": str(payable),
                            "eligible_open_units": str(qty[k]),
                            "gross_declared_account_amount": str(gross),
                        }
                    )
            qty[k] += moves[d].get(k, 0)
        missing = any(qty[k] and d not in market[k] for k in sids)
        if missing:
            warnings.append("missing_held_security_close")
        values = [qty[k] * market[k][d] for k in sids if qty[k] and d in market[k]]
        tm = time(13 if str(d) in EARLY else 16)
        daily.append(
            {
                "date": str(d),
                "gross_declared_distribution_receivable": None
                if any(ex <= d < pay for ex, pay in unknown_entitlements)
                else str(sum((v for payable, v in unpaid if payable > d), Decimal(0))),
                "close_at_et": datetime.combine(d, tm, NY).isoformat(),
                "long_value": None
                if missing
                else str(sum((v for v in values if v > 0), Decimal(0))),
                "short_liability": None
                if missing
                else str(-sum((v for v in values if v < 0), Decimal(0))),
                "positions_market_value": None
                if missing
                else str(sum(values, Decimal(0))),
            }
        )
    tie = all(qty[k] + after_cutoff[k] == ending[k] for k in sids)
    if not tie:
        warnings.append("ending_share_count_mismatch")
    return {
        "account_id": account["account"]["acc_id"],
        "range_start": str(first),
        "range_end": str(cutoff),
        "sources_by_symbol": sources,
        "corporate_action_checks": corp,
        "declared_distribution_entitlements": entitlements,
        "fills_after_last_mark": any(after_cutoff.values()),
        "ending_share_counts_reconcile": tie,
        "warnings": sorted(set(warnings)),
        "daily": daily,
        "complete_position_values": not warnings,
    }


def spy_returns(reader, dates):
    first = previous(dates[0])
    p, meta = bars(reader, "US.SPY", [first, *dates])
    ev, corp = actions(reader, "US.SPY", first, dates[-1])
    confirmed = all(v["status"] == "verified_read" for v in corp.values())
    splits = {d for d, _ in ev["quote_corporate_actions_stock_splits"]}
    divs = defaultdict(Decimal)
    for d, e in ev["quote_corporate_actions_dividends"]:
        if e.get("currency") != "USD":
            confirmed = False
            continue
        divs[d] += Decimal(decimal_text(e.get("dividend_per_share")))
    unresolved = {
        d
        for d, action in ev["quote_corporate_actions_rehab"]
        if action.get("action_types") != ["DIVIDEND"] or d not in divs
    }
    prev = first
    out = {}
    for d in dates:
        out[str(d)] = (
            str((p[d] + divs[d]) / p[prev] - 1)
            if confirmed
            and d in p
            and prev in p
            and d not in splits
            and d not in unresolved
            else None
        )
        prev = d
    return {
        "method": "Nominal unadjusted RTH close plus USD cash distribution on ex date divided by preceding nominal close, less one. Split days withhold result pending explicit ratio reconciliation.",
        "daily_returns": out,
        "complete": all(v is not None for v in out.values()),
        "bar_coverage": meta,
        "actions": corp,
    }


def derive(reader, raw, *, cutoff=None):
    book = json.loads(raw)
    at = datetime.fromisoformat(reader.clock_now())
    cut = cutoff if cutoff is not None else latest_completed(at)
    result = [us_account(reader, acct, cut) for acct in book["accounts"]]
    start = min(date.fromisoformat(acct["range_start"]) for acct in result)
    date_list = date_grid(start, cut)
    return {
        "schema_version": 1,
        "recorded_at": at.isoformat(),
        "accounts_sha256": sha256(raw).hexdigest(),
        "account_input_sha256": sha256(raw).hexdigest(),
        "covered_market_date": cut.isoformat(),
        "source": "Moomoo authenticated MCP",
        "price_policy": {
            "adjustment": "NONE",
            "provider_autype": 0,
            "provider_ktype": 2,
            "extended_time": 0,
            "market_zone": "America/New_York",
            "provider_daily_time_key": "session midnight label; no close publishing timestamp or finality flag",
            "latest_bar_status": "post_close_observed_provider_finality_unconfirmed"
            if cut == at.astimezone(NY).date()
            else "prior_session_after_close",
        },
        "starting_inventory_assumption": "Zero before first covered activity; retrospective fills must tie to ending shares. Cash posting dates use broker displayed day, timezone unconfirmed.",
        "accounts": result,
        "benchmark": spy_returns(reader, date_list),
        "raw_prices_retained": False,
    }


def aware(value):
    moment = datetime.fromisoformat(value)
    if moment.tzinfo is None or moment.utcoffset() is None:
        raise ValueError("offset-aware time required")
    return moment


def validate_scheduled_source(book, cut, observed):
    if (
        book.get("schema_version") != 1
        or not book.get("complete_history")
        or not book.get("accounts")
        or book.get("full_history_start_et") != book.get("range_start_et")
        or not re.fullmatch(
            "[0-9a-f]{64}", str(book.get("full_history_anchor_sha256", ""))
        )
    ):
        raise BrokerError("full_account_history_required")
    if (
        date.fromisoformat(book["range_start_et"]) > cut
        or date.fromisoformat(book["range_end_et"]) != cut
    ):
        raise BrokerError("source_range_mismatch")
    close = datetime.combine(cut, time(13 if str(cut) in EARLY else 16), NY)
    snapshot_times = [book["recorded_at"]]
    for account in book["accounts"]:
        for k in ("funds", "positions"):
            if "rows" not in account[k]:
                raise BrokerError("incomplete_account_snapshot")
            snapshot_times.append(account[k]["received_at"])
        for group in (
            "account_cash_logs",
            "account_fills_history",
            "account_orders_history",
        ):
            if not account["history"].get(group) or not all(
                section.get("complete") is True for section in account["history"][group]
            ):
                raise BrokerError("full_account_history_required")
    if any(
        not close <= aware(t) <= observed or aware(t).astimezone(NY).date() != cut
        for t in snapshot_times
    ):
        raise BrokerError("account_snapshot_outside_postclose_window")


def scheduled(
    root, source, as_of, *, clock_now=lambda: datetime.now(UTC), connector=CodexMCP
):
    if root == HOME or source != root / "accounts.json" or source.resolve() != source:
        raise ValueError(
            "use a dedicated physical scheduled capture directory and its accounts.json"
        )
    observed = clock_now()
    cut = latest_completed(as_of)
    if (
        as_of > observed
        or cut != latest_completed(observed)
        or as_of.astimezone(NY).date() != cut
        or observed.astimezone(NY).date() != cut
    ):
        raise BrokerError("outside_current_completed_session")
    raw = custody.read(source, private=True)
    digest = sha256(raw).hexdigest()
    validate_scheduled_source(json.loads(raw), cut, observed)
    lock = os.open(root / ".mark-lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(lock, "a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        seal_path = root / "account-marks.manifest.json"
        sealed = custody.read(seal_path, private=True, missing=True)
        target = root / "account-marks.json"
        existing = custody.read(target, private=True, missing=True)
        if sealed is not None:
            manifest = json.loads(sealed)
            expected = manifest.get("marks_sha256", "")
            if (
                manifest.get("accounts_sha256") != digest
                or manifest.get("session") != str(cut)
                or not re.fullmatch("[0-9a-f]{64}", expected)
            ):
                raise BrokerError("sealed_mark_source_conflict")
            source_vintage = custody.read(
                root / "vintages" / (digest + ".json"), private=True
            )
            result_vintage = custody.read(
                root / "vintages" / (expected + ".json"), private=True
            )
            if (
                source_vintage != raw
                or sha256(result_vintage).hexdigest() != expected
                or (existing is not None and existing != result_vintage)
            ):
                raise BrokerError("sealed_mark_digest_mismatch")
            result = json.loads(result_vintage)
            if result.get("account_input_sha256") != digest or result.get(
                "covered_market_date"
            ) != str(cut):
                raise BrokerError("sealed_mark_source_conflict")
            if existing is None:
                write_private(root, "account-marks.json", result)
            return result
        if existing is not None:
            raise BrokerError("unsealed_existing_mark")
        with connector() as conn:
            reader = Reader(conn, provenance="authenticated_mcp")
            result = derive(reader, raw, cutoff=cut)
            if reader.auth_lost:
                raise BrokerError("authentication_required")
        result["scheduled_as_of"] = as_of.isoformat()
        output = canonical(result) + b"\n"
        if (
            not all(ac["complete_position_values"] for ac in result["accounts"])
            or not result["benchmark"]["complete"]
        ):
            # Partial diagnostics remain separate from the seal, allowing a later retry.
            write_private(
                root,
                "mark-attempt.json",
                {
                    "status": "incomplete",
                    "covered_market_date": str(cut),
                    "account_input_sha256": digest,
                    "recorded_at": result["recorded_at"],
                    "reasons": sorted(
                        {flag for ac in result["accounts"] for flag in ac["warnings"]}
                    ),
                },
            )
            raise BrokerError("incomplete_mark_or_corporate_action")
        preserve_vintage(root, raw)
        result_hash = preserve_vintage(root, output)
        custody.publish(
            seal_path,
            canonical(
                {
                    "session": str(cut),
                    "accounts_sha256": digest,
                    "marks_sha256": result_hash,
                }
            )
            + b"\n",
            private=True,
        )
        write_private(root, "account-marks.json", result)
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--private-dir", type=Path, default=HOME)
    parser.add_argument("--accounts-file", type=Path)
    parser.add_argument("--as-of", type=aware)
    args = parser.parse_args()
    root = private_directory(args.private_dir)
    if bool(args.accounts_file) != bool(args.as_of):
        parser.error("--accounts-file and --as-of must be supplied together")
    try:
        if args.accounts_file:
            report = scheduled(root, args.accounts_file, args.as_of)
        else:
            with CodexMCP() as conn:
                reader = Reader(conn, provenance="authenticated_mcp")
                raw = custody.read(root / "accounts.json", private=True)
                report = derive(reader, raw)
                if reader.auth_lost:
                    raise BrokerError("authentication_required")
            preserve_vintage(root, canonical(report) + b"\n")
            write_private(root, "account-marks.json", report)
    except BrokerError as exc:
        print(json.dumps({"status": exc.code, "derived_private_values_written": False}))
        return 1
    print(
        json.dumps(
            {
                "derived_private_values_written": True,
                "complete_position_values": all(
                    a["complete_position_values"] for a in report["accounts"]
                ),
                "covered_market_date": report["covered_market_date"],
                "spy_complete": report["benchmark"]["complete"],
                "latest_bar_status": report["price_policy"]["latest_bar_status"],
                "raw_prices_retained": False,
            }
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
