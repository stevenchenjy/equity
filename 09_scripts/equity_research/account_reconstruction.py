"""Read a single completed, source-bound account reconstruction alongside the owner ledger."""
from __future__ import annotations

import csv
import gzip
import hashlib
import io
import json
import math
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

ARCHIVE = Path.home() / "Library/Application Support/EquityAccountResearch/performance.sqlite3"


def checked(condition):
    if not condition:
        raise ValueError("account reconstruction failed validation")


def source(db, digest):
    row = db.execute("select body from blobs where hash=?", (digest,)).fetchone()
    checked(row and hashlib.sha256(row[0]).hexdigest() == digest)
    return row[0]


def original_close_comparisons(db, view):
    """Reproduce the original close-aligned samples from NAV, activity and adjusted SPY levels."""
    names = dict(db.execute("select name,hash from baseline"))
    required = ["snapshots.csv", "daily.csv", "observed_intervals.csv"]
    checked(all(names[name] in view["inputs"] for name in required))
    def table(name):
        return list(csv.DictReader(io.StringIO(source(db, names[name]).decode())))
    navs = {r["observed_at"]: r for r in table("snapshots.csv")}
    activities = table("daily.csv")
    current = {(r["start"], r["end"]): r for r in view["intervals"] if r["account"] == "primary"}
    verified = []
    prices = {}
    for row in table("observed_intervals.csv"):
        pair = (row["from_observed"], row["to_observed"])
        if row["benchmark_close_alignment"] != "True" or row["flow_events"] != "0" or pair not in current:
            continue
        a, b = (navs[key] for key in pair)
        start, end = a["mark_session"], b["mark_session"]
        span = [v for v in activities if v["window"] == a["window"] and start < v["date"] <= end]
        checked(span and a["window"] == b["window"] and span[-1]["date"] == end
                and all(float(v["external_flow"]) == 0 for v in span))
        observed = current[pair]
        checked(observed["status"] == "measured" and observed["external_flow"] == 0)
        pnl = float(b["nav"]) - float(a["nav"])
        twr = pnl / float(a["nav"])
        levels = []
        origins = []
        for day in (start, end):
            key = json.dumps([day], separators=(",", ":"))
            fact = db.execute("select payload,source from facts where kind='benchmarks' and key=?", (key,)).fetchone()
            checked(fact and fact[1] in view["inputs"])
            if fact[1] not in prices:
                data = gzip.decompress(source(db, fact[1])).decode()
                prices[fact[1]] = {v["date"]: float(v["SPY"]) for v in csv.DictReader(io.StringIO(data))}
            level = prices[fact[1]][day]
            checked(level > 0 and level == json.loads(fact[0])["level"])
            levels.append(level)
            origins.append(fact[1])
        spy = levels[1] / levels[0] - 1
        checked(all(math.isclose(x, y, abs_tol=1e-9) for x, y in
            [(pnl, observed["economic_pnl"]), (twr, observed["twr"]), (spy, observed["benchmark_return"]),
             (twr, float(row["actual_holding_period_twr"])), (spy, float(row["spy_close_to_close"]))]))
        verified.append({"start": pair[0], "end": pair[1], "start_session": start, "end_session": end,
            "opening_nav": float(a["nav"]), "closing_nav": float(b["nav"]), "net_flow": 0,
            "net_pnl": round(pnl, 2), "twr": twr, "spy": spy, "active": twr-spy,
            "mark_residual_usd": [float(v["public_close_nav_minus_observed"]) for v in (a, b)],
            "evidence_sha256": sorted(set(origins + [names[name] for name in required]))})
    return verified


