"""Minute pilot callback. Research sources, real order state and forward evidence have distinct owners."""

from collections import Counter
from contextlib import closing
from datetime import UTC, datetime, timedelta
from decimal import Decimal
import fcntl
from hashlib import sha256
import json
import os
import sqlite3

from experiments.investment_intelligence.resolution import reviews
from experiments.operational_integration.operations import deploy, sources
from experiments.phase_vi.shadow.common import NY, session, close, stamp, written
from experiments.phase_vi_hardening.reporting import custody
from . import execution, readiness, reporting


def latest_research(reports, at):
    """Verify the live publisher's health receipt and its last immutable packet."""
    last = json.loads(custody.read(reports / "last_attempt.json", private=True))
    age = (at - stamp(last["finished_at"])).total_seconds()
    if last["status"] != "ok" or not 0 <= age <= 5400:
        raise ValueError("research publisher unavailable or stale")
    current = custody.read(reports / "current.json", private=True)
    if sha256(current).hexdigest() != last["current_json_sha256"]:
        raise ValueError("research publisher changed while reading")
    with closing(
        sqlite3.connect(
            (reports / "deliveries.sqlite3").as_uri() + "?mode=ro", uri=True
        )
    ) as db:
        row = db.execute(
            "SELECT slot,body,sha FROM bundles WHERE published=1 AND slot LIKE 'intelligence/%' AND asof<=? ORDER BY rowid DESC LIMIT 1",
            (at.isoformat(),),
        ).fetchone()
        if not row or sha256(row[1]).hexdigest() != row[2]:
            raise ValueError("sealed research packet unavailable")
        packet = json.loads(row[1])
        if packet["slot"] != row[0] or stamp(packet["sealed_at"]) > at:
            raise ValueError("research packet clock or slot mismatch")
        if "research" in packet:
            try:
                states = reviews.entry_states(db, packet, at)
            except (sqlite3.Error, ValueError, TypeError, KeyError, OSError):
                states = {}
            packet["live_entry_reviews"] = states
    return packet, list(json.loads(current)["issues"])


def rth(at):
    local = at.astimezone(NY)
    day = local.date()
    return (
        session(day)
        and local >= local.replace(hour=9, minute=30, second=0, microsecond=0)
        and local < close(day)
    )


LIVE_GATES = (
    "sessions_20",
    "completed_trades_5",
    "positive_after_costs",
    "risk_matched_performance",
    "drawdown_below_10pct",
    "source_integrity",
    "authorized_instruments",
    "execution_route_verified",
    *readiness.EXTERNAL_GATES,
)


def gate_candidates(rows, native, controls, issues):
    """Only the separately measured RTH limit pathway has a matching broker order."""
    for row in rows:
        row["gates"]["execution_route_verified"] = False
        row["execution_route_status"] = (
            "Frozen US regular closing observation. This broker adapter supports regular-session limit orders. Closing-auction execution is unverified."
        )
    if native:
        row = native["strategy"]
        if row["strategy_id"] != "native-cash-limit-rth":
            raise ValueError("unrecognized prospective strategy identity")
        row["gates"].update(
            {
                k: v
                for k, v in controls.items()
                if k in ("critical_clear", "account_current", "broker_permissions")
            }
        )
        row["gates"]["simulation_reconciled"] = (
            row["gates"].get("simulation_reconciled") is True
            and controls["simulation_reconciled"]
        )
        row["gates"]["execution_route_verified"] = controls["simulation_reconciled"]
        row["execution_route_status"] = native["status"]
        rows.append(row)
    for row in rows:
        if issues:
            row["gates"]["critical_clear"] = False
        for name in LIVE_GATES:
            row["gates"].setdefault(name, False)
        row["eligible"] = all(v is True for v in row["gates"].values())
        row["reasons"] = [k for k, v in row["gates"].items() if v is not True]
    return {r["strategy_id"] for r in rows if r["eligible"]}


def reviewed_actions(actions, orders, states):
    """Both native sleeves require matching completed research for new or outstanding buys."""
    allowed, blocked, revoked = [], {}, set()
    for order in [*actions, *orders]:
        if order["side"] != "buy" or (
            order.get("strategy") == execution.ACCELERATED and order.get("signal")
        ):
            continue
        if order.get("status") in execution.TERMINAL:
            continue
        ident = order["decision_id"]
        state = states.get(ident, "missing_review")
        if state != "completed":
            blocked[ident] = state
            revoked.add((order["strategy"], ident))
    for intent in actions:
        if intent["side"] == "sell" or intent["decision_id"] not in blocked:
            allowed.append(intent)
    return allowed, blocked, revoked


