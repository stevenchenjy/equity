"""Read fixed local source formats and normalize explicitly evidenced fields."""

import csv
import json
from datetime import time
from io import StringIO

from measurement import amount, instant, snapshot

SOURCE_DIR = "08_reviews/owner_requested.local"
HISTORICAL = {
    "september": "holdings-email-check-20260928/broker-observation.json",
    "october": "holdings-reassessment-20261030/broker-observation.local.json",
    "weekend": "chase-account-observation-20261108-2228/broker-observation.local.json",
    "afternoon": "holdings-cpi-contributions-20261109/broker-observation.local.json",
}
BASE_FILES = (
    "daily.csv",
    "holdings.csv",
    "snapshots.csv",
    "observed_intervals.csv",
    "realized_round_trips.csv",
    "marked_windows.csv",
    "actual_vs_strategy.csv",
    "matched_flow_strategies.csv",
    "matched_flow_daily.csv",
    "ACCOUNT_REPORT.md",
    "STRATEGY_COMPARISON.md",
    "archive_counts.json",
    "shadow_cohorts.csv",
)
STATEMENTS = "06_execution_records/dashboard_feedback.local/chase_statements.json"


def quality(at):
    return (
        "after_close"
        if instant(at).timetz().replace(tzinfo=None) >= time(16, 0)
        else "intraday"
    )


def positions(rows, qty, val, cost):
    return [
        {
            "symbol": r["ticker"],
            "units": amount(r[qty]),
            "value": amount(r[val]),
            "basis": None if r.get(cost) in (None, "", "--") else amount(r[cost]),
        }
        for r in rows
    ]


def source_snapshot(key, data):
    if key == "september":
        at, nav, cash, p = (
            data["holdings_page_as_of"],
            data["broker_account_value"],
            data["cash_sweep"],
            positions(data["positions"], "quantity", "displayed_value", "cost"),
        )
    elif key == "october":
        at, nav, cash, p = (
            data["positions_as_of"],
            data["account_value"],
            data["cash_and_sweep"],
            positions(
                data["positions"],
                "shares",
                "market_value",
                "displayed_total_cost_basis",
            ),
        )
    elif key == "weekend":
        at, nav, cash, p = (
            data["positions_observed_at"],
            data["account_value"],
            data["cash_and_sweep"],
            positions(
                data["positions"],
                "shares",
                "displayed_market_value",
                "total_displayed_cost",
            ),
        )
    elif key == "afternoon":
        if not data["positions_complete"]:
            raise ValueError("incomplete table")
        # The separate balance-page observation one minute later is a different valuation.
        at, nav, cash, p = (
            data["positions_observed_as_of"],
            data["positions_table_total_value"],
            data["cash_and_sweep"],
            positions(data["positions"], "shares", "market_value", "displayed_cost"),
        )
    else:
        raise ValueError("unsupported record format")
    return snapshot("primary", at, nav, cash, p, quality(at))


def household(data):
    outcomes = []
    for key, record in data["accounts"].items():
        alias = {"chase": "primary", "moomoo": "secondary"}.get(key)
        if alias is None:
            continue
        if record.get("currency") != "USD":
            continue
        if "balances_usd" not in record or not isinstance(
            record.get("positions"), list
        ):
            continue
        at = record.get("source", {}).get("positions_and_balances_reported_asof_et")
        if not at:
            continue
        b = record["balances_usd"]
        mapped = positions(
            record["positions"], "quantity_shares", "market_value_usd", "cost_usd"
        )
        outcomes.append(
            snapshot(
                alias,
                at,
                b["account_value"],
                b["cash_and_sweep_funds"],
                mapped,
                quality(at),
            )
        )
    return outcomes


