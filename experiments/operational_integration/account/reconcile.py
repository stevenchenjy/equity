"""Reconcile authorized local records on a private copy and preserve each dated run."""

import argparse
from collections import Counter
from contextlib import closing
from datetime import UTC, datetime, date
from hashlib import sha256
import fcntl
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import time

from experiments.phase_vi_hardening.reporting.custody import private_directory, read
from .performance import windows
from .records import live_links

BASE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(BASE / "phase_iv/account"))
import capture as legacy

LIVE = Path.home() / "Library/Application Support/EquityAccountResearch"
PRIVATE = Path.home() / "Library/Application Support/EquityIntegrationAccount"
RUNTIME = Path.home() / "LocalRuntime/equity"


def write(path, data):
    path.write_text(json.dumps(data, sort_keys=True, indent=2, allow_nan=False) + "\n")


def copy_account_database(home, target):
    with (home / "capture.lock").open("rb") as lock:
        deadline = time.monotonic() + 15
        while True:
            try:
                fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise TimeoutError("original account collector busy")
                time.sleep(0.05)
        with (
            closing(
                sqlite3.connect(
                    (home / "performance.sqlite3").as_uri() + "?mode=ro", uri=True
                )
            ) as src,
            closing(sqlite3.connect(target)) as dst,
        ):
            src.backup(dst)
    os.chmod(target, 0o600)


def verify_saved(folder):
    manifest = json.loads(read(folder / "report-manifest.json", private=True))
    for name, h in manifest.items():
        file = folder / name
        if (
            not file.resolve().is_relative_to(folder)
            or file.is_symlink()
            or sha256(read(file, private=True)).hexdigest() != h
        ):
            raise ValueError("dated private report digest failed")
    return json.loads(read(folder / "coverage-integration.json", private=True))


def input_pair(broker_dir):
    private_directory(broker_dir)
    return [
        sha256(read(broker_dir / name, private=True)).hexdigest()
        for name in ("accounts.json", "account-marks.json")
    ]


def calculation_version():
    files = [
        Path(__file__).parent / (name + ".py")
        for name in ("reconcile", "daily", "lots", "sync", "performance", "records")
    ]
    files += [
        BASE / "phase_iv/account" / (name + ".py")
        for name in ("capture", "sources", "measurement")
    ]
    return sha256(
        b"".join(p.name.encode() + b"\0" + p.read_bytes() + b"\0" for p in files)
    ).hexdigest()