def qualification_time(home, row, observed):
    """Seal when the paper thresholds first passed; the triggering paper order cannot be reused."""
    path = home / "qualification.json"
    historical = custody.read(path, private=True, missing=True)
    saved = json.loads(historical) if historical else {}
    keys = (
        "sessions_20",
        "completed_trades_5",
        "positive_after_costs",
        "risk_matched_performance",
        "drawdown_below_10pct",
        "source_integrity",
        "authorized_instruments",
        "simulation_reconciled",
    )
    valid = all(row["gates"].get(k) is True for k in keys)
    since = saved.get(row["strategy_id"]) if valid else None
    if valid and not since:
        since = observed.isoformat()
    if saved.get(row["strategy_id"]) != since:
        saved[row["strategy_id"]] = since
        written(path, json.dumps(saved, sort_keys=True).encode())
    return since


def record_opportunity_changes(home, at, scanner, native, blocked, issues):
    """Retain the evidence for a changed disposition once in the private pilot journal."""
    status = dict(
        day=str(at.astimezone(NY).date()),
        scanner=scanner["status"],
        candidates=[s["id"] for s in scanner["candidates"]],
        reasons=scanner["reasons"],
        native=native["status"],
        native_reasons=native["reasons"],
        native_candidates=native.get("candidates", 0),
        native_dispatchable=native.get("dispatchable_intents", 0),
        native_source_restrictions=native["source_restrictions"],
        household_source_diagnostics=native.get("household_source_diagnostics", []),
        reviews=blocked,
        issues=issues,
        dispatchable=scanner.get("dispatchable_intents", 0),
    )
    with execution.locked(home), closing(execution.open_db(home)) as db, db:
        if execution.setting(db, "last_opportunity_disposition") != status:
            execution.event(
                db,
                at,
                "experimental_opportunity_review",
                dict(
                    disposition=status,
                    estimates=scanner["candidates"],
                    native_sources=native["source_restrictions"],
                ),
            )
            execution.save(db, "last_opportunity_disposition", status)
        rows = db.execute(
            "SELECT at,body FROM events WHERE kind='experimental_opportunity_review' ORDER BY sequence DESC LIMIT 6"
        )
        return [dict(at=when, **json.loads(raw)["disposition"]) for when, raw in rows]


