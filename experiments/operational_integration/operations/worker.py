"""One deterministic report publisher for the five books, Nasdaq and sealed recommendations."""

from collections import Counter
from datetime import date, datetime, timedelta
import fcntl
import hashlib
import json
import os
import re
from pathlib import Path
import sqlite3
import subprocess
import sys
from experiments.phase_vi.execution.calendar_clock import session
from experiments.phase_vi.shadow.common import NY, UTC, stamp, written
from experiments.phase_vi_hardening.reporting import custody
from experiments.phase_vi_hardening.reporting.render import (
    markdown as portfolio_markdown,
)
from .sources import Inputs, issues, SUPPORT, authorization, current_inputs, window
from .account_cadence import capture_accounts
from .close_account import refresh as refresh_account_close

HOME = SUPPORT / "EquityOperationalReports"
HERE = Path(__file__).resolve().parent
UTCNOW = lambda: datetime.now(UTC)


def encoded(obj):
    return (json.dumps(obj, sort_keys=True, indent=2, allow_nan=False) + "\n").encode()


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def planned(inputs, overview, now):
    today = now.astimezone(NY).date()
    latest = {}
    for item in inputs.shadow["trail"]["valuation"]:
        d = date.fromisoformat(item["body"]["day"])
        at = stamp(item["sealed_at"])
        latest["daily/" + str(d) + "/final"] = ("daily", str(d), at, None)
        for k in ("weekly", "monthly"):
            start, end, _ = window(
                k,
                None,
                None,
                at
                if at.astimezone(NY).date() == d
                else datetime.combine(d, datetime.min.time(), NY),
            )
            last = end
            while last >= start and not session(last):
                last -= timedelta(days=1)
            if d == last:
                label = str(start) if k == "weekly" else str(start)[:7]
                latest[k + "/" + label + "/final"] = (
                    k,
                    label,
                    min(now, datetime.combine(end, datetime.max.time(), NY)),
                    None,
                )
    for item in inputs.shadow["trail"]["checkpoint"]:
        n = int(item["key"])
        latest[f"checkpoint/{n}"] = ("checkpoint", None, stamp(item["sealed_at"]), n)
    for num, record in overview["nasdaq"]["checkpoints"].items():
        if record["status"] == "sealed":
            latest["nasdaq/" + num] = (
                "nasdaq",
                None,
                stamp(record["sealed_at"]),
                int(num),
            )
    # Deliver initial in-progress snapshots, even before the first complete session.
    if session(today) and "daily/" + str(today) + "/final" not in latest:
        latest.setdefault(
            "daily/" + str(today) + "/preview", ("daily", str(today), now, None)
        )
    for k in ("weekly", "monthly"):
        start, _, _ = window(k, None, None, now)
        period = str(start) if k == "weekly" else str(start)[:7]
        if session(today) and k + "/" + period + "/final" not in latest:
            latest[k + "/" + period + "/preview/" + str(today)] = (k, period, now, None)
    return latest


def lines_quality(r):
    if r.get("source_error"):
        return [
            "## Recommendation outcomes",
            "",
            f"Verified source unavailable ({r['source_error']}).",
        ]
    q = r["quality"]
    text = [
        "## Recommendation outcomes",
        "",
        f"{r['decisions']} captured decisions and {r['outcomes']} sealed outcome records were available at this cutoff.",
    ]
    if q:
        text += [
            "",
            "| Source action | Sessions | Records | Mean security return | Mean excess vs SPY |",
            "|---|---:|---:|---:|---:|",
        ]
        for x in q:
            text.append(
                f"| {x['action']} | {x['horizon']} | {x['observed']} | {x['mean_security_return']:.2%} | {x['mean_excess_spy']:.2%} |"
            )
        text += [
            "",
            "Returns measure subsequent security marks. Repeated recommendations and overlapping horizons can share observations.",
        ]
    else:
        text += [
            "",
            "No captured recommendation has a sealed outcome for a registered horizon.",
        ]
    return text


def nasdaq_lines(n):
    if n.get("source_error"):
        return [
            "## Frozen Nasdaq experiment",
            "",
            f"Verified source unavailable ({n['source_error']}).",
        ]
    text = [
        "## Frozen Nasdaq experiment",
        "",
        f"{n['sessions']} completed sessions and {n['simulated_primary_fills']} simulated strategy fills through {n['last_session'] or 'no sealed close'}.",
        "",
        "| Registered session | Market date | Status |",
        "|---:|---|---|",
    ]
    for k, x in sorted(n["checkpoints"].items(), key=lambda kv: int(kv[0])):
        text.append(f"| {k} | {x['scheduled_date']} | {x['status']} |")
    return text


