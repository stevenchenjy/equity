"""Independent endpoint and clock tests. The optional local audit prints coverage only."""

import argparse
import csv
import gzip
import hashlib
import itertools
import json
import sqlite3
import unittest
from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from math import prod
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo

from experiments.operational_integration.broker import marks as broker_marks
from experiments.phase_vi.shadow.common import close, next_session

from .daily import daily_values, flow_free_periods

NY = ZoneInfo("America/New_York")
D = Decimal


def cash_window(record):
    wall = datetime.strptime(record["created_time"], "%m/%d/%Y %H:%M:%S")
    return (
        (wall - timedelta(hours=14)).replace(tzinfo=UTC),
        (wall + timedelta(hours=12)).replace(tzinfo=UTC),
    )


def approx(left, right, tolerance="0.000001"):
    if abs(D(str(left)) - D(str(right))) > D(tolerance):
        raise ValueError("independent accounting identity failed")


def private_check(folder):
    """Read an existing sealed run. Only digest match flags, coverage and public benchmark differences leave memory."""
    files = (
        "broker-source.json",
        "broker-derived-marks.json",
        "broker-comparison.json",
    )
    source, marks, report = (json.loads((folder / f).read_bytes()) for f in files)
    if (
        hashlib.sha256((folder / files[0]).read_bytes()).hexdigest()
        != marks["accounts_sha256"]
    ):
        raise ValueError("input-source digest mismatch")
    source_acc = source["accounts"][0]
    daily = marks["accounts"][0]["daily"]
    fills = [
        v for pg in source_acc["history"]["account_fills_history"] for v in pg["rows"]
    ]
    cash = [v for pg in source_acc["history"]["account_cash_logs"] for v in pg["rows"]]
    comparator = {r["date"]: r for r in report["moomoo_daily"]}
    combined = {r["date"]: r for r in report["household_daily"]}
    with (folder / "phase_iii/daily.csv").open() as f:
        primary = {
            r["date"]: r
            for r in csv.DictReader(f)
            if r["marked_nav"] and r["num_missing_marks"] == "0"
        }
    primary_values = defaultdict(Decimal)
    with (folder / "phase_iii/holdings.csv").open() as f:
        for r in csv.DictReader(f):
            if r["public_close"]:
                primary_values[r["date"]] += D(r["shares"]) * D(r["public_close"])
    by_order = defaultdict(list)
    for fill in fills:
        by_order[fill["order_id"]].append(fill)
    sums = {}
    cash_only = {}
    support = {}
    dates = [r["date"] for r in daily]
    if dates != sorted(set(dates)) or any(
        next_session(date.fromisoformat(a)).isoformat() != b
        for a, b in itertools.pairwise(dates)
    ):
        raise ValueError("missing or unordered regular session")
    for r in daily:
        d = r["date"]
        end = close(date.fromisoformat(d))
        if datetime.fromisoformat(r["close_at_et"]) != end:
            raise ValueError("wrong exchange close")
        posted = defaultdict(Decimal)
        exact = defaultdict(Decimal)
        cutoff_trade = defaultdict(Decimal)
        last = {}
        ambiguous = False
        balance = D(0)
        for t in cash:
            w = datetime.strptime(t["created_time"], "%m/%d/%Y %H:%M:%S")
            desc = t["transaction_name"]
            if desc.endswith(("Execution", "Fee")):
                key = (
                    str(w.date()),
                    "BUY" if "Buy" in desc else "SELL",
                    "fee" if desc.endswith("Fee") else "execution",
                )
                posted[key] += D(t["cash_change"])
            else:
                lo, hi = cash_window(t)
                ambiguous |= lo <= end < hi
                if hi <= end or (lo <= end and str(w.date()) <= d):
                    balance += D(t["cash_change"])
        for order, legs in by_order.items():
            times = sorted(datetime.fromisoformat(f["event_at_utc"]) for f in legs)
            first, final = times[0], times[-1]
            side = legs[0]["trd_side"]
            key = (str(first.astimezone(NY).date()), side, "fee")
            last[key] = max(last.get(key, final), final)
            fee = D(source_acc["order_fees"][order]["rows"]["total_fee"])
            if final <= end:
                cutoff_trade[key] -= fee
            if first <= end < final and fee:
                ambiguous = True
            exact[key] -= fee
            for f in legs:
                t = datetime.fromisoformat(f["event_at_utc"])
                key = (str(t.astimezone(NY).date()), f["trd_side"], "execution")
                n = D(f["qty"]) * D(f["price"]) * (-1 if f["trd_side"] == "BUY" else 1)
                exact[key] += n
                last[key] = max(last.get(key, t), t)
                if t <= end:
                    cutoff_trade[key] += n
        for key, n in posted.items():
            approx(n, exact[key], "0.011")
            balance += n if last.get(key, end) <= end else cutoff_trade[key]
        approx(balance, comparator[d]["economic_cash_at_close"])
        if comparator[d]["clock_supported"] == ambiguous:
            raise ValueError("cash clock mismatch")
        support[d] = not ambiguous
        cash_only[d] = balance + D(r["positions_market_value"])
        sums[d] = cash_only[d] + D(r["gross_declared_distribution_receivable"])
        approx(sums[d], comparator[d]["gross_accrual_nav"])
        if d in combined:
            approx(
                D(primary[d]["cash"]) + primary_values[d],
                primary[d]["marked_nav"],
                "0.011",
            )
            approx(
                sums[d] + D(primary[d]["marked_nav"]), combined[d]["gross_accrual_nav"]
            )
    benchmark = {
        d: D(r) for d, r in marks["benchmark"]["daily_returns"].items() if r is not None
    }
    with sqlite3.connect(
        (folder / "performance.sqlite3").as_uri() + "?mode=ro&immutable=1", uri=True
    ) as db:
        primary_source_flows = [
            json.loads(r[0])
            for r in db.execute("SELECT payload FROM facts WHERE kind='flows'")
        ]
    results = {}
    for name in ("moomoo", "household"):
        periods = report[name + "_periods"]
        for row in periods:
            start, end = row["start"], row["end"]
            first, last = (
                close(date.fromisoformat(start)),
                close(date.fromisoformat(end)),
            )
            if not support[start] or not support[end]:
                raise ValueError("unsupported endpoint")
            if any(
                cash_window(r)[1] > first and cash_window(r)[0] <= last
                for r in cash
                if r["transaction_name"]
                in ("Bank Transfer Deposits", "Bank Transfer Withdrawals")
            ):
                raise ValueError("window includes possible external flow")
            start_nav = sums[start]
            end_nav = sums[end]
            start_cash = cash_only[start]
            end_cash = cash_only[end]
            if name == "household":
                if any(
                    D(r["external_flow"])
                    for d, r in primary.items()
                    if start < d <= end
                ):
                    raise ValueError("primary posting in reported window")
                if any(
                    first < datetime.fromisoformat(r["at"]) <= last
                    for r in primary_source_flows
                ):
                    raise ValueError("dated primary source flow in joint window")
                start_nav += D(primary[start]["marked_nav"])
                end_nav += D(primary[end]["marked_nav"])
                start_cash += D(primary[start]["marked_nav"])
                end_cash += D(primary[end]["marked_nav"])
            ret = end_nav / start_nav - 1
            control = prod(1 + benchmark[d] for d in dates if start < d <= end) - 1
            for actual, expected in (
                (row["twr"], ret),
                (row["mwr_period"], ret),
                (row["cash_basis_return"], end_cash / start_cash - 1),
                (row["gross_accrual_pnl"], end_nav - start_nav),
                (row["spy_total_return"], control),
                (row["active_return"], ret - control),
            ):
                approx(actual, expected)
        results[name + "_reconciled_windows"] = len(periods)
    since = report.get("single_contribution_performance")
    if since:
        funded = [
            D(r["cash_change"])
            for r in cash
            if r["transaction_name"]
            in ("Bank Transfer Deposits", "Bank Transfer Withdrawals")
        ]
        if len(funded) != 1 or funded[0] <= 0:
            raise ValueError("single contribution claim unsupported")
        approx(sums[dates[-1]] / funded[0] - 1, since["period_twr_and_mwr"])
    frozen = Path(__file__).resolve().parents[2] / "phase_ii/data/prices.csv.gz"
    with gzip.open(frozen, "rt") as f:
        prices = {r["date"]: D(r["SPY"]) for r in csv.DictReader(f)}
    dispersion = [
        abs(prices[b] / prices[a] - 1 - benchmark[b])
        for a, b in zip(sorted(prices), sorted(prices)[1:])
        if b in benchmark
    ]
    return {
        **results,
        "matched_secondary_dates": len(comparator),
        "matched_household_dates": len(combined),
        "single_contribution_return_crosschecked": bool(since),
        "independent_spy_overlap": len(dispersion),
        "public_spy_max_abs_discrepancy_bp": round(float(max(dispersion) * 10000), 6)
        if dispersion
        else None,
        "broker_prices_withheld": True,
    }