def reconcile(
    private=PRIVATE, runtime=RUNTIME, live=LIVE, broker_dir=None, report_key=None
):
    os.umask(0o077)
    private = Path(private).absolute()
    if any((ancestor / ".git").exists() for ancestor in (private, *private.parents)):
        raise ValueError("account reports require a private directory outside Git")
    if private.is_relative_to(live) or private.is_relative_to(runtime):
        raise ValueError("account reports require an independent research directory")
    private_directory(private, create=True)
    method = calculation_version()
    at = datetime.now(UTC)
    final = private / at.strftime("%Y%m%dT%H%M%S%fZ")
    expected = None
    if report_key:
        if (
            date.fromisoformat(report_key).isoformat() != report_key
            or date.fromisoformat(report_key) > at.date()
        ):
            raise ValueError("expected elapsed ISO session")
        expected = input_pair(broker_dir)
        version = sha256(" ".join([method, *expected]).encode()).hexdigest()
        root = private_directory(
            private, private / "scheduled" / report_key, create=True
        )
        final = root / version
        if final.exists():
            private_directory(private, final)
            return final, verify_saved(final)
    with tempfile.TemporaryDirectory(prefix=".stage-", dir=private) as tmp:
        work = Path(tmp) / "research"
        work.mkdir(mode=0o700)
        copy_account_database(live, work / "performance.sqlite3")
        with closing(legacy.db_open(work)) as db:
            before = len(legacy.extract(db, "snapshots"))
            new_sources, new_facts = legacy.collect(db, runtime, live / "inbox")
            history = legacy.summary(db, work)
            observations = legacy.extract(db, "snapshots")
            flows = legacy.extract(db, "flows")
            covers = legacy.extract(db, "windows")
            bench = {x["date"]: x["level"] for x in legacy.extract(db, "benchmarks")}
            dates = sorted(bench)
            adjacent = json.loads((work / "intervals.json").read_bytes())
            periods = windows(
                observations,
                adjacent,
                flows,
                covers,
                lambda r, a, b: legacy.benchmark(r, a, b, bench, dates),
            )
            active = db.execute(
                "select files from runs order by checked_utc desc limit 1"
            ).fetchone()[0]
        actual, links = live_links(runtime, work, at)
        write(work / "confirmed-fills.json", list(actual.values()))
        write(work / "recommendation-links.json", links)
        write(work / "continuous-periods.json", periods)
        from .sync import broker_comparison

        broker = broker_comparison(broker_dir, at, work, actual)
        write(work / "broker-comparison.json", broker)
        outcome = {
            "observed_at": at.isoformat(),
            "calculation_sha256": method,
            "authorized_local_sources_examined": active,
            "new_source_versions": new_sources,
            "new_local_facts": new_facts,
            "new_local_valuations": len(observations) - before,
            "local_measurement": history,
            "confirmed_fills": len(actual),
            "explicitly_linked_fills": len({x["execution_id"] for x in links}),
            "link_types": dict(Counter(x["binding"] for x in links)),
            "link_chronology": dict(Counter(x["chronology"] for x in links)),
            "attributed_fill_pnl_count": 0,
            "continuous_windows": dict(Counter(x["family"] for x in periods)),
            "broker": broker["coverage"],
        }
        write(work / "coverage-integration.json", outcome)
        report = [
            "# Two-account reconciliation",
            "",
            f"Checked {at.isoformat()}. The dated local capture examined {active} sources. The detailed values below are private.",
            "",
            "| Series | Start | End | Intervals | TWR | Period MWR | SPY | Net P&L (USD) |",
            "|---|---|---|---:|---:|---:|---:|---:|",
        ]

        def pct(v):
            return "—" if v is None else f"{v:.2%}"

        for r in periods:
            report.append(
                f"| {r['family']} | {r['start']} | {r['end']} | {r['adjacent_intervals']} | {pct(r.get('twr'))} | {pct(r.get('mwr_period'))} | {pct(r.get('benchmark_return'))} | {r['economic_pnl']:,.2f} |"
            )
        report += [
            "",
            "Each row spans consecutive supported intervals in one account. The two series overlap. Do not add rows. Dated transfers enter the investor return once. Missing activity breaks the series.",
            "",
            f"Verified {len(actual)} applied executions. {len(links)} reference a specific archived plan or delivery. Historical recommendation-attributable P&L remains unknown.",
            "",
            broker["message"],
            "",
            "[Broker inventory and time alignment](broker-comparison.json) · [Local valuations, cash flows and attribution](ACCOUNT_REPORT.md) · [Confirmed fills](confirmed-fills.json)",
        ]
        pending = (broker.get("account_at_receipt") or {}).get("assets_in_transit")
        if pending:
            report += [
                "",
                f"The broker reported USD {pending:,.2f} in assets in transit included in account NAV. The cash ledger and historical closing series use posted cash.",
            ]
        if broker.get("measurement_blocker"):
            report += ["", "Unresolved evidence: " + broker["measurement_blocker"]]
        if broker.get("moomoo_daily"):
            report += [
                "",
                "## Dated exchange-close comparison",
                "",
                "| Accounts | From | To | Sessions | Gross-accrual P&L (USD) | TWR and period MWR | Cash-basis return | SPY | Active (pp) |",
                "|---|---|---|---:|---:|---:|---:|---:|---:|",
            ]
            for name in ("moomoo", "household"):
                for r in broker[name + "_periods"]:
                    active = (
                        "—"
                        if r["active_return"] is None
                        else f"{100 * r['active_return']:.2f}"
                    )
                    report.append(
                        f"| {name} | {r['start']} | {r['end']} | {r['elapsed_sessions']} | {r['gross_accrual_pnl']:,.2f} | {pct(r['twr'])} | {pct(r['cash_basis_return'])} | {pct(r['spy_total_return'])} | {active} |"
                    )
            report += [
                "",
                "Moomoo posted credits are included. Moomoo gross-accrual NAV counts declared distributions due on opening units. The household combines that Moomoo value with Chase NAV on its historical cash-posting basis. Each displayed return window excludes intervening owner funding. The latest post-close bar has no provider finality flag. Actual statement NAV and these reconstructed closing values have different clocks.",
                "",
                "The private JSON also contains the reported funds, exposures, realized and unrealized P&L, individual cash entries, and review of feedback links. Differences in financial amounts alone cannot establish a recommendation link.",
            ]
        (work / "REPORT.md").write_text("\n".join(report) + "\n")
        if expected:
            coverage = broker["coverage"]
            if coverage.get("valuation_status") != "reconstructed":
                if coverage.get("receipt_nav_reconciles") is False:
                    raise ValueError("broker receipt NAV does not reconcile")
                raise ValueError(
                    "scheduled report requires a complete reconstructed valuation"
                )
            pair = [
                sha256(read(work / name, private=True)).hexdigest()
                for name in ("broker-source.json", "broker-derived-marks.json")
            ]
            if pair != expected:
                raise ValueError(
                    "scheduled report lacks matched complete source vintages"
                )
            derived = json.loads((work / "broker-derived-marks.json").read_bytes())
            if (
                not derived["accounts"]
                or derived["accounts"][0]["range_end"] != report_key
            ):
                raise ValueError("broker marks end on a different session")
        write(
            work / "report-manifest.json",
            {
                f.relative_to(work).as_posix(): sha256(f.read_bytes()).hexdigest()
                for f in work.rglob("*")
                if f.is_file()
            },
        )
        try:
            os.rename(work, final)
        except OSError:
            if not expected or not final.is_dir():
                raise
            return final, verify_saved(final)
    return final, outcome


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--broker-dir",
        type=Path,
        default=Path.home() / "Library/Application Support/EquityBrokerResearch",
    )
    parser.add_argument(
        "--report-key", help="Publish once per session and matched broker input pair"
    )
    args = parser.parse_args()
    final, outcome = reconcile(broker_dir=args.broker_dir, report_key=args.report_key)
    print(
        json.dumps(
            {"private_report_directory": str(final), "coverage": outcome},
            sort_keys=True,
            indent=2,
        )
    )