def render(r):
    if "portfolio" in r:
        text = [
            portfolio_markdown(r["portfolio"]).rstrip(),
            "",
            *lines_quality(r["recommendations"]),
            "",
            *nasdaq_lines(r["nasdaq"]),
        ]
        if "instrument_pnl" in r:
            text += [
                "",
                "## Marked instrument contributions",
                "",
                "| Book | Symbol | Lagged holding P&L ($) | Execution costs ($) | Net attributed ($) |",
                "|---|---|---:|---:|---:|",
            ]
            for b, z in r["instrument_pnl"].items():
                for sym, p in z["symbols"].items():
                    text.append(
                        f"| {b} | {sym} | {p['holding_pnl']:.2f} | {p['execution_costs']:.2f} | {p['net']:.2f} |"
                    )
            text += [
                "",
                "Lagged units use observed adjusted instrument returns. Cash, financing and remaining basis differences are separate in the JSON reconciliation.",
            ]
    elif r.get("kind") == "nasdaq":
        x = r["nasdaq_checkpoint"]
        text = [
            f"# Nasdaq checkpoint {r['session']}",
            "",
            f"Frozen original observation sealed {x['sealed_at']}.",
            "",
            "| Account | Net return | Timely sessions |",
            "|---|---:|---:|",
        ]
        for k, v in x["accounts"].items():
            text.append(f"| {k} | {v['net_return']:.2%} | {v['timely_sessions']} |")
    else:
        text = [
            "# Operational research status",
            "",
            f"Observed {r['as_of']}.",
            "",
            f"Five shadow books have {r['shadow_sessions']} completed sessions and {sum(r['shadow_simulated_fills'].values())} simulated fills. Their latest independent health receipt is {r['shadow_health']['status']}.",
            "",
            *nasdaq_lines(r["nasdaq"]),
            "",
            *lines_quality(r["decisions"]),
            "",
            "## Broker and operating exceptions",
            "",
            f"Read-only broker discovery reports {r['broker']['auth_status']} at {r['broker']['recorded_at'] or 'an unavailable receipt time'}.",
            "",
            f"Open operating issues: {', '.join(r['issues']) or 'none observed'}.",
            "",
            f"Upcoming calendar reviews include DTC/OCC settlement from {r['calendar']['settlement_review']['begin_on']} with decision by {r['calendar']['settlement_review']['decision_by']}, and the NYSE calendar extension by {r['calendar']['exchange_calendar']['review_by']}.",
        ]
        text += [
            "",
            f"Registered single-venue QQQ cost diagnostic: {r['quote_cost_diagnostic']['status']} ({r['quote_cost_diagnostic']['economic_observations']} economic observations reported by this check).",
            "",
            f"Scheduled actual-account close report: {r['actual_account_report']['status']}.",
            "",
            "| Shadow checkpoint | Status |",
            "|---:|---|",
            *[
                f"| {n} | {s} |"
                for n, s in sorted(
                    r["shadow_checkpoints"].items(), key=lambda kv: int(kv[0])
                )
            ],
        ]
    intelligence = r.get("investment_intelligence") or r.get(
        "publication_health", {}
    ).get("investment_intelligence", {})
    if intelligence.get("private_report"):
        link = f"[Open the investment intelligence report](<{intelligence['private_report']}>). Research sealed {intelligence['observed']}."
        if r.get("investment_intelligence"):
            highlights = [link, ""]
            for candidate in intelligence.get("new_candidates", []):
                highlights += [
                    f"**New research candidate · {candidate['symbol']}.** {candidate['summary']} Next check — {candidate['trigger']}",
                    "",
                ]
            if intelligence.get("monitoring_subjects"):
                highlights += [
                    "Unchanged monitoring covered "
                    + ", ".join(intelligence["monitoring_subjects"])
                    + ".",
                    "",
                ]
            usage = intelligence.get("review_usage")
            if usage:
                highlights += [
                    f"Material research has {usage['metered_completions']} metered completions, "
                    f"{usage['input_tokens']:,} input tokens and {usage['output_tokens']:,} output tokens.",
                    "",
                ]
                if usage["waiting"]:
                    highlights += [
                        f"{usage['waiting']} research requests await subscription allowance. "
                        f"Earliest provider recheck {usage['retry_at'] or 'next scheduled review'}.",
                        "",
                    ]
            text[4:4] = highlights
        else:
            text += ["", link]
    pointer = r.get("actual_account_report", {}).get("private_report")
    if pointer:
        text += ["", f"[Open the private actual-account reconciliation](<{pointer}>)"]
    if "publication_health" in r:
        h = r["publication_health"]
        text += [
            "",
            "## Operating status at publication",
            "",
            f"Observed {h['observed_at']}. Broker discovery was {h['broker_auth_status']}. Open exceptions: {', '.join(h['issues']) or 'none observed'}.",
        ]
    from experiments.pilot import reporting

    text += reporting.lines(
        r.get("live_pilot") or r.get("publication_health", {}).get("live_pilot")
    )
    wide = r.get("market_wide") or r.get("publication_health", {}).get("market_wide")
    if wide:
        text.extend(["", "## Market-wide shadow research", ""])
        if wide.get("eligible") is None:
            text.append(f"Broad scan status {wide['status']}.")
        else:
            leaders = ", ".join(wide.get("top", [])) or "none"
            text.append(
                f"{wide['eligible']:,} securities qualified. Leading positive relative-volume names were {leaders}."
            )
        if wide.get("verified_regular_sessions") is not None:
            text.append(
                f"Verified regular sessions since registration: {wide['verified_regular_sessions']}."
            )
        if event := wide.get("event_aware"):
            text += [
                "",
                "### Event-aware research accounts",
                "",
                f"Observation status {event['status']}.",
                "",
            ]
            for key, state in event.get("profiles", {}).items():
                text.append(
                    f"- {key.replace('_', ' ')} had paper NAV ${state['nav']:.2f}, net P&L ${state['pnl']:.2f}, {state['exits']} closed trades and {state['regular_sessions']} observed regular sessions."
                )
                if state["exits"]:
                    text.append(
                        f"  Win rate {state['win_rate']:.1%}, expectancy ${state['expectancy']:.2f}, execution costs ${state['costs']:.2f} and observed drawdown {state['drawdown']:.1%}."
                    )
                if state["missed_gains"] or state["avoided_losses"]:
                    text.append(
                        f"  Deferred signals had {state['missed_gains']} gains and {state['avoided_losses']} losses at their registered horizons."
                    )
            confirmed = [
                sym + " " + e["category"].replace("_", " ")
                for sym, e in event.get("events", {}).items()
                if e.get("confirmed")
            ]
            if confirmed:
                text.extend(
                    [
                        "",
                        "Confirmed public events include " + ", ".join(confirmed) + ".",
                    ]
                )
        if comparison := wide.get("earnings_competition"):
            text.extend(["", "### Five-session earnings comparator", ""])
            if "nav" in comparison:
                text.append(
                    f"Paper NAV ${comparison['nav']:.2f} across {comparison['regular_sessions']} observed regular sessions "
                    f"with {comparison['exits']} closed trades. Execution costs total ${comparison['costs']:.2f}."
                )
                windows = comparison.get("cadence", {})
                for cadence_key, title in (
                    ("market-wide", "Broad scan"),
                    ("event-aware", "Shortlist monitor"),
                ):
                    if cadence_key in windows:
                        count = windows[cadence_key]
                        text.append(
                            f"{title} verified {count['verified']} of {count['completed_windows_due']} completed regular windows due since registration today."
                        )
                pending = comparison["pending"]
                if pending:
                    text.append(
                        f"A paper decision for {pending['symbol']} awaits an eligible quote on {pending['valid_day']}."
                    )
            else:
                text.append(f"Observation status {comparison['status']}.")
        for key, label in (
            ("relative_volume", "Relative volume"),
            ("adaptive_cash", "Adaptive"),
        ):
            state = wide.get("profiles", {}).get(key)
            if not state:
                continue
            intent = state.get("pending")
            action = (
                f"Pending paper decision for {intent['symbol']}."
                if intent
                else (
                    "Holding simulated cash."
                    if state["marked_exposure"] == 0
                    else "Monitoring paper exposure."
                )
            )
            text.append(
                f"{label} paper NAV ${state['nav']:,.2f}, net P&L ${state['pnl']:,.2f}, {state['exits']} completed exits. {action}"
            )
    return ("\n".join(text) + "\n").encode()


