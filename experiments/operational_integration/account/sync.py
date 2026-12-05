"""Recover USD brokerage cash and trading history with explicit evidence and clock bounds."""

import json
import re
from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from zoneinfo import ZoneInfo

from experiments.phase_vi_hardening.reporting.custody import private_directory, read

NY = ZoneInfo("America/New_York")
CENT = Decimal("0.011")
ZERO = Decimal(0)
USD_BALANCE = re.compile(
    r"Balance:\s*([-+]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)\s+USD"
)
TYPES = {
    "Bank Transfer Deposits": "funding",
    "Bank Transfer Withdrawals": "funding",
    "Coupon": "broker_credit",
    "Dividend": "income",
    "Cash Dividend": "income",
    "Interest": "income",
}
ACTIONS = {"BUY": 1, "SELL": -1}


def dec(x):
    result = Decimal(str(x))
    if not result.is_finite():
        raise ValueError("non-finite account amount")
    return result


def usd(x):
    m = USD_BALANCE.fullmatch(str(x).strip())
    if not m:
        raise ValueError(
            "cash running balance has no supported explicit USD denomination"
        )
    return dec(m[1].replace(",", ""))


def category(name):
    if name in TYPES:
        return TYPES[name]
    if re.fullmatch(r"(?:ETFs|Stock) (?:Sell|Buy) Execution", name):
        return "execution"
    if re.fullmatch(r"(?:ETFs|Stock) (?:Sell|Buy) Fee", name):
        return "fee"
    return "unclassified"


def timestamp_range(naive):
    # Without a documented zone the latest possible UTC instant uses UTC-12 and earliest UTC+14.
    return (
        naive.replace(tzinfo=timezone(timedelta(hours=14))).astimezone(UTC),
        naive.replace(tzinfo=timezone(-timedelta(hours=12))).astimezone(UTC),
    )


def history(account, name):
    pages = account.get("history", {}).get(name, [])
    if not pages or any(not p.get("complete") for p in pages):
        raise ValueError("missing or incomplete " + name)
    return [r for p in pages for r in p["rows"]]


def cashbook(account):
    cash = history(account, "account_cash_logs")
    fills = history(account, "account_fills_history")
    orders = {x["order_id"]: x for x in history(account, "account_orders_history")}
    fees = account.get("order_fees", {})
    if {x["order_id"] for x in fills} - set(fees) or not account["fee_coverage"][
        "complete"
    ]:
        raise ValueError("fee history incomplete")
    fill_ids = set()
    expected = defaultdict(lambda: ZERO)
    spent_fee_orders = set()
    for r in fills:
        if (
            r["deal_id"] in fill_ids
            or r["status"] != "OK"
            or r["trd_side"] not in ACTIONS
        ):
            raise ValueError("unsupported or duplicated fill")
        fill_ids.add(r["deal_id"])
        order = orders.get(r["order_id"])
        fee = fees[r["order_id"]]["rows"]
        if not order or order.get("currency") != "USD" or fee.get("currency") != "USD":
            raise ValueError("order currency unresolved")
        day = (
            datetime.fromisoformat(r["event_at_utc"]).astimezone(NY).date().isoformat()
        )
        side = r["trd_side"]
        expected[day, side, "execution"] -= (
            ACTIONS[side] * dec(r["qty"]) * dec(r["price"])
        )
        # Allocate a broker's order-wide fee once, only for orders entirely filled on one date.
        if r["order_id"] not in spent_fee_orders:
            if (
                len(
                    {
                        datetime.fromisoformat(f["event_at_utc"]).astimezone(NY).date()
                        for f in fills
                        if f["order_id"] == r["order_id"]
                    }
                )
                != 1
            ):
                raise ValueError("multi-date order needs dated fee allocation")
            expected[day, side, "fee"] -= dec(fee["total_fee"])
            spent_fee_orders.add(r["order_id"])
    entries = []
    observed = defaultdict(lambda: ZERO)
    total = ZERO
    for item in sorted(
        cash, key=lambda x: datetime.strptime(x["created_time"], "%m/%d/%Y %H:%M:%S")
    ):
        wall = datetime.strptime(item["created_time"], "%m/%d/%Y %H:%M:%S")
        day = wall.date().isoformat()
        typ = category(item["transaction_name"])
        delta = dec(item["cash_change"])
        bal = usd(item["balance"])
        if abs(total + delta - bal) > CENT:
            raise ValueError(
                "cash history does not reconcile from zero to each posted balance"
            )
        total = bal
        if typ in {"execution", "fee"}:
            side = "BUY" if "Buy" in item["transaction_name"] else "SELL"
            observed[day, side, typ] += delta
        start, end = timestamp_range(wall)
        entries.append(
            {
                "date": day,
                "kind": typ,
                "description": item["transaction_name"],
                "change": float(delta),
                "balance": float(bal),
                "earliest_utc": start.isoformat(),
                "latest_utc": end.isoformat(),
            }
        )
    if not cash or not fills:
        raise ValueError("funded account chronology unavailable")
    if any(abs(v - observed[k]) > CENT for k, v in expected.items()) or any(
        abs(v - expected[k]) > CENT for k, v in observed.items()
    ):
        raise ValueError(
            "execution or fee cash postings do not reconcile to dated fills"
        )
    funds = account["funds"]["rows"]
    if funds.get("currency") != "USD" or abs(total - dec(funds["cash"])) > CENT:
        raise ValueError("terminal USD cash reconciliation failed")
    return entries, fills, orders


