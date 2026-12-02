"""Reconstruct aligned closing valuations and flow-free return windows from private receipts."""

import csv
from collections import defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal
from math import prod
from zoneinfo import ZoneInfo

from experiments.phase_vi.execution import calendar_clock as clock
from .sync import dec

NY = ZoneInfo("America/New_York")


def exchange_close(day, stamp):
    at = datetime.fromisoformat(stamp)
    trade_day, at_close = clock.regular(at)
    if not at_close or trade_day.isoformat() != day:
        raise ValueError("expected registered US exchange close")
    return at.astimezone(NY)


def trade_buckets(entries, fills, fees):
    """Group reconciled posted amounts and their exchange execution clocks by day and side."""
    buckets = defaultdict(lambda: {"posted": Decimal(0), "legs": []})
    by_order = defaultdict(list)
    for f in fills:
        at = datetime.fromisoformat(f["event_at_utc"])
        day = at.astimezone(NY).date().isoformat()
        side = f["trd_side"]
        sign = -1 if side == "BUY" else 1
        buckets[day, side, "execution"]["legs"].append(
            (at, at, sign * dec(f["qty"]) * dec(f["price"]))
        )
        by_order[f["order_id"]].append((at, day, side))
    for order, events in by_order.items():
        events.sort()
        first, day, side = events[0]
        last = events[-1][0]
        buckets[day, side, "fee"]["legs"].append(
            (first, last, -dec(fees[order]["rows"]["total_fee"]))
        )
    for r in entries:
        if r["kind"] in {"execution", "fee"}:
            side = "BUY" if "Buy" in r["description"] else "SELL"
            buckets[r["date"], side, r["kind"]]["posted"] += dec(r["change"])
    return buckets


def daily_values(marks, entries, fills, fees):
    rows = []
    trades = trade_buckets(entries, fills, fees)
    for m in marks:
        d = m["date"]
        close = exchange_close(d, m["close_at_et"])
        if rows and rows[-1]["date"] >= d:
            raise ValueError("duplicate or unordered closing marks")
        cash = Decimal(0)
        ambiguous = []
        for bucket in trades.values():
            legs = bucket["legs"]
            if abs(sum(leg[2] for leg in legs) - bucket["posted"]) > Decimal("0.011"):
                raise ValueError("trade-date liability differs from posted cash")
            if legs and all(end <= close for _, end, _ in legs):
                cash += bucket["posted"]
            else:
                for begin, end, change in legs:
                    if end <= close:
                        cash += change
                    elif begin <= close and change:
                        ambiguous.append("order_fee_timing")
        for r in entries:
            if r["kind"] in {"execution", "fee"}:
                continue
            lo = datetime.fromisoformat(r["earliest_utc"])
            hi = datetime.fromisoformat(r["latest_utc"])
            if hi <= close:
                cash += dec(r["change"])
            elif lo <= close:
                ambiguous.append(r["kind"])
                if r["date"] <= d:
                    cash += dec(r["change"])
        market = dec(m["positions_market_value"])
        receivable = dec(m["gross_declared_distribution_receivable"])
        nav = cash + market
        gross = dec(m["long_value"]) + dec(m["short_liability"])
        rows.append(
            {
                "date": d,
                "close": close.isoformat(),
                "economic_cash_at_close": float(cash),
                "nominal_positions": float(market),
                "gross_marked_positions": float(gross),
                "declared_gross_distribution_receivable": float(receivable),
                "cash_basis_nav": float(nav),
                "gross_accrual_nav": float(nav + receivable),
                "clock_supported": not ambiguous,
                "uncertain_cash_or_execution": ambiguous,
                "gross_exposure": float(gross / (nav + receivable))
                if nav + receivable > 0
                else None,
                "net_exposure": float(market / (nav + receivable))
                if nav + receivable > 0
                else None,
            }
        )
    return rows


def primary_marks(path):
    with path.open(encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    return {
        r["date"]: r
        for r in rows
        if r["marked_nav"] and int(r["num_missing_marks"]) == 0
    }


def combined_values(secondary, primary):
    out = []
    for r in secondary:
        if r["date"] not in primary:
            continue
        p = primary[r["date"]]
        n = float(p["marked_nav"])
        gross = float(p["gross_exposure"]) * n
        end = n + r["gross_accrual_nav"]
        out.append(
            {
                **r,
                "primary_window": p["window"],
                "primary_flow": float(p["external_flow"]),
                "cash_basis_nav": n + r["cash_basis_nav"],
                "gross_accrual_nav": end,
                "gross_exposure": (gross + r["gross_marked_positions"]) / end
                if end > 0
                else None,
                # Primary frozen daily reconstruction is long-only.
                "net_exposure": (gross + r["nominal_positions"]) / end
                if end > 0
                else None,
            }
        )
    return out


def flow_free_periods(rows, entries, benchmark):
    """Only compare endpoints for which all intervening external flows can be ruled out."""
    periods = []
    previous = None
    active = []

    def finish():
        if len(active) < 2:
            return
        a, b = active[0], active[-1]
        start = date.fromisoformat(a["date"])
        end = date.fromisoformat(b["date"])
        sessions = []
        cursor = start + timedelta(days=1)
        while cursor <= end:
            if clock.session(cursor):
                sessions.append(cursor.isoformat())
            cursor += timedelta(days=1)
        control = (
            prod(1 + float(benchmark[d]) for d in sessions) - 1
            if all(benchmark.get(d) is not None for d in sessions)
            else None
        )
        base = a["gross_accrual_nav"]
        growth = b["gross_accrual_nav"] / base - 1
        periods.append(
            {
                "start": a["date"],
                "end": b["date"],
                "elapsed_sessions": len(sessions),
                "supported_marks": len(active),
                "gross_accrual_pnl": b["gross_accrual_nav"] - base,
                "twr": growth,
                "mwr_period": growth,
                "cash_basis_return": (b["cash_basis_nav"] / a["cash_basis_nav"] - 1)
                if a["cash_basis_nav"] > 0
                else None,
                "spy_total_return": control,
                "active_return": None if control is None else growth - control,
            }
        )

    for r in rows:
        end = exchange_close(r["date"], r["close"])
        if previous:
            start = datetime.fromisoformat(previous["close"])
            if end <= start:
                raise ValueError("duplicate or unordered closing marks")
            cursor = start.date() + timedelta(days=1)
            while cursor < end.date() and not clock.session(cursor):
                cursor += timedelta(days=1)
            uninterrupted = cursor == end.date() and r.get(
                "primary_window"
            ) == previous.get("primary_window")
            inflow = any(
                x["kind"] in {"funding", "unclassified"}
                and datetime.fromisoformat(x["latest_utc"]) > start
                and datetime.fromisoformat(x["earliest_utc"]) <= end
                for x in entries
            )
            if not uninterrupted or inflow or r.get("primary_flow", 0):
                finish()
                active = []
        if r["gross_accrual_nav"] <= 0:
            finish()
            active = []
        elif r["clock_supported"]:
            active.append(r)
        previous = r
    finish()
    return periods