def open_store(home):
    path = home / "deliveries.sqlite3"
    for ext in ("", "-shm", "-wal"):
        custody.regular(Path(str(path) + ext), private=True, missing=True)
    db = sqlite3.connect(path, timeout=30)
    db.execute("PRAGMA journal_mode=WAL")
    db.executescript("""
    CREATE TABLE IF NOT EXISTS bundles(slot TEXT PRIMARY KEY,asof TEXT NOT NULL,body BLOB NOT NULL,md BLOB NOT NULL,
        sha TEXT NOT NULL,md_sha TEXT NOT NULL,published INTEGER NOT NULL DEFAULT 0);
    CREATE TRIGGER IF NOT EXISTS sealed BEFORE UPDATE OF slot,asof,body,md,sha,md_sha ON bundles BEGIN SELECT RAISE(ABORT,'immutable'); END;
    CREATE TRIGGER IF NOT EXISTS keep BEFORE DELETE ON bundles BEGIN SELECT RAISE(ABORT,'immutable'); END;
    CREATE TABLE IF NOT EXISTS alerts(id INTEGER PRIMARY KEY,code TEXT NOT NULL,state TEXT NOT NULL,at TEXT NOT NULL,
        desktop_claimed INTEGER NOT NULL DEFAULT 0,desktop_status TEXT);
    CREATE TABLE IF NOT EXISTS account_vintages(digest TEXT PRIMARY KEY,role TEXT,start TEXT,end TEXT,complete INTEGER,new_rows INTEGER,overlap_rows INTEGER,changed_rows INTEGER);
    CREATE TABLE IF NOT EXISTS account_facts(id TEXT, version TEXT, category TEXT,PRIMARY KEY(id,version));
    CREATE TABLE IF NOT EXISTS broker_runs(slot TEXT PRIMARY KEY,at TEXT NOT NULL,result TEXT NOT NULL);
    """)
    return db