def seed_data(base, price_path):
    raw = {f: (base / f).read_bytes() for f in BASE_FILES}

    def tab(k):
        return list(csv.DictReader(StringIO(raw[k].decode())))

    daily = tab("daily.csv")
    keys = {(r["window"], r["date"]) for r in daily}
    if len(keys) != 42 or len(daily) != 42:
        raise ValueError("incorrect Phase III daily baseline")
    original = []
    for r in tab("snapshots.csv"):
        original.append(
            {
                "account": "primary",
                "at": r["observed_at"],
                "nav": amount(r["nav"]),
                "cash": amount(r["cash"]),
                "gross": amount(r["holdings_value"]),
                "net": amount(r["holdings_value"]),
                "unrealized": amount(r["unrealized_pnl"]),
                "quality": quality(r["observed_at"]),
                "realized": None,
                "basis_id": None,
                "positions": [],
            }
        )
    import gzip

    bench = [
        {"date": r["date"], "level": amount(r["SPY"])}
        for r in csv.DictReader(
            StringIO(gzip.decompress(price_path.read_bytes()).decode())
        )
    ]
    # Only the frozen all-activity windows establish completeness. Dates outside these intervals remain unknown.
    flows = [
        {
            "account": "primary",
            "at": r["date"]
            + "T12:00:00"
            + ("-04:00" if r["date"] < "2026-11-01" else "-05:00"),
            "date_only": True,
            "kind": "account_only",
            "amount": amount(r["external_flow"]),
            "id": "legacy:" + r["date"],
        }
        for r in daily
        if amount(r["external_flow"])
    ]
    windows = [
        {
            "account": "primary",
            "start": "2026-09-02T00:00:00-04:00",
            "end": "2026-09-24T21:34:00-04:00",
        },
        {
            "account": "primary",
            "start": "2026-10-19T00:00:00-04:00",
            "end": "2026-11-23T19:24:00-05:00",
        },
    ]
    for w in windows:
        w["flow_ids"] = sorted(
            f["id"]
            for f in flows
            if instant(w["start"]) <= instant(f["at"]) <= instant(w["end"])
        )
    return raw, {
        "snapshots": original,
        "flows": flows,
        "windows": windows,
        "benchmarks": bench,
    }


def packet(data):
    """Normalized, private, digest-bound evidence. All flows and intervals belong to the named account."""
    if data.get("schema") != "performance-evidence-v1" or data.get("currency") != "USD":
        raise ValueError("invalid evidence packet")
    aliases = {"primary", "secondary"}
    evidence = {"snapshots": [], "windows": [], "flows": [], "benchmarks": []}
    for r in data.get("snapshots", []):
        if (
            r["account"] not in aliases
            or not r["complete"]
            or r["quality"] not in {"after_close", "intraday"}
        ):
            raise ValueError("incomplete account")
        if r.get("realized") is not None and not r.get("basis_id"):
            raise ValueError("basis identity required")
        normalized = [
            {
                "symbol": x["symbol"],
                "units": amount(x["units"]),
                "value": amount(x["value"]),
                "basis": amount(x["basis"]) if x.get("basis") is not None else None,
            }
            for x in r["positions"]
        ]
        evidence["snapshots"].append(
            snapshot(
                r["account"],
                r["at"],
                r["nav"],
                r["cash"],
                normalized,
                r["quality"],
                realized=amount(r["realized"])
                if r.get("realized") is not None
                else None,
                basis_id=r.get("basis_id"),
            )
        )
    for r in data.get("windows", []):
        if (
            r["account"] not in aliases
            or r.get("all_external_and_interaccount_flows") is not True
            or instant(r["start"]) >= instant(r["end"])
            or not isinstance(r.get("flow_ids"), list)
            or len(r["flow_ids"]) != len(set(r["flow_ids"]))
        ):
            raise ValueError("activity scope insufficient")
        evidence["windows"].append(
            {
                **{k: r[k] for k in ("account", "start", "end")},
                "flow_ids": sorted(r["flow_ids"]),
            }
        )
    for r in data.get("flows", []):
        instant(r["at"])
        if (
            r["account"] not in aliases
            or r["kind"] not in {"external", "interaccount"}
            or not r.get("id")
            or not amount(r["amount"])
        ):
            raise ValueError("unclassified flow")
        f = {k: r[k] for k in ("account", "at", "kind", "id")}
        f.update(amount=amount(r["amount"]), date_only=bool(r.get("date_only", False)))
        for key in ("transfer_id", "pre_nav", "household_pre_nav"):
            if r.get(key) is not None:
                f[key] = r[key] if key == "transfer_id" else amount(r[key])
        evidence["flows"].append(f)
    for b in data.get("benchmarks", []):
        from datetime import date

        date.fromisoformat(b["date"])
        if b.get("series") != "SPY total return" or amount(b["level"]) <= 0:
            raise ValueError("invalid benchmark")
        if (
            not b.get("previous_date")
            or amount(b["previous_level"]) <= 0
            or b["previous_date"] >= b["date"]
        ):
            raise ValueError(
                "benchmark requires a previous level anchored to the same series"
            )
        evidence["benchmarks"].append(
            {
                "date": b["date"],
                "level": amount(b["level"]),
                "previous_date": b["previous_date"],
                "previous_level": amount(b["previous_level"]),
            }
        )
    return evidence