def markdown(report):
    fmt = lambda v: "pending" if v is None else f"{v:.3%}"
    state = report["execution"]
    check = state.get("last_check") or {}
    lines = [
        "# Equity limited live pilot",
        "",
        f"Evaluated {stamp(report['at']).astimezone(NY).isoformat()}. "
        f"{len(report['eligible_strategies'])} strategies qualify. {len(state['orders'])} pilot order records and {len(state['fills'])} actual fills.",
        "",
        "| Strategy | Sessions / 20 | Completed orders / 5 | Net return | Matched benchmark | Max drawdown | Open gates |",
        "|---|---:|---:|---:|---:|---:|---|",
    ]
    for row in report["strategies"]:
        reasons = ", ".join(s.replace("_", " ") for s in row["reasons"])
        lines.append(
            f"| {row['strategy_id']} | {row['sessions']} | {row['completed_trades']} | {fmt(row['net_return'])} | {fmt(row['benchmark_return'])} | {fmt(row['max_drawdown'])} | {reasons or 'All passed'} |"
        )
    lines += [
        "",
        "## Execution and suspension",
        "",
        f"Broker trading grant verified: {report['broker_permissions']}. Current verified account evidence: {report['account_current']}. Emergency stop engaged: {state['emergency_stop']}.",
        f"Broker-labeled settled USD cash: {report.get('settled_cash_field', 'pending')}.",
        f"Outstanding operating issues: {', '.join(report['issues']) or 'none detected'}.",
        "The original strategy pilot can allocate the least of $250, 5% of verified Moomoo net assets and available cash, with a $100 order cap. Both sleeves share a $290 account ceiling inclusive of fees and working buys. Experimental decisions require no minimum number of sessions or simulated trades. Both suspend purchases at a 10% drawdown.",
        "",
        f"Last execution check: {check.get('status', 'pending')}. {check.get('reason') or ''}".rstrip(),
        f"Prospective cash DAY-limit observation: {report.get('native_forward_status') or 'pending'}.",
        "",
    ]
    blocks = Counter(report.get("entry_review_blocks", {}).values())
    lines.append(
        "Research requirements blocking native purchases: "
        + (", ".join(f"{n} {state}" for state, n in sorted(blocks.items())) or "none")
        + "."
    )
    account = report.get("account_evidence")
    if account:
        qty = (
            ", ".join(
                f"{symbol} {units}"
                for symbol, units in account["positions"].items()
                if Decimal(str(units)) != 0
            )
            or "none"
        )
        lines += [
            "## Verified Moomoo account",
            "",
            f"The broker snapshot at {account['as_of']} reported USD {account['nav']} in net assets, USD {account['cash_usd']} in cash, USD {account['cash_buying_power']} in cash buying power and USD {account['withdrawable_usd']} available for withdrawal.",
            f"Current positions were {qty}. Broker-reported open orders numbered {account['open_orders']}.",
            f"The cash limit used by this monitor was USD {account.get('settled_cash', 'unverified')}. Basis: {account.get('settled_cash_basis') or 'broker funding check'}.",
            "",
        ]
    trial = report.get("accelerated_pilot")
    if trial:
        sleeve = state.get("accelerated") or {}
        reason = ", ".join([*trial["critical_issues"], *trial["reasons"]]) or "none"
        dispositions = (
            ", ".join(
                f"{count} {key.replace('_', ' ')}"
                for key, count in sorted(trial["decision_dispositions"].items())
            )
            or "unavailable"
        )
        lines += [
            "## Experimental cash pilot",
            "",
            f"Latest observation: {trial['status']}. Native candidate decisions: {trial['candidates']}. Dispatchable native instructions: {trial['dispatchable_intents']}.",
            f"Decision records in the source packet: {dispositions}.",
            f"Applicable restrictions from the native decision source: {', '.join(trial['source_restrictions']) or 'none reported'}.",
            f"Chase and household diagnostics for the original workflow: {', '.join(trial.get('household_source_diagnostics', [])) or 'none reported'}. Experimental funding uses the verified Moomoo account.",
            f"Restrictions or missing inputs: {reason}.",
            f"Opening capital allocated: {sleeve.get('capital_usd') or '0'} USD. Owned order records: {len(sleeve.get('orders', []))}. Actual fills: {len(sleeve.get('fills', []))}.",
            "",
        ]
    scanner = report.get("scanner_pilot")
    if scanner:
        lines += [
            "## Registered scanner decisions",
            "",
            scanner["status"].replace("_", " ").capitalize() + ".",
        ]
        for c in scanner["candidates"]:
            lines.append(
                f"- {c['symbol']} · {c['profile']} · {c['hold']}-session horizon · model gross {c['gross']:.2%}, standard error {c['se']:.2%}, adverse return {c['downside']:.2%}. Net payoff at live costs (USD): {c.get('expected_net_usd', 'pending executable quote')}."
            )
        lines.extend("- " + reason for reason in scanner["reasons"])
        lines.append("")
    recent = report.get("recent_opportunity_changes") or []
    exceptions = [
        r
        for r in recent
        if r["reasons"] or r["native_reasons"] or r["issues"] or r["reviews"]
    ]
    if exceptions:
        lines += ["## Recent opportunity decisions", ""]
        for row in exceptions:
            reasons = (
                list(row["reasons"])
                + list(row["native_reasons"])
                + row["issues"]
                + list(row["reviews"].values())
            )
            lines.append(f"- {row['at']} · {', '.join(reasons)}.")
        lines.append("")
    perf = report.get("experimental_performance")
    if perf:
        lines += [
            "## Experimental live performance",
            "",
            f"Realized USD {perf['realized_usd']}. Unrealized USD {perf['unrealized_usd']}. Confirmed fees USD {perf['fees_usd']}. Fills awaiting final fees: {perf['pending_fee_fills']}.",
            f"Last portfolio mark: {(state['accelerated'].get('mark') or {}).get('as_of', 'no funded exposure')}.",
            "SPY comparison uses price returns at matched fill times and the same invested dollars. Uninvested USD earns zero in the cash comparison.",
        ]
        for row in perf["attribution"]:
            lines.append(
                f"- {row['symbol']} · {row['profile']} · {row['instrument']} · realized USD {row['realized_usd']}, unrealized USD {row['unrealized_usd']}, fees USD {row['fees_usd']}, matched SPY USD {row['matched_spy_price_pnl_usd'] if row['matched_spy_price_pnl_usd'] is not None else 'unavailable'}."
            )
        lines.append("")
    lines += ["## Pilot orders and fills", ""]
    orders = {o["broker_id"]: o for o in state["orders"] if o.get("broker_id")}
    for o in state["orders"]:
        lines.append(
            f"- {o.get('submitted_at')} · {o.get('strategy')} · {o['side']} {o.get('quantity')} {o['symbol']} · {o['status']} · {o.get('rationale')}"
        )
    for fill in state["fills"]:
        o = orders.get(fill.get("order_id"), {})
        fee = fill.get("fee_usd")
        fee_label = f"fees {fee} USD" if fee is not None else "broker fee pending"
        lines.append(
            f"- {fill.get('at')} · {fill.get('symbol')} · {fill.get('quantity')} shares at {fill.get('price')} USD · {fee_label} · {fill.get('rationale') or o.get('rationale', 'see order record')} · resulting shares {fill.get('position_shares_after_fill')} · position value at fill {fill.get('position_value_at_fill_price_usd')} USD"
        )
    if not state["fills"]:
        lines.append("The live pilot ledger has zero fills.")
    lines += [
        "",
        f"Resulting pilot positions: {state['positions'] or 'none'}.",
        "",
    ]
    for name, sleeve in (
        ("Original", state),
        ("Accelerated", state.get("accelerated") or {}),
    ):
        exposure = (sleeve.get("mark") or {}).get("exposure_usd")
        if exposure is None:
            display = (
                "valuation pending" if sleeve.get("capital_usd") else "zero allocated"
            )
        else:
            display = f"{exposure} USD"
        lines.append(f"{name} sleeve exposure: {display}.")
    return "\n".join(lines)