def publish_pending(db, home, fail):
    for slot, body, md, sha, mdsha in db.execute(
        "SELECT slot,body,md,sha,md_sha FROM bundles WHERE published=0 ORDER BY rowid"
    ).fetchall():
        if digest(body) != sha or digest(md) != mdsha:
            raise ValueError("stored report fingerprint mismatch")
        dest = custody.private_directory(home, home / "reports" / slot, create=True)
        custody.publish(dest / "report.json", body, private=True)
        fail("between_formats")
        custody.publish(dest / "report.md", md, private=True)
        if slot.startswith("intelligence/"):
            from experiments.investment_intelligence.publisher import publish_details

            publish_details(dest, json.loads(body))
        custody.publish(
            dest / "receipt.json",
            encoded(dict(slot=slot, json_sha256=sha, markdown_sha256=mdsha)),
            private=True,
        )
        with db:
            db.execute("UPDATE bundles SET published=1 WHERE slot=?", (slot,))


BROKER_READ_ISSUES = {
    "broker_authentication_required",
    "broker_discovery_or_read_incomplete",
    "broker_health_stale",
    "broker_permission_denied",
    "investment_market_read_unavailable",
}
PREMARKET_ALERT = "moomoo_premarket_readiness"
BROKER_TITLE = "Moomoo research connection"


def premarket(now):
    local = now.astimezone(NY)
    return session(local.date()) and 8 * 60 + 30 <= local.hour * 60 + local.minute < 570


def alert_message(code, state, active, health, last_ok):
    if code not in BROKER_READ_ISSUES | {PREMARKET_ALERT}:
        return (
            "Equity research operations",
            "A local research status changed. Open the private operating report.",
        )
    if state == "resolved":
        return (
            BROKER_TITLE,
            "A Moomoo research check recovered. Open Equity Operational Reports for the latest status.",
        )
    consent = (
        code == "broker_authentication_required"
        or "broker_authentication_required" in active
    )
    action = (
        "Renew the Equity Research Publisher read-only grant in Moomoo."
        if consent
        else "Check quote access and freshness. The publisher retries automatically."
    )
    t = (health or {}).get("quote_book_as_of")
    last_book = (
        stamp(t).astimezone(NY).strftime("%b %d %H:%M ET") if t else "unavailable"
    )
    last_check = (
        stamp(last_ok).astimezone(NY).strftime("%b %d %H:%M ET")
        if last_ok
        else "unavailable"
    )
    prefix = (
        "Pre-market Moomoo checks need attention."
        if code == PREMARKET_ALERT
        else "A Moomoo research check failed."
    )
    return (
        BROKER_TITLE,
        f"{prefix} {action} Last known book: {last_book}. Last successful check: {last_check}.",
    )