def statement_windows(runtime, index, retain):
    """Account-dated, all-activity broker pages. Only completed dates enter a cash-flow window."""
    import hashlib
    from collections import defaultdict
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo

    et = ZoneInfo("America/New_York")
    boundary = instant("2026-11-23T19:24:00-05:00")
    output = {"snapshots": [], "flows": [], "windows": []}
    for w in index["windows"]:
        src = {}
        for k in ("observation", "activity"):
            path = (runtime / w[k]["path"]).resolve()
            if not path.is_relative_to(runtime.resolve()):
                raise ValueError("statement source outside runtime")
            body = path.read_bytes()
            if hashlib.sha256(body).hexdigest() != w[k]["sha256"]:
                raise ValueError("broker statement checksum mismatch")
            retain(body)
            src[k] = body
        o = json.loads(src["observation"])
        output["snapshots"] += household(o)
        at = instant(w["account_as_of"])
        if at <= boundary:
            continue
        c = o["accounts"]["chase"]["transactions"]
        if (
            "all transactions"
            not in str(c.get("filter", c.get("source_category", ""))).lower()
        ):
            continue
        rows = list(csv.DictReader(StringIO(src["activity"].decode())))
        if (
            len(rows) != w["rows"]
            or len(rows) != c["broker_reported_and_captured_row_count"]
        ):
            raise ValueError("incomplete statement page")
        if c.get("sha256") != w["activity"]["sha256"]:
            raise ValueError("transaction page identity mismatch")
        first = datetime.fromisoformat(
            c.get("filter_coverage_start") or w["first_date"]
        ).replace(tzinfo=et)
        last = datetime.fromisoformat(
            c.get("filter_coverage_end") or at.date().isoformat()
        ).replace(hour=23, minute=59, second=59, tzinfo=et)
        # Final-day mid-session captures lack a complete day. Never fabricate order relative to unknown-time transfers.
        if last.date() >= at.date():
            last = datetime.combine(
                at.date() - timedelta(days=1), time(23, 59, 59), tzinfo=et
            )
        first = max(first, boundary)
        if first >= last:
            continue
        bank = defaultdict(list)
        for r in rows:
            kind = r["transaction_type"].upper()
            if kind in {"SELL", "BUY", "DIVIDEND", "INTEREST", "REINVEST"}:
                continue
            if kind in {"DBS", "WDL"} and r["security_or_broker_code"] == "QACDS":
                continue
            if kind != "BNK" or "ACH" not in r["broker_display_description"].upper():
                raise ValueError("new unclassified account cash movement")
            d = datetime.fromisoformat(r["trade_date_et"]).replace(hour=12, tzinfo=et)
            if first < d <= last:
                bank[d.date().isoformat()].append(amount(r["amount_usd_displayed"]))
        ids = []
        for day, vals in bank.items():
            for ordinal, v in enumerate(sorted(vals)):
                # Stable multiplicity for identical same-date, same-amount bank rows seen in fully covered overlapping pages.
                entry = "bank:" + day + ":" + str(ordinal)
                ids.append(entry)
                output["flows"].append(
                    {
                        "id": entry,
                        "account": "primary",
                        "kind": "account_only",
                        "amount": v,
                        "at": datetime.fromisoformat(day)
                        .replace(hour=12, tzinfo=et)
                        .isoformat(),
                        "date_only": True,
                    }
                )
        output["windows"].append(
            {
                "account": "primary",
                "start": first.isoformat(),
                "end": last.isoformat(),
                "flow_ids": sorted(ids),
            }
        )
    return output