def evaluate(home, at, broker, attested):
    from . import accelerated, broker_auth, native_forward, signals

    issues = []
    prior = execution.status(home)
    account = None
    try:
        broker_auth.credential()
        granted = True
    except Exception:
        granted = False
        issues.append("pilot_oauth_unavailable")
    try:
        account = broker.snapshot()
        execution.account_check(account, datetime.now(UTC), None)
        account_ok = True
        if account.get("write_authorized") is not True:
            granted = False
            issues.append("broker_write_permission_unverified")
    except Exception as exc:
        account = None
        account_ok = False
        issues.append("pilot_account_" + type(exc).__name__)
    try:
        packet, operating = latest_research(deploy.HOME, datetime.now(UTC))
        issues += operating
    except Exception as exc:
        packet = None
        issues.append("research_receipt_" + type(exc).__name__)
    if prior.get("accounting_suspension") or prior.get("emergency_stop"):
        issues.append("pilot_suspension")
    if not attested:
        issues.append("installed_simulation_tests_missing")
    at, data, overview, retained = sources.current_inputs(
        datetime.now(UTC), sources.Inputs, lambda: datetime.now(UTC)
    )
    issues.extend(retained | set(sources.issues(overview, at)))
    controls = dict(
        critical_clear=not issues,
        broker_permissions=granted,
        account_current=account_ok,
        market_executable=False,
        simulation_reconciled=attested,
    )
    ids = [c["id"] for c in readiness.POLICY["portfolios"].values()] + ["nasdaq_126"]
    measured = readiness.evaluate(
        at, inputs=data, controls={sid: controls for sid in ids}
    )
    try:
        native = native_forward.observe(
            home, datetime.now(UTC), packet, account, broker.quote
        )
    except Exception as exc:
        native = None
        issues.append("native_limit_observation_" + type(exc).__name__)
    rows = measured["strategies"]
    eligible = gate_candidates(rows, native, controls, issues)
    since = (
        qualification_time(home, native["strategy"], datetime.now(UTC))
        if native
        else None
    )
    intents = [
        i
        for i in (native or {}).get("intents", [])
        if i["strategy"] == "native-cash-limit-rth"
        and (i["side"] == "sell" or since and stamp(i["decided_at"]) > stamp(since))
    ]
    # Only actual, prospectively sealed native limits reach this adapter.
    actions = [
        i
        for i in intents
        if i["side"] == "sell"
        and any(
            pos["strategy"] == i["strategy"] and pos["symbol"] == i["symbol"]
            for pos in prior["positions"]
        )
        or i["side"] == "buy"
        and i["strategy"] in eligible
    ]
    invalidated = (
        native_forward.invalidated_orders(
            prior["orders"], packet, account, datetime.now(UTC)
        )
        if any(o.get("status") in {"acknowledged", "working"} for o in prior["orders"])
        else set()
    )
    try:
        trial = accelerated.assess(
            home,
            packet,
            account,
            prior,
            datetime.now(UTC),
            getattr(broker, "experimental_quote", broker.quote),
        )
    except Exception as exc:
        trial = dict(
            status="assessment_unavailable",
            candidates=0,
            intents=[],
            limit_usd=str(execution.ACCELERATED_LIMIT),
            reasons=[type(exc).__name__],
            controls_valid=False,
            invalidated_orders={
                (accelerated.RULE, o["decision_id"])
                for o in prior["orders"]
                if o["strategy"] == accelerated.RULE
                and o["status"] not in execution.TERMINAL
            },
        )
    systematic = signals.assess(
        deploy.HOME,
        account,
        prior,
        datetime.now(UTC),
        getattr(broker, "experimental_quote", broker.quote),
    )
    invalidated.update(systematic.pop("invalid"))
    quant_intents = systematic.pop("intents")
    issues = sorted(set(issues))
    invalidated.update(trial["invalidated_orders"])
    authorized = set(eligible)
    trial_clear = (
        trial["controls_valid"] is True
        and attested
        and account_ok
        and granted
        and not issues
        and rth(datetime.now(UTC))
    )
    if trial_clear:
        if not (prior.get("accelerated") or {}).get("purchase_suspension"):
            authorized.add(accelerated.RULE)
        seen = {i["decision_id"] for i in actions}
        for i in trial["intents"]:
            if (
                i["strategy"] == accelerated.RULE
                and i["decision_id"] not in seen
                and (i["side"] == "sell" or accelerated.RULE in authorized)
            ):
                actions.append(i)
                seen.add(i["decision_id"])
    scanner_operating = (
        attested and account_ok and granted and not issues and rth(datetime.now(UTC))
    )
    scanner_can_buy = (
        scanner_operating
        and systematic["current"]
        and not (prior.get("accelerated") or {}).get("purchase_suspension")
    )
    if scanner_can_buy:
        authorized.add(accelerated.RULE)
    if scanner_operating:
        exit_orders = [i for i in quant_intents if i["side"] == "sell"]
        if exit_orders:
            actions = exit_orders
    actions, blocked, revoked = reviewed_actions(
        actions, prior["orders"], (packet or {}).get("live_entry_reviews", {})
    )
    invalidated.update(revoked)
    # A pending review on a legacy instruction must not crowd out an otherwise
    # eligible independent scanner purchase.
    if not actions and scanner_can_buy:
        actions.extend(i for i in quant_intents if i["side"] == "buy")
    if not rth(datetime.now(UTC)) or issues:
        actions = []
    trial_check = {
        k: trial[k]
        for k in ("status", "candidates", "limit_usd", "reasons", "controls_valid")
    }
    trial_check["decision_dispositions"] = dict(
        Counter(
            c.get("status", "unclassified")
            for c in (packet or {}).get("research", {}).get("opportunities", [])
        )
    )
    source = (packet or {}).get("research", {}).get("discovery_inputs", {})
    blockers = source.get("global_native_blockers") or []
    trial_check["source_restrictions"] = accelerated.experimental_blockers(blockers)
    trial_check["household_source_diagnostics"] = [
        code for code in blockers if accelerated.household_only(code)
    ]
    trial_check["critical_issues"] = issues
    trial_check["dispatchable_intents"] = sum(
        i["strategy"] == accelerated.RULE and not i.get("signal") for i in actions
    )
    systematic["dispatchable_intents"] = sum(bool(i.get("signal")) for i in actions)
    last_action_strategy = None
    if actions or account_ok or prior["orders"]:
        for intent in actions or [None]:
            last_action_strategy = intent["strategy"] if intent else None
            state = execution.cycle(
                home,
                broker,
                intent,
                authorized,
                issues,
                invalidated_orders=invalidated,
                monitor_snapshot=account if intent is None else None,
            )
            if (state.get("last_check") or {}).get("status") == "suspended":
                break
    else:
        state = prior
    if (
        state.get("purchase_suspension")
        or state.get("accounting_suspension")
        or state["emergency_stop"]
        or (
            last_action_strategy != accelerated.RULE
            and (state.get("last_check") or {}).get("status") == "suspended"
        )
    ):
        eligible.clear()
        for row in rows:
            row["eligible"] = False
            row["gates"]["pilot_risk_clear"] = False
            row["reasons"].append("pilot_risk_clear")
    return dict(
        at=datetime.now(UTC).isoformat(),
        strategies=rows,
        eligible_strategies=sorted(eligible),
        accelerated_pilot=trial_check,
        scanner_pilot=systematic,
        recent_opportunity_changes=record_opportunity_changes(
            home, datetime.now(UTC), systematic, trial_check, blocked, issues
        ),
        experimental_shadow_comparison=reporting.shadow_comparison(state, data),
        experimental_performance=reporting.performance(
            state["accelerated"]["orders"],
            state["accelerated"]["fills"],
            state["accelerated"]["mark"],
        ),
        broker_permissions=granted,
        account_current=account_ok,
        account_evidence={
            **{
                k: account.get(k)
                for k in (
                    "as_of",
                    "nav",
                    "cash_usd",
                    "cash_buying_power",
                    "withdrawable_usd",
                    "reported_settled_cash",
                    "settled_cash",
                    "settled_cash_basis",
                    "available_short_power",
                    "positions",
                )
            },
            "open_orders": sum(
                o["status"] not in execution.TERMINAL for o in account["orders"]
            ),
        }
        if account_ok
        else None,
        settled_cash_field=(
            "observed"
            if account and account.get("reported_settled_cash") is not None
            else "unavailable; instructions requiring an exact settled-funds balance are ineligible"
        ),
        execution=state,
        issues=sorted(set(issues)),
        entry_review_blocks=blocked,
        native_forward_status=(native or {}).get("status"),
        research_slot=packet["slot"] if packet else None,
    )