def notice(code, state, *, title, message):
    # Arguments are passed to AppleScript without interpolating any report values.
    script = """
on run argv
    display notification (item 2 of argv) with title (item 1 of argv)
end run
"""
    try:
        cp = subprocess.run(
            ["/usr/bin/osascript", "-e", script, title, message],
            capture_output=True,
            timeout=8,
        )
        return (
            "submitted_local_notification"
            if cp.returncode == 0
            else "local_notification_unavailable"
        )
    except (OSError, subprocess.TimeoutExpired):
        return "local_notification_unavailable"


def alerts(db, home, codes, now, notify, health=None):
    last = {k: s for k, s in db.execute("SELECT code,state FROM alerts ORDER BY id")}
    current = set(codes)
    old = {k for k, s in last.items() if s == "opened"} - {PREMARKET_ALERT}
    local = now.astimezone(NY)
    last_ok = db.execute(
        "SELECT MAX(at) FROM broker_runs WHERE slot LIKE 'discovery/%' AND result='completed'"
    ).fetchone()[0]
    with db:
        for state, keys in [("opened", current - old), ("resolved", old - current)]:
            db.executemany(
                "INSERT INTO alerts(code,state,at) VALUES(?,?,?)",
                [(key, state, now.isoformat()) for key in sorted(keys)],
            )
        already = db.execute(
            "SELECT MAX(at) FROM alerts WHERE code=?", (PREMARKET_ALERT,)
        ).fetchone()[0]
        if (
            premarket(now)
            and current & BROKER_READ_ISSUES
            and (not already or stamp(already).astimezone(NY).date() != local.date())
        ):
            db.execute(
                "INSERT INTO alerts(code,state,at) VALUES(?, 'opened', ?)",
                (PREMARKET_ALERT, now.isoformat()),
            )
    dest = custody.private_directory(home, home / "notifications", create=True)
    for ident, code, state, at, claimed in db.execute(
        "SELECT id,code,state,at,desktop_claimed FROM alerts ORDER BY id"
    ):
        item = dict(id=ident, code=code, state=state, at=at)
        file = dest / f"{ident:06d}.json"
        title, message = alert_message(code, state, current, health, last_ok)
        if not custody.regular(file, private=True, missing=True):
            if code in BROKER_READ_ISSUES | {PREMARKET_ALERT}:
                item.update(title=title, message=message)
            custody.publish(file, encoded(item), private=True)
        if not claimed:
            with db:
                db.execute("UPDATE alerts SET desktop_claimed=1 WHERE id=?", (ident,))
            result = notify(code, state, title=title, message=message)
            with db:
                db.execute(
                    "UPDATE alerts SET desktop_status=? WHERE id=?", (result, ident)
                )
    written(
        dest / "current.json",
        encoded(dict(asof=now.isoformat(), open=sorted(current), external_messages=0)),
    )


def broker_call(args):
    root = Path(__file__).resolve().parents[3]
    bootstrap = "import runpy,sys;sys.path.insert(0,sys.argv.pop(1));runpy.run_module('experiments.operational_integration.broker.collect',run_name='__main__')"
    try:
        cp = subprocess.run(
            [sys.executable, "-I", "-B", "-c", bootstrap, str(root), *args],
            cwd=root,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=180,
        )
        return "completed" if cp.returncode == 0 else "unavailable"
    except (OSError, subprocess.TimeoutExpired):
        return "timed_out_or_unavailable"