def positions_now(account):
    f = account["funds"]["rows"]
    net = ZERO
    gross = ZERO
    rows = account["positions"]["rows"]
    for r in rows:
        if r["currency"] != "USD" or r["position_side"] not in {"LONG", "SHORT"}:
            raise ValueError("position direction or currency unsupported")
        val = abs(dec(r["market_val"]))
        gross += val
        net += val if r["position_side"] == "LONG" else -val
    nav = dec(f["total_assets"])
    cash = dec(f["cash"])
    # Reported NAV can include a documented asset in transit. Cash and the
    # transaction-ledger reconciliation retain their own, spendable basis.
    pending_assets = dec(f.get("pending_asset", 0))
    ok = (
        nav > 0
        and f.get("currency") == "USD"
        and abs(net - dec(f["market_val"])) <= CENT
        and abs(net + cash + pending_assets - nav) <= CENT
    )
    return {
        "received_at": account["funds"]["received_at"],
        "positions_received_at": account["positions"]["received_at"],
        "broker_valuation_clock": None,
        "reported_nav": float(nav),
        "cash": float(cash),
        "assets_in_transit": float(pending_assets),
        "gross_exposure": float(gross / nav) if ok else None,
        "net_exposure": float(net / nav) if ok else None,
        "broker_reported_realized_pl": f.get("realized_pl"),
        "broker_reported_unrealized_pl": f.get("unrealized_pl"),
        "buying_power": f.get("power"),
        "funds_position_identity": ok,
    }


