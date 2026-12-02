"""Offline private research capture. Sources are read-only; all writes target a private SQLite archive."""

import argparse
import csv
import hashlib
import itertools
import json
import os
import sqlite3
import tempfile
from bisect import bisect_right
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from measurement import combined, instant, interval_result
from sources import (
    BASE_FILES,
    HISTORICAL,
    SOURCE_DIR,
    STATEMENTS,
    household,
    packet,
    seed_data,
    source_snapshot,
    statement_windows,
)

ET = ZoneInfo("America/New_York")
DEFAULT = Path.home() / "Library/Application Support/EquityAccountResearch"
PERF = "05_risk_and_positions/performance_observations.local.jsonl"


def dump(value):
    return json.dumps(
        value,
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
        allow_nan=False,
    )


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def safe_root(path):
    path = path.expanduser().resolve()
    if any((p / ".git").exists() for p in (path, *path.parents)):
        raise ValueError("choose a private directory outside Git")
    os.umask(0o077)
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    if path.stat().st_mode & 0o077:
        raise ValueError("private directory must have mode 0700")
    return path


def db_open(root):
    db = sqlite3.connect(root / "performance.sqlite3", timeout=45)
    db.execute("pragma foreign_keys=on")
    db.executescript("""
    create table if not exists blobs(hash text primary key, body blob not null);
    create table if not exists baseline(name text primary key, hash text not null references blobs(hash));
    create table if not exists sources(hash text primary key references blobs(hash), format text not null, ingested_utc text not null);
    create table if not exists facts(kind text not null,key text not null,payload text not null,source text not null references blobs(hash),primary key(kind,key));
    create table if not exists parsed(hash text not null references blobs(hash), version integer not null, primary key(hash,version));
    create table if not exists snapshot_supplements(key text not null, source text not null references blobs(hash), payload text not null, primary key(key,source));
    create table if not exists pending_inputs(path text primary key, kind text not null, issue text not null, last_checked text not null);
    create table if not exists runs(id integer primary key,checked_utc text not null,files integer not null,new_sources integer not null,new_facts integer not null);
    """)
    return db


def store_blob(db, raw):
    h = sha(raw)
    db.execute("insert or ignore into blobs values (?,?)", (h, raw))
    return h


def merge_snapshot(base, others):
    merged = base.copy()
    for row in others:
        for key in ["cash", "nav", "gross", "net", "unrealized", "realized"]:
            if (
                row.get(key) is not None
                and merged.get(key) is not None
                and abs(merged[key] - row[key]) > 0.0200001
            ):
                raise ValueError(
                    "two source balances or cost fields disagree at the same timestamp"
                )
            if merged.get(key) is None:
                merged[key] = row.get(key)
        if (
            merged.get("positions")
            and row.get("positions")
            and {p["symbol"]: p["units"] for p in merged["positions"]}
            != {p["symbol"]: p["units"] for p in row["positions"]}
        ):
            raise ValueError("conflicting holdings")
        if not merged.get("positions") and row.get("positions"):
            merged["positions"] = row["positions"]
        if (
            merged.get("basis_id")
            and row.get("basis_id")
            and merged["basis_id"] != row["basis_id"]
        ):
            raise ValueError("cost-basis identity conflict")
        if not merged.get("basis_id"):
            merged["basis_id"] = row.get("basis_id")
    return merged