def newer_publisher_recovery(prior, at):
    """Wake an idle monitor when a newer publisher receipt clears a prior broker failure."""
    blocked = {
        "broker_authentication_required",
        "broker_discovery_or_read_incomplete",
        "broker_health_stale",
        "investment_market_read_unavailable",
    }
    if not blocked.intersection(prior.get("issues", ())):
        return False
    try:
        raw = custody.read(
            deploy.HOME / "last_attempt.json", private=True, missing=True
        )
        receipt = json.loads(raw) if raw else {}
        return (
            receipt.get("status") == "ok"
            and stamp(prior["at"]) < stamp(receipt["finished_at"]) <= at
            and not blocked.intersection(receipt["issues"])
        )
    except (KeyError, ValueError, TypeError, OSError):
        return False


def scheduled(home, broker, attested, release_id=None):
    home = execution.root_dir(home)
    at = datetime.now(UTC)
    fd = os.open(home / "monitor.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return "already_running"
        # launchd wakes every minute. Outside trading hours a flat account needs a half-hour heartbeat.
        last = custody.read(home / "current.json", private=True, missing=True)
        if last:
            prior = json.loads(last)
            if (
                prior.get("service_release") == release_id
                and not os.path.lexists(home / "fault.json")
                and not rth(at)
                and not prior["execution"]["positions"]
                and not prior["execution"]["orders"]
                and timedelta() <= at - stamp(prior["at"]) < timedelta(minutes=30)
                and prior["execution"]["emergency_stop"]
                == os.path.lexists(home / "STOP")
                and not newer_publisher_recovery(prior, at)
            ):
                return "outside_hours_heartbeat_current"
        try:
            report = evaluate(home, at, broker, attested)
            report["service_release"] = release_id
        except Exception as exc:
            # Continue reconciliation and suspend outstanding purchases on upstream failures.
            execution.cycle(
                home, broker, critical_issues=["readiness_evaluation_failed"]
            )
            written(
                home / "fault.json",
                json.dumps(dict(at=at.isoformat(), error=type(exc).__name__)).encode(),
            )
            raise
        for file, raw in (
            (
                "current.json",
                json.dumps(report, indent=2, sort_keys=True, allow_nan=False),
            ),
            ("readiness.md", markdown(report)),
        ):
            written(home / file, raw.encode())
        fault = home / "fault.json"
        if fault.exists():
            fault.unlink()
        return "evaluated"