def broker_comparison(root, at, private_out, local_fills):
    if root is None or not (Path(root) / "accounts.json").exists():
        return {
            "coverage": {
                "status": "no_account_extract",
                "synchronized_statement_marks": 0,
            },
            "message": "A dated broker extract is required for the secondary account comparison.",
        }
    root = Path(root)
    private_directory(root)

    def vintage(name):
        data = read(root / name, private=True)
        key = sha256(data).hexdigest()
        if read(root / "vintages" / (key + ".json"), private=True) != data:
            raise ValueError("current broker extract differs from immutable vintage")
        return data

    raw = vintage("accounts.json")
    source = json.loads(raw)
    if (
        source.get("source") != "authenticated_mcp"
        or len(source["accounts"]) != 1
        or datetime.fromisoformat(source["recorded_at"]) > at
    ):
        raise ValueError(
            "account selection, authenticated source, or as-of date unverified"
        )
    account = source["accounts"][0]
    (private_out / "broker-source.json").write_bytes(raw)
    coverage = {
        "status": "authenticated_account_read",
        "synchronized_statement_marks": 0,
        "history_market": source["history_market"],
        "history_start": source["range_start_et"],
        "history_end": source["range_end_et"],
        "complete_history": source["complete_history"],
    }
    detail = {
        "coverage": coverage,
        "source_sha256": sha256(raw).hexdigest(),
        "message": "The current funds and positions were retrieved separately. The broker supplied no common valuation timestamp for matching a Chase statement.",
    }
    for name in (
        "account_orders_history",
        "account_fills_history",
        "account_cash_logs",
    ):
        pages = account.get("history", {}).get(name, [])
        coverage[name] = sum(len(p.get("rows", [])) for p in pages)
    try:
        position = positions_now(account)
        detail["account_at_receipt"] = position
        coverage["receipt_nav_reconciles"] = position["funds_position_identity"]
        entries, fills, orders = cashbook(account)
        detail["cash_postings"] = entries
        coverage["cash_log_reconciled_to_zero_open_and_current_cash"] = True
        coverage["cash_activity_counts"] = dict(Counter(r["kind"] for r in entries))
        coverage["orders_with_confirmed_fees"] = account["fee_coverage"][
            "distinct_filled_orders"
        ]
        coverage["explicit_broker_links_to_local_execution"] = 0
        detail["broker_fill_link_review"] = []
        for fill in fills:
            possible = []
            explicit = []
            for key, r in local_fills.items():
                if (
                    r["ticker"] == fill["code"].removeprefix("US.")
                    and r["side"].strip().upper() == fill["trd_side"]
                    and r["fill_date"][:10]
                    == datetime.fromisoformat(fill["event_at_utc"])
                    .astimezone(NY)
                    .date()
                    .isoformat()
                    and dec(r["shares"]) == dec(fill["qty"])
                    and dec(r["fill_price"]) == dec(fill["price"])
                ):
                    possible.append(key)
                    if r.get("broker") == "Moomoo" and (
                        r.get("broker_deal_id") == fill["deal_id"]
                        or r.get("broker_order_id") == fill["order_id"]
                    ):
                        explicit.append(key)
            bound = explicit[0] if len(explicit) == 1 else None
            detail["broker_fill_link_review"].append(
                {
                    "deal_id": fill["deal_id"],
                    "economic_candidates": possible,
                    "bound_execution_id": bound,
                }
            )
            coverage["explicit_broker_links_to_local_execution"] += int(bool(bound))
        if not coverage["complete_history"] or not position["funds_position_identity"]:
            raise ValueError(
                "history or terminal funding/position identity is incomplete"
            )
        from .daily import (
            daily_values,
            primary_marks,
            combined_values,
            flow_free_periods,
        )

        mark_bytes = vintage("account-marks.json")
        marks = json.loads(mark_bytes)
        if (
            marks["accounts_sha256"] != detail["source_sha256"]
            or marks["source"] != "Moomoo authenticated MCP"
            or marks["price_policy"]["adjustment"] != "NONE"
            or datetime.fromisoformat(marks["recorded_at"]) > at
        ):
            raise ValueError(
                "dated price evidence is not bound to this account extract"
            )
        acct = [
            m
            for m in marks["accounts"]
            if m["account_id"] == account["account"]["acc_id"]
        ]
        if (
            len(acct) != 1
            or not acct[0]["complete_position_values"]
            or not acct[0]["ending_share_counts_reconcile"]
        ):
            raise ValueError("price or share reconciliation is incomplete")
        (private_out / "broker-derived-marks.json").write_bytes(mark_bytes)
        if any(e["kind"] == "unclassified" for e in entries):
            raise ValueError("unclassified broker cash activity needs review")
        daily = daily_values(acct[0]["daily"], entries, fills, account["order_fees"])
        joint = combined_values(
            daily, primary_marks(private_out / "phase_iii/daily.csv")
        )
        benchmark = marks["benchmark"]["daily_returns"]
        for name, series in (("moomoo", daily), ("household", joint)):
            detail[name + "_daily"] = series
            periods = flow_free_periods(series, entries, benchmark)
            detail[name + "_periods"] = periods
            coverage[name + "_marked_close_dates"] = len(series)
            coverage[name + "_clock_supported_close_dates"] = sum(
                r["clock_supported"] for r in series
            )
            coverage[name + "_flow_free_return_windows"] = len(periods)
        from .lots import realized_cycles

        cycles = realized_cycles(fills, orders, account["order_fees"])
        detail["closed_holding_cycles"] = cycles
        coverage["completed_flat_to_flat_holdings"] = len(cycles)
        funding = [e for e in entries if e["kind"] == "funding"]
        if (
            len(funding) == 1
            and funding[0]["change"] > 0
            and entries[0] == funding[0]
            and all(
                datetime.fromisoformat(f["event_at_utc"])
                > datetime.fromisoformat(funding[0]["latest_utc"])
                for f in fills
            )
            and daily[-1]["clock_supported"]
        ):
            first = funding[0]
            last = daily[-1]
            invested = first["change"]
            detail["single_contribution_performance"] = {
                "posted_funding_date": first["date"],
                "end": last["date"],
                "contributed": invested,
                "end_gross_accrual_nav": last["gross_accrual_nav"],
                "net_growth_including_broker_credits": last["gross_accrual_nav"]
                - invested,
                "period_twr_and_mwr": last["gross_accrual_nav"] / invested - 1,
                "cash_basis_period_return": last["cash_basis_nav"] / invested - 1,
                "convention": "Period return from zero inventory and a single documented contribution. Actual intraday funding time is unverified.",
            }
        coverage["single_contribution_period_measured"] = (
            "single_contribution_performance" in detail
        )
        coverage["gross_distribution_receivable_present"] = any(
            r["declared_gross_distribution_receivable"] for r in daily
        )
        coverage["valuation_status"] = "reconstructed"
        coverage["latest_bar_status"] = marks["price_policy"]["latest_bar_status"]
        detail["message"] = (
            "Daily NAV combines transaction-reconciled cash, signed units and nominal exchange closes. The two-account series aligns independently reconstructed closing holdings. Dated cash entries without provider time zones receive conservative clock bounds. Returns include broker credits and show gross declared distributions separately from cash-basis returns. Tax or final distribution cash is verified at payment."
        )
    except (KeyError, ValueError, ArithmeticError, FileNotFoundError) as err:
        coverage["valuation_status"] = "partial"
        detail["measurement_blocker"] = str(err)
        coverage.setdefault("cash_log_reconciled_to_zero_open_and_current_cash", False)
    return detail