def insert(db, info, h):
    for kind, rows in info.items():
        if kind not in {"snapshots", "flows", "windows", "benchmarks"}:
            raise ValueError("unknown evidence type")
        for r in rows:
            key = {
                "snapshots": ("account", "at"),
                "flows": ("account", "id"),
                "windows": ("account", "start", "end"),
                "benchmarks": ("date",),
            }[kind]
            key = dump(
                [
                    instant(r[k]).astimezone(UTC).isoformat()
                    if k in {"at", "start", "end"}
                    else r[k]
                    for k in key
                ]
            )
            if kind == "benchmarks" and "previous_date" in r:
                anchor = db.execute(
                    "select payload from facts where kind='benchmarks' and key=?",
                    (dump([r["previous_date"]]),),
                ).fetchone()
                if (
                    not anchor
                    or abs(json.loads(anchor[0])["level"] - r["previous_level"]) > 1e-8
                ):
                    raise ValueError("benchmark anchoring failed")
                r = {"date": r["date"], "level": r["level"]}
            existing = db.execute(
                "select payload from facts where kind=? and key=?", (kind, key)
            ).fetchone()
            if existing:
                old = json.loads(existing[0])
                if old == r:
                    continue
                # The baseline's observed NAV is retained even when another copy omits or adds tax basis.
                if kind == "snapshots":
                    known = merge_snapshot(
                        old,
                        [
                            json.loads(x[0])
                            for x in db.execute(
                                "select payload from snapshot_supplements where key=? order by source",
                                (key,),
                            )
                        ],
                    )
                    updated = merge_snapshot(known, [r])
                    if updated != known:
                        db.execute(
                            "insert or ignore into snapshot_supplements values(?,?,?)",
                            (key, h, dump(r)),
                        )
                    continue
                raise ValueError("conflicting evidence needs source reconciliation")
            db.execute("insert into facts values(?,?,?,?)", (kind, key, dump(r), h))


def seed(db, base, prices):
    if db.execute("select count(*) from baseline").fetchone()[0]:
        return
    raw, evidence = seed_data(base, prices)
    with db:
        for label, body in raw.items():
            db.execute(
                "insert into baseline values(?,?)", (label, store_blob(db, body))
            )
        manifest = json.loads((base / "evidence/sha256.json").read_bytes())
        for name, ident in manifest.items():
            body = (base / "evidence" / name).read_bytes()
            if sha(body) != ident:
                raise ValueError("frozen Phase III source changed")
            db.execute(
                "insert into baseline values(?,?)",
                ("source/" + name, store_blob(db, body)),
            )
        for file in ["public_closes.csv", "public_quotes_receipt.json"]:
            db.execute(
                "insert into baseline values(?,?)",
                (file, store_blob(db, (base / file).read_bytes())),
            )
        if (
            sha((base / "public_closes.csv").read_bytes())
            != json.loads((base / "public_quotes_receipt.json").read_bytes())[
                "csv_sha256"
            ]
        ):
            raise ValueError("frozen public marks changed")
        for kind, rows in evidence.items():
            source = (
                prices.read_bytes()
                if kind == "benchmarks"
                else raw["snapshots.csv" if kind == "snapshots" else "daily.csv"]
            )
            insert(db, {kind: rows}, store_blob(db, source))