def account_reconstruction(path=ARCHIVE):
    if not path.is_file():
        return {"status": "archive_unavailable"}
    try:
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=3)) as db:
            db.execute("begin")
            row = db.execute("select r.id,r.checked_utc,v.digest from runs r left join published_account_views v "
                             "on r.id=v.run_id order by r.id desc limit 1").fetchone()
            checked(row and row[2])
            view = json.loads(source(db, row[2]))
            checked(view["schema"] == "actual_account_reconstruction_v1" and
                    (view["run_id"], view["as_of"]) == row[:2] and datetime.fromisoformat(row[1]).tzinfo is not None
                    and datetime.fromisoformat(row[1]) <= datetime.now(timezone.utc))
            for digest in view["inputs"]:
                source(db, digest)
            samples = original_close_comparisons(db, view)
            marks = {}
            for v in view["observations"]:
                checked(v["account"] in {"primary", "secondary"} and math.isfinite(v["nav"])
                        and abs(v["nav"] - v["cash"] - v["net"]) <= 0.021)
                marks.setdefault(datetime.fromisoformat(v["at"]), set()).add(v["account"])
            checked(len(view["observations"]) == view["coverage"]["unique_broker_observations"])
            missing = [{"at": at.isoformat(), "missing": sorted({"primary", "secondary"} - accounts)}
                       for at, accounts in sorted(marks.items()) if len(accounts) < 2]
            return {"status": "source_verified", "as_of": view["as_of"], "view_sha256": row[2],
                    "coverage": view["coverage"], "account_intervals": view["intervals"],
                    "combined_intervals": view["combined"], "missing_marks": missing, "close_comparisons": samples}
    except (OSError, sqlite3.Error, ValueError, TypeError, KeyError, ArithmeticError):
        return {"status": "archive_unverified"}


def render_reconstruction(view):
    lines = ["", "### Reconstructed broker performance", ""]
    if view.get("status") != "source_verified":
        return lines + ["The private account reconstruction is unavailable or could not be verified."]
    coverage = view["coverage"]
    lines += [f"Archive checked {view['as_of']}. Across {coverage['unique_broker_observations']} observed balances, "
              f"{coverage['flow_accounted_intervals']} intervals have activity coverage and "
              f"{coverage['exact_twr_intervals']} support time-weighted returns. "
              f"Combined measured intervals: {coverage['combined_account_measured_intervals']}.",
              "", "| Account | Observed interval | Net P&L | TWR | SPY total return |",
              "|---|---|---:|---:|---:|"]
    def pct(v):
        return "—" if v is None else f"{v:+.3%}"
    for r in view["account_intervals"]:
        pnl = r.get("economic_pnl")
        lines.append(f"| {r['account']} | {r['start']} to {r['end']} | "
                     + (r["status"] if pnl is None else f"${pnl:+,.2f}")
                     + f" | {pct(r.get('twr'))} | {pct(r.get('benchmark_return'))} |")
    aligned = [r for r in view["close_comparisons"] if all(abs(v) < 0.01 for v in r["mark_residual_usd"])]
    if aligned:
        r = aligned[-1]
        lines += ["", f"Reproduced Chase interval using the {r['start_session']} and {r['end_session']} closes. "
                  f"Observed NAV moved from ${r['opening_nav']:,.2f} to ${r['closing_nav']:,.2f} "
                  f"with ${r['net_flow']:,.2f} external flow. Chase returned {r['twr']:+.3%}, "
                  f"SPY returned {r['spy']:+.3%} and the difference was {100*r['active']:+.3f} percentage points."]
    for r in view["combined_intervals"]:
        lines.append(f"Combined {r['start']} through {r['end']} — {r['status']}.")
    if view["missing_marks"]:
        accounts = {"primary": "Chase", "secondary": "Moomoo"}
        dates = ", ".join(dict.fromkeys(v["at"][:10] + " (" + ", ".join(accounts[k] for k in v["missing"]) + ")" for v in view["missing_marks"]))
        lines.extend(["", "Missing synchronized account marks by date and account: " + dates + "."])
    lines += ["", "SPY uses adjusted regular-session closes for eligible after-close observations. "
              "The JSON preserves individual observation clocks, reproduced close comparisons and mark residuals."]
    return lines