class IndependentAccount(unittest.TestCase):
    def test_trade_date_and_crossing_order_fee(self):
        rows = [
            {
                "date": d,
                "close_at_et": close(date.fromisoformat(d)).isoformat(),
                "positions_market_value": v,
                "gross_declared_distribution_receivable": "0",
                "long_value": v,
                "short_liability": "0",
            }
            for d, v in (("2026-11-27", "100"), ("2026-11-30", "200"))
        ]
        money = [
            {
                "date": "2026-11-25",
                "kind": "funding",
                "change": "1000",
                "earliest_utc": "2026-11-25T12:00:00Z",
                "latest_utc": "2026-11-25T22:00:00Z",
            },
            {
                "date": "2026-11-27",
                "kind": "execution",
                "description": "Stock Buy Execution",
                "change": "-200",
            },
            {
                "date": "2026-11-27",
                "kind": "fee",
                "description": "Stock Buy Fee",
                "change": "-2",
            },
        ]
        fills = [
            {
                "event_at_utc": at,
                "qty": "1",
                "price": "100",
                "order_id": "one",
                "trd_side": "BUY",
            }
            for at in ("2026-11-27T17:00:00Z", "2026-11-27T18:30:00Z")
        ]
        actual = daily_values(rows, money, fills, {"one": {"rows": {"total_fee": "2"}}})
        self.assertEqual(actual[0]["economic_cash_at_close"], 900)
        self.assertFalse(actual[0]["clock_supported"])
        self.assertEqual(actual[1]["economic_cash_at_close"], 798)
        self.assertTrue(actual[1]["clock_supported"])

    def test_dividend_ex_date_total_return_and_consecutive_calendar(self):
        dates = [date(2026, 11, 27), date(2026, 11, 30)]
        prices = {date(2026, 11, 25): D(100), dates[0]: D(97), dates[1]: D(98)}
        kinds = broker_marks.ACTIONS
        events = {k: [] for k in kinds}
        events["quote_corporate_actions_dividends"] = [
            (dates[0], {"currency": "USD", "dividend_per_share": "3"})
        ]
        with (
            patch.object(broker_marks, "bars", return_value=(prices, {})),
            patch.object(
                broker_marks,
                "actions",
                return_value=(events, {k: {"status": "verified_read"} for k in kinds}),
            ),
        ):
            result = broker_marks.spy_returns(None, dates)
        self.assertEqual(D(result["daily_returns"]["2026-11-27"]), 0)
        self.assertAlmostEqual(
            float(result["daily_returns"]["2026-11-30"]), 98 / 97 - 1
        )
        series = [
            {
                "date": str(d),
                "close": close(d).isoformat(),
                "clock_supported": True,
                "cash_basis_nav": 100,
                "gross_accrual_nav": 100,
            }
            for d in dates
        ]
        self.assertEqual(
            flow_free_periods(series, [], result["daily_returns"])[0][
                "elapsed_sessions"
            ],
            1,
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--private-run", type=Path, required=True)
    print(json.dumps(private_check(parser.parse_args().private_run), sort_keys=True))