def validated_perf(raw):
    chain = ""
    rows = []
    for line in raw.splitlines():
        r = json.loads(line)
        if (
            r["previous_entry_sha256"] != chain
            or sha(dump({k: v for k, v in r.items() if k != "entry_sha256"}).encode())
            != r["entry_sha256"]
        ):
            raise ValueError("performance chain damaged")
        chain = r["entry_sha256"]
        rows.append(r)
    facts = {"snapshots": [], "windows": [], "flows": []}
    for r in rows:
        # The deployed stream is not account-addressed. Admission is scoped to its original primary USD account.
        if r.get("currency") != "USD":
            raise ValueError("unsupported currency")
        if r["kind"] == "nav":
            nav = float(r["nav"])
            cash = float(r["actual_cash"])
            securities = float(r["securities_value"])
            if (
                not r["complete_account"]
                or r["cash_basis"] != "broker_observed_actual"
                or abs(nav - cash - securities) > 0.011
                or nav <= 0
            ):
                raise ValueError("unverified NAV")
            # The aggregated securities value alone cannot disclose gross exposure of a future short portfolio.
            facts["snapshots"].append(
                {
                    "account": "primary",
                    "at": r["observed_at"],
                    "nav": nav,
                    "cash": cash,
                    "gross": None,
                    "net": securities,
                    "unrealized": None,
                    "quality": "after_close"
                    if r["valuation_basis"] == "broker_close"
                    else "intraday",
                    "realized": None,
                    "basis_id": None,
                    "positions": [],
                }
            )
        elif r["kind"] == "external_flow":
            if (
                r.get("status") != "posted_confirmed"
                or not r.get("transaction_id")
                or r.get("flow_type") not in {"deposit", "withdrawal"}
            ):
                raise ValueError("unconfirmed external flow")
            amount = float(r["amount"])
            if not amount or (amount > 0) != (r["flow_type"] == "deposit"):
                raise ValueError("incorrect signed flow")
            facts["flows"].append(
                {
                    "account": "primary",
                    "id": r["transaction_id"],
                    "amount": amount,
                    "at": r["occurred_at"],
                    "kind": "account_only",
                    "date_only": False,
                }
            )
        elif r["kind"] == "interval_review":
            if not all(
                r.get(k) is True
                for k in (
                    "cash_flow_history_complete",
                    "holdings_history_reconciled",
                    "fees_income_corporate_actions_reconciled",
                )
            ):
                continue
            refs = {x["record_id"]: x for x in rows}
            a, b = refs[r["start_nav_id"]], refs[r["end_nav_id"]]
            active = [
                x
                for x in rows
                if x["kind"] == "external_flow"
                and instant(a["observed_at"])
                < instant(x["occurred_at"])
                <= instant(b["observed_at"])
            ]
            if set(r["external_flow_ids"]) != {
                x["record_id"] for x in active
            } or instant(r["confirmed_at"]) < instant(b["observed_at"]):
                raise ValueError("incomplete certified flow list")
            facts["windows"].append(
                {
                    "account": "primary",
                    "start": a["observed_at"],
                    "end": b["observed_at"],
                    "flow_ids": sorted(x["transaction_id"] for x in active),
                }
            )
        else:
            raise ValueError("unsupported canonical ledger entry")
    return facts


def consistent_windows(db):
    flows = extract(db, "flows")
    for w in extract(db, "windows"):
        if "flow_ids" not in w:
            continue
        seen = {
            f["id"]
            for f in flows
            if f["account"] == w["account"]
            and instant(w["start"]) < instant(f["at"]) <= instant(w["end"])
        }
        if seen != set(w["flow_ids"]):
            raise ValueError("flow register conflicts with a certified window")


def add_source(db, kind, path, runtime, inbox, start):
    raw = path.read_bytes()
    h = sha(raw)
    # Original byte-named custody files and owner-attached sources must validate before parsing.
    if kind == "household" and path.stem != h:
        raise ValueError("household source content hash changed")
    is_new = db.execute("select 1 from sources where hash=?", (h,)).fetchone() is None
    if db.execute("select 1 from parsed where hash=? and version=1", (h,)).fetchone():
        return False
    data = None if kind == "perf" else json.loads(raw)
    if kind == "packet":
        ref = data["source"]
        location = (inbox / ref["file"]).resolve()
        if not location.is_relative_to(inbox.resolve()) or location == path.resolve():
            raise ValueError("packet needs a local source under its private inbox")
        raw_evidence = location.read_bytes()
        if sha(raw_evidence) != ref["sha256"]:
            raise ValueError("private supporting evidence digest mismatch")
        store_blob(db, raw_evidence)
        info = packet(data)
    elif kind == "household":
        info = {"snapshots": household(data)}
    elif kind == "statement":
        info = statement_windows(runtime, data, lambda b: store_blob(db, b))
    elif kind == "perf":
        info = validated_perf(raw)
        for line in raw.splitlines():
            row = json.loads(line)
            p = Path(row["source_reference"])
            if not p.is_absolute():
                p = runtime / p
            p = p.resolve()
            if not any(
                p.is_relative_to(z.resolve())
                for z in [runtime, Path.home() / "Documents/equity"]
            ):
                raise ValueError("canonical receipt is outside authorized roots")
            bound = p.read_bytes()
            if sha(bound) != row["source_sha256"]:
                raise ValueError("canonical evidence digest mismatch")
            store_blob(db, bound)
    else:
        info = {"snapshots": [source_snapshot(kind, data)]}
    for group, field in [("snapshots", "at"), ("flows", "at"), ("windows", "end")]:
        if any(instant(row[field]) > start for row in info.get(group, [])):
            raise ValueError("evidence dated after capture")
    store_blob(db, raw)
    insert(db, info, h)
    consistent_windows(db)
    db.execute(
        "insert or ignore into sources values(?,?,?)", (h, kind, start.isoformat())
    )
    db.execute("insert into parsed values(?,1)", (h,))
    return is_new