def broker_cycle(db, now, call):
    day = str(now.astimezone(NY).date())

    def once(key, args):
        attempts = db.execute(
            "SELECT at,result FROM broker_runs WHERE slot=? OR slot LIKE ? ORDER BY at DESC",
            (key, key + "/retry-%"),
        ).fetchall()
        if attempts:
            last_at, result = attempts[0]
            if result == "completed":
                return result
            delay = timedelta(minutes=min(5 * 2 ** min(len(attempts) - 1, 2), 15))
            if now - stamp(last_at) < delay:
                return result
        result = call(args)
        slot = key if not attempts else f"{key}/retry-{len(attempts)}"
        with db:
            db.execute(
                "INSERT INTO broker_runs VALUES(?,?,?)", (slot, now.isoformat(), result)
            )
        return result

    # Timed read-only discovery is independent of each collector and human approval flow.
    hr = now.strftime("%Y-%m-%dT%H")
    mode = (
        "dedicated/" if os.environ.get("EQUITY_PUBLISHER_MOOMOO") == "dedicated" else ""
    )
    preopen = "premarket/" if premarket(now) else ""
    h = once("discovery/" + mode + preopen + hr, ["health"])
    result = {"discovery": h}
    checked = UTCNOW()
    auth = authorization(checked)
    if (
        h == "completed"
        and auth["auth_status"] == "authenticated"
        and auth.get("recorded_at")
        and timedelta(0) <= checked - stamp(auth["recorded_at"]) <= timedelta(hours=2)
    ):
        quote_prefix = "quote/" + mode + day + "/"
        done = db.execute(
            "SELECT 1 FROM broker_runs WHERE slot LIKE ? AND result='completed' LIMIT 1",
            (quote_prefix + "%",),
        ).fetchone()
        result["read_probe"] = (
            "completed"
            if done
            else once(quote_prefix + hr, ["quotes", "--symbol", "US.QQQ"])
        )
        try:
            result["account_sync"] = capture_accounts(db, now, call)
        except (OSError, ValueError, KeyError, TypeError, sqlite3.Error) as exc:
            result["account_sync"] = "unavailable_" + type(exc).__name__
    return result


def quote_observation():
    from .deploy import eastern_host
    from experiments.operational_integration.strategy.prospective import (
        scheduled_status,
    )

    if not eastern_host():
        return dict(status="host_timezone_changed", economic_observations=0)
    observed = scheduled_status()
    status = observed["status"]
    count = observed["economic_observations"]
    if not isinstance(status, str) or not re.fullmatch(r"[a-z][a-z0-9_]{0,79}", status):
        raise ValueError("unexpected diagnostic status")
    if type(count) is not int or count not in (0, 1):
        raise ValueError("unexpected diagnostic count")
    return dict(status=status, economic_observations=count)