def collect(db, runtime, inbox):
    dir_ = runtime / "05_risk_and_positions/household_sources.local"
    if not dir_.is_dir():
        raise OSError("authorized private inventory root is unavailable")
    paths = [(name, runtime / SOURCE_DIR / rel) for name, rel in HISTORICAL.items()]
    paths.extend(
        ("household", p)
        for p in sorted(dir_.glob("*.json"))
        if not p.name.endswith(".manifest.json")
    )
    paths.append(("statement", runtime / STATEMENTS))
    paths.append(("perf", runtime / PERF))
    paths.extend(("packet", p) for p in sorted(inbox.glob("*.packet.json")))
    start = datetime.now(UTC)
    seen = 0
    files = 0
    db.execute("begin immediate")
    try:
        before = db.execute("select count(*) from facts").fetchone()[0]
        for kind, path in paths:
            files += 1
            db.execute("savepoint candidate")
            try:
                fresh = add_source(db, kind, path, runtime, inbox, start)
                seen += int(fresh)
                db.execute("release candidate")
                db.execute("delete from pending_inputs where path=?", (str(path),))
            except (KeyError, TypeError, ValueError, OSError) as exc:
                db.execute("rollback to candidate")
                db.execute("release candidate")
                db.execute(
                    "insert or replace into pending_inputs values(?,?,?,?)",
                    (
                        str(path),
                        kind,
                        type(exc).__name__ + ": " + str(exc),
                        start.isoformat(),
                    ),
                )
        consistent_windows(db)
        after = db.execute("select count(*) from facts").fetchone()[0]
        db.execute(
            "insert into runs(checked_utc,files,new_sources,new_facts) values(?,?,?,?)",
            (start.isoformat(), files, seen, after - before),
        )
        db.commit()
    except BaseException:
        db.rollback()
        raise
    return seen, after - before


def extract(db, kind):
    result = []
    for key, raw in db.execute(
        "select key,payload from facts where kind=? order by key", (kind,)
    ):
        value = json.loads(raw)
        if kind == "snapshots":
            value = merge_snapshot(
                value,
                [
                    json.loads(x[0])
                    for x in db.execute(
                        "select payload from snapshot_supplements where key=? order by source",
                        (key,),
                    )
                ],
            )
        result.append(value)
    return result


def benchmark(row, a, b, benchmarks, dates):
    if (
        row["status"] == "measured"
        and a["quality"] == b["quality"] == "after_close"
        and row["twr"] is not None
    ):
        pair = []
        for s in (a, b):
            day = instant(s["at"]).astimezone(ET).date()
            # A holiday/weekend uses the preceding session only when the calendar bracket is observed.
            i = bisect_right(dates, day.isoformat()) - 1
            if (
                i < 0
                or day.isoformat() > dates[-1]
                or (day.isoformat() != dates[i] and day.weekday() < 5)
            ):
                break
            pair.append(benchmarks[dates[i]])
        if len(pair) == 2:
            row["benchmark_return"] = pair[1] / pair[0] - 1
            row["active_return"] = row["twr"] - row["benchmark_return"]


def build(db):
    obs = extract(db, "snapshots")
    flows = extract(db, "flows")
    windows = extract(db, "windows")
    benchmarks = {r["date"]: r["level"] for r in extract(db, "benchmarks")}
    dates = sorted(benchmarks)
    accounts = ("primary", "secondary")
    groups = {k: [] for k in accounts}
    intervals = []
    for k in accounts:
        groups[k] = sorted(
            (r for r in obs if r["account"] == k), key=lambda r: instant(r["at"])
        )
        for a, b in zip(groups[k], groups[k][1:]):
            row = interval_result(
                a,
                b,
                [f for f in flows if f["account"] == k],
                [w for w in windows if w["account"] == k],
            )
            benchmark(row, a, b, benchmarks, dates)
            intervals.append(row)
    by = {k: {instant(s["at"]): s for s in groups[k]} for k in accounts}
    common = sorted(set(by["primary"]) & set(by["secondary"]))
    household_rows = []
    for t, u in itertools.pairwise(common):
        household_rows.append(
            {
                "start": t.isoformat(),
                "end": u.isoformat(),
                **combined(
                    {k: by[k][t] for k in accounts},
                    {k: by[k][u] for k in accounts},
                    flows,
                    {k: [w for w in windows if w["account"] == k] for k in accounts},
                    accounts,
                ),
            }
        )
        if all(
            by[k][t]["quality"] == by[k][u]["quality"] == "after_close"
            for k in accounts
        ):
            benchmark(
                household_rows[-1],
                by["primary"][t],
                by["primary"][u],
                benchmarks,
                dates,
            )
    return obs, intervals, household_rows


def atomic_write(path, raw):
    if isinstance(raw, str):
        raw = raw.encode()
    fd, temp = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp, path)
    finally:
        Path(temp).unlink(missing_ok=True)


def baseline_checks(new, preserved):
    with (preserved / "daily.csv").open() as f:
        by_date = {r["date"]: r for r in csv.DictReader(f)}
    with (preserved / "holdings.csv").open() as f:
        holdings = list(csv.DictReader(f))
    result = []
    dates = sorted(by_date)
    for obs in new:
        if (
            obs["account"] != "primary"
            or obs["quality"] != "after_close"
            or not obs["positions"]
        ):
            continue
        timestamp = instant(obs["at"]).astimezone(ET)
        day = timestamp.date().isoformat()
        i = bisect_right(dates, day) - 1
        if i < 0 or (
            day != dates[i]
            and (
                timestamp.weekday() < 5
                or (timestamp.date() - datetime.fromisoformat(dates[i]).date()).days > 3
            )
        ):
            continue
        marked = by_date[dates[i]]
        units = {
            r["symbol"]: round(float(r["shares"]), 7)
            for r in holdings
            if r["date"] == dates[i]
        }
        result.append(
            {
                "at": obs["at"],
                "mark_date": dates[i],
                "share_identity": units
                == {r["symbol"]: round(r["units"], 7) for r in obs["positions"]},
                "cash_difference": obs["cash"] - float(marked["cash"]),
                "public_mark_minus_broker": float(marked["marked_nav"]) - obs["nav"],
            }
        )
    return result