def run(
    home=HOME,
    *,
    clock=UTCNOW,
    inputs=Inputs,
    notify=notice,
    refresh=broker_cycle,
    observe=quote_observation,
    close_report=refresh_account_close,
    intelligence=None,
    fail=lambda stage: None,
):
    os.umask(0o077)
    custody.private_directory(home, create=True)
    custody.regular(home / "publisher.lock", private=True, missing=True)
    with (home / "publisher.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return {"status": "already_running"}
        if Path(home) == HOME:
            from experiments.event_aware import runtime as event_runtime
            from experiments.earnings_alpha import forward as earnings_forward

            wake = clock().astimezone(NY)
            if (
                570 <= wake.hour * 60 + wake.minute < 960
                and wake.minute // 10 in (1, 2, 4, 5)
                and not (wake.hour in (12, 15) and 46 <= wake.minute < 50)
            ):
                if not event_runtime.fast_window(wake):
                    return {"status": "outside_shortlist_session"}
                try:
                    result = event_runtime.run(home, clock)
                except Exception as exc:
                    result = dict(
                        status="event_collection_failed", error_class=type(exc).__name__
                    )
                comparison = earnings_forward.run(home, clock, result)
                return {
                    "status": result["status"],
                    "event_slot": result.get("slot"),
                    "earnings_competition": comparison,
                }
        db = open_store(home)
        prior_issues = []
        try:
            prior_issues = [
                k
                for k, s in db.execute(
                    "SELECT code,state FROM alerts WHERE id IN (SELECT MAX(id) FROM alerts GROUP BY code)"
                )
                if s == "opened"
            ]
            try:
                observation = observe()
            except Exception as exc:
                observation = dict(
                    status="diagnostic_callback_failed",
                    economic_observations=0,
                    error_class=type(exc).__name__,
                )
            publish_pending(db, home, fail)
            broker = refresh(db, clock(), broker_call)
            try:
                actual_account = close_report(clock(), broker, broker_call)
            except Exception as exc:
                actual_account = dict(
                    status="account_report_unavailable", error_class=type(exc).__name__
                )
            now = clock()
            retained = set()
            if inputs is Inputs:
                now, data, view, retained = current_inputs(now, inputs, clock)
            else:
                data = inputs(now)
                view = data.overview()
            if Path(home) == HOME:
                from experiments.pilot import reporting

                view["live_pilot"] = reporting.summary(now)
                from experiments.market_wide.runtime import run as scan_market, brief

                broad_record, prior_history = None, {}
                try:
                    from experiments.market_wide.performance import (
                        summary as wide_performance,
                    )

                    try:
                        prior_history = event_runtime.history(
                            home, clock().astimezone(NY).date()
                        )
                    except (OSError, ValueError, sqlite3.Error):
                        prior_history = {}
                    broad_record = scan_market(home, clock())
                    view["market_wide"] = brief(broad_record)
                    view["market_wide"].update(wide_performance(home, clock()))
                except Exception as exc:
                    view["market_wide"] = {
                        "status": "collection_failed",
                        "error_class": type(exc).__name__,
                        "reason": getattr(exc, "code", None),
                    }
                try:
                    event_record = event_runtime.run(
                        home, clock, broad_record, prior_history
                    )
                    view["market_wide"]["event_aware"] = event_record
                    material = {
                        x["evidence_key"]: x
                        for x in view["market_wide"].get("material_filings", [])
                    }
                    material.update(
                        {
                            x["evidence_key"]: x
                            for x in event_record.get("material_filings", [])
                        }
                    )
                    view["market_wide"]["material_filings"] = list(material.values())
                except Exception as exc:
                    view["market_wide"]["event_aware"] = dict(
                        status="event_collection_failed",
                        error_class=type(exc).__name__,
                    )
                view["market_wide"]["earnings_competition"] = earnings_forward.run(
                    home, clock, view["market_wide"]["event_aware"], broad_record
                )
            view["broker_poll"] = broker
            view["quote_cost_diagnostic"] = observation
            view["actual_account_report"] = actual_account
            if intelligence is None:
                from experiments.investment_intelligence.publisher import scheduled

                intelligence = scheduled
            try:
                analysis = intelligence(db, home, now, view, clock=clock, fail=fail)
            except Exception as exc:
                from experiments.investment_intelligence.publisher import current

                analysis = current(db, home, "research_cycle_unavailable")
                analysis["error_class"] = type(exc).__name__
            view["investment_intelligence"] = analysis
            view["issues"] = sorted(retained | set(issues(view, now)))
            if analysis["status"] == "research_cycle_unavailable":
                view["issues"].append(analysis["status"])
            if observation["status"] in (
                "diagnostic_callback_failed",
                "host_timezone_changed",
            ):
                view["issues"].append(observation["status"])
            if analysis.get("market_read_unavailable"):
                view["issues"].append("investment_market_read_unavailable")
            if actual_account.get("previous_session_missing"):
                view["issues"].append("previous_after_close_account_report_missing")
            if actual_account["status"] in (
                "account_report_unavailable",
                "broker_account_sync_unavailable",
            ):
                view["issues"].append(actual_account["status"])
            view["account_sync"] = [
                dict(
                    zip(
                        (
                            "role",
                            "start",
                            "end",
                            "complete",
                            "new_rows",
                            "overlap_rows",
                            "changed_rows",
                        ),
                        row,
                        strict=True,
                    )
                )
                for row in db.execute(
                    "SELECT role,start,end,complete,new_rows,overlap_rows,changed_rows FROM account_vintages ORDER BY rowid DESC LIMIT 2"
                )
            ]
            if any(v != "completed" for v in broker.values()):
                view["issues"].append("broker_discovery_or_read_incomplete")
            for slot, (kind, period, cut, n) in planned(data, view, now).items():
                if db.execute("SELECT 1 FROM bundles WHERE slot=?", (slot,)).fetchone():
                    continue
                packet = data.report(kind, period, cut, n)
                packet["delivery_scope"] = (
                    "scheduled private research reporting; simulated accounts"
                )
                packet["publication_health"] = dict(
                    observed_at=now.isoformat(),
                    broker_auth_status=view["broker"]["auth_status"],
                    issues=view["issues"],
                    loaded=view["loaded"],
                    quote_cost_diagnostic=observation,
                    actual_account_report=actual_account,
                    investment_intelligence=analysis,
                    calendar=view["calendar"],
                )
                if view.get("market_wide"):
                    packet["publication_health"]["market_wide"] = view["market_wide"]
                if view.get("live_pilot"):
                    packet["publication_health"]["live_pilot"] = view["live_pilot"]
                packet["created_at"] = now.isoformat()
                body = encoded(packet)
                md = render(packet)
                with db:
                    db.execute(
                        "INSERT INTO bundles(slot,asof,body,md,sha,md_sha) VALUES(?,?,?,?,?,?)",
                        (slot, packet["cutoff"], body, md, digest(body), digest(md)),
                    )
                fail("after_commit")
                publish_pending(db, home, fail)
            alerts(db, home, view["issues"], now, notify, view.get("broker"))
            view["delivered_slots"] = [
                row[0]
                for row in db.execute(
                    "SELECT slot FROM bundles WHERE published=1 ORDER BY slot"
                )
            ]
            written(home / "current.json", encoded(view))
            written(home / "current.md", render(view))
            result = dict(
                status="ok",
                finished_at=clock().isoformat(),
                reports=len(view["delivered_slots"]),
                issues=view["issues"],
                source_events=view["shadow_events"],
                shadow_sessions=view["shadow_sessions"],
                nasdaq_sessions=view["nasdaq"]["sessions"],
                decisions=view["decisions"]["decisions"],
                outcomes=view["decisions"]["outcomes"],
                current_json_sha256=digest((home / "current.json").read_bytes()),
                current_md_sha256=digest((home / "current.md").read_bytes()),
            )
            written(home / "last_attempt.json", encoded(result))
            return result
        except Exception as exc:
            now = clock()
            err = dict(
                status="failed", at=now.isoformat(), error_class=type(exc).__name__
            )
            written(home / "last_attempt.json", encoded(err))
            alerts(
                db, home, set(prior_issues) | {"reporting_cycle_failed"}, now, notify
            )
            raise
        finally:
            db.close()


def audit(home=HOME):
    """Read all published artifacts against their immutable stored record and delivery receipt."""
    from contextlib import closing

    custody.private_directory(home)
    with (home / "publisher.lock").open("rb") as lock:
        fcntl.flock(lock, fcntl.LOCK_SH)
        with closing(
            sqlite3.connect(
                (home / "deliveries.sqlite3").as_uri() + "?mode=ro", uri=True
            )
        ) as db:
            db.execute("PRAGMA query_only=ON")
            db.execute("BEGIN")
            if db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise ValueError("operating database integrity failure")
            counts = Counter()
            for slot, body, md, sha, mdsha, done in db.execute(
                "SELECT slot,body,md,sha,md_sha,published FROM bundles"
            ):
                dest = custody.private_directory(home, home / "reports" / slot)
                if not done or not dest:
                    raise ValueError("delivery pending")
                proof = json.loads(custody.read(dest / "receipt.json", private=True))
                if (
                    digest(body) != sha
                    or digest(md) != mdsha
                    or custody.read(dest / "report.json", private=True) != body
                    or custody.read(dest / "report.md", private=True) != md
                    or proof != dict(slot=slot, json_sha256=sha, markdown_sha256=mdsha)
                ):
                    raise ValueError("stored and published report differ")
                counts[slot.split("/")[0]] += 1
            last = json.loads(custody.read(home / "last_attempt.json", private=True))
            if last["status"] != "ok":
                raise ValueError("latest reporting cycle failed")
            for ext in ("json", "md"):
                if (
                    digest(custody.read(home / ("current." + ext), private=True))
                    != last[f"current_{ext}_sha256"]
                ):
                    raise ValueError("current report and receipt differ")
            from experiments.investment_intelligence.publisher import (
                audit as audit_intelligence,
            )

            returns = {
                "intelligence": audit_intelligence(db, home),
                "reports_verified": sum(counts.values()),
                "frequency_counts": dict(counts),
                "last_delivery": last["finished_at"],
                "fresh_now": timedelta(0)
                <= UTCNOW() - stamp(last["finished_at"])
                < timedelta(minutes=90),
                "notification_events": db.execute(
                    "SELECT COUNT(*) FROM alerts"
                ).fetchone()[0],
                "account_vintages": db.execute(
                    "SELECT COUNT(*) FROM account_vintages"
                ).fetchone()[0],
                "open_issues": last["issues"],
                "external_messages": 0,
            }
    return returns


if __name__ == "__main__":
    print(json.dumps(run(), sort_keys=True))