def summary(db, root):
    obs, intervals, household_rows = build(db)
    preserved = root / "phase_iii"
    preserved.mkdir(exist_ok=True)
    for name, raw, h in db.execute(
        "select baseline.name,body,blobs.hash from baseline join blobs on blobs.hash=baseline.hash"
    ):
        if sha(raw) != h:
            raise ValueError("archived source failed integrity check")
        if name in BASE_FILES:
            target = preserved / name
            if target.exists():
                if sha(target.read_bytes()) != h:
                    raise ValueError("preserved Phase III output was modified")
            else:
                atomic_write(target, raw)
    if not (preserved / "daily.csv").is_file():
        raise ValueError("seed the original research archive first")
    legacy = list(csv.DictReader((preserved / "snapshots.csv").open()))
    baseline = {("primary", instant(r["observed_at"])) for r in legacy}
    new = [s for s in obs if (s["account"], instant(s["at"])) not in baseline]
    checks = baseline_checks(new, preserved)
    atomic_write(root / "additional_crosschecks.json", dump(checks))
    at = {
        k: {instant(r["at"]): r for r in obs if r["account"] == k}
        for k in ["primary", "secondary"]
    }
    whole = []
    for t in sorted(set(at["primary"]) & set(at["secondary"])):
        values = [v[t] for v in at.values()]
        whole.append(
            {
                "at": t.isoformat(),
                **{
                    k: sum(v[k] for v in values)
                    if all(v.get(k) is not None for v in values)
                    else None
                    for k in ["nav", "cash", "gross", "net", "unrealized"]
                },
            }
        )
    atomic_write(root / "combined_snapshots.json", dump(whole))
    measured = [r for r in intervals if r["status"] == "measured"]
    view = [
        "# Private account coverage and performance",
        "",
        "These amounts are USD. A missing return indicates incomplete flow evidence for that interval. Account values from different observation times are retained separately.",
        "",
        "| Observed | Account | NAV | Cash and sweep | Gross exposure | Unrealized P&L |",
        "|---|---|---:|---:|---:|---:|",
    ]
    fnum = lambda x: "—" if x is None else f"{x:,.2f}"
    fpct = lambda x: "—" if x is None else f"{x:.2%}"
    for r in sorted(obs, key=lambda o: (o["account"], instant(o["at"]))):
        view.append(
            f"| {r['at']} | {r['account']} | {fnum(r['nav'])} | {fnum(r['cash'])} | {fpct(r['gross'] / r['nav'] if r.get('gross') is not None else None)} | {fnum(r.get('unrealized'))} |"
        )
    view += [
        "",
        "| From | To | Scope | Net external flows | Net P&L | TWR | Period MWR | SPY total return |",
        "|---|---|---|---:|---:|---:|---:|---:|",
    ]
    for r in intervals:
        view.append(
            f"| {r['start']} | {r['end']} | {r['status']} | {fnum(r.get('external_flow'))} | {fnum(r.get('economic_pnl'))} | {fpct(r.get('twr'))} | {fpct(r.get('mwr_period'))} | {fpct(r.get('benchmark_return'))} |"
        )
    view += [
        "",
        "The original private report includes fully observed flat-to-flat realized trade P&L, earlier marked windows and strategy comparisons. Current intervals include period realized P&L only where the endpoints supply the same cumulative broker-basis series. The separate interval JSON records missing values explicitly.",
        "",
        "[Preserved Phase III report](phase_iii/ACCOUNT_REPORT.md) · [Preserved strategy comparisons](phase_iii/STRATEGY_COMPARISON.md)",
    ]
    atomic_write(root / "ACCOUNT_REPORT.md", "\n".join(view) + "\n")
    report = {
        "phase_iii_daily_marks_preserved": sum(
            1 for _ in csv.DictReader((preserved / "daily.csv").open())
        ),
        "phase_iii_full_outputs_preserved": len(BASE_FILES),
        "phase_iii_broker_observations_preserved": len(legacy),
        "unique_broker_observations": len(obs),
        "additional_broker_observations": len(new),
        "additional_after_close_checks_against_original_marks": len(checks),
        "matching_additional_share_cash_and_nav_checks": sum(
            r["share_identity"]
            and abs(r["cash_difference"]) <= 0.02
            and abs(r["public_mark_minus_broker"]) <= 0.02
            for r in checks
        ),
        "separate_accounts_with_reconciled_nav": len({s["account"] for s in obs}),
        "adjacent_observation_intervals": len(intervals),
        "inputs_pending_local_review": db.execute(
            "select count(*) from pending_inputs"
        ).fetchone()[0],
        "flow_accounted_intervals": len(measured),
        "exact_twr_intervals": sum(r.get("twr") is not None for r in measured),
        "money_weighted_intervals": sum(
            r.get("mwr_period") is not None for r in measured
        ),
        "benchmark_comparable_intervals": sum(
            r.get("active_return") is not None for r in measured
        ),
        "unverified_flow_intervals": len(intervals) - len(measured),
        "combined_synchronized_valuations": len(whole),
        "combined_account_measured_intervals": sum(
            r["status"] == "measured" for r in household_rows
        ),
    }
    atomic_write(root / "observations.json", dump(obs))
    atomic_write(root / "intervals.json", dump(intervals))
    atomic_write(root / "combined.json", dump(household_rows))
    atomic_write(
        root / "coverage.json", json.dumps(report, indent=2, sort_keys=True) + "\n"
    )
    return report


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--state", type=Path, default=DEFAULT)
    p.add_argument("--runtime", type=Path, default=Path.home() / "LocalRuntime/equity")
    p.add_argument("--seed", type=Path)
    p.add_argument("--benchmark-prices", type=Path)
    p.add_argument("--public-summary", type=Path)
    p.add_argument(
        "--report-only",
        action="store_true",
        help="Read the private archive without polling local evidence",
    )
    p.add_argument(
        "--freeze-vintage",
        help="Save a private, one-time SQLite checkpoint under vintages/",
    )
    p.add_argument(
        "--from-vintage",
        type=Path,
        help="Restore a private checkpoint into a new state directory and report without collecting",
    )
    args = p.parse_args()
    root = safe_root(args.state)
    inbox = root / "inbox"
    inbox.mkdir(exist_ok=True)
    if args.seed and not args.benchmark_prices:
        p.error("--benchmark-prices is required to seed")
    import fcntl

    with (root / "capture.lock").open("a") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        if args.from_vintage:
            if (root / "performance.sqlite3").exists():
                raise ValueError("restore requires an empty state directory")
            body = args.from_vintage.read_bytes()
            if (
                sha(body)
                != args.from_vintage.with_suffix(".sha256").read_text().strip()
            ):
                raise ValueError("private vintage digest changed")
            atomic_write(root / "performance.sqlite3", body)
        db = db_open(root)
        try:
            if args.seed:
                seed(db, args.seed, args.benchmark_prices)
            if not db.execute("select 1 from baseline").fetchone():
                raise ValueError("seed the archive before collecting")
            seen, facts = (
                (0, 0)
                if args.report_only or args.from_vintage
                else collect(db, args.runtime, inbox)
            )
            if args.freeze_vintage:
                label = args.freeze_vintage
                if not all(c in "0123456789-" for c in label) or len(label) != 10:
                    raise ValueError("use a YYYY-MM-DD vintage")
                folder = root / "vintages"
                folder.mkdir(exist_ok=True)
                dst = folder / (label + ".sqlite3")
                if dst.exists():
                    raise ValueError("checkpoint already exists")
                fd, name = tempfile.mkstemp(dir=folder)
                os.close(fd)
                try:
                    stage = sqlite3.connect(name)
                    try:
                        db.backup(stage)
                    finally:
                        stage.close()
                    os.link(name, dst)
                    atomic_write(
                        dst.with_suffix(".sha256"), sha(dst.read_bytes()) + "\n"
                    )
                finally:
                    Path(name).unlink(missing_ok=True)
            report = summary(db, root)
            if args.public_summary:
                atomic_write(
                    args.public_summary,
                    json.dumps(report, sort_keys=True, indent=2) + "\n",
                )
            print(
                f"Captured {seen} new source versions and {facts} new evidence records. {report['phase_iii_daily_marks_preserved']} baseline daily valuations verified."
            )
        finally:
            db.close()


if __name__ == "__main__":
    main()
