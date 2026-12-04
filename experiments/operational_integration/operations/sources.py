"""Read existing research publications. All observation and report cutoffs have offsets."""

from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, timedelta
import fcntl
import hashlib
import json
from math import isclose
from pathlib import Path
import shutil
import sqlite3
import tempfile
from statistics import mean

from experiments.phase_v.registry.engine import canonical
from experiments.phase_vi.shadow.common import (
    HOME as SHADOW,
    NY,
    POLICY,
    close as market_close,
    stamp,
)
from experiments.phase_vi_hardening.calendar.settlement_review import (
    REVIEW_DATE,
    DECISION_BY,
)
from experiments.phase_vi_hardening.reporting import custody
from experiments.phase_vi_hardening.reporting.evidence import evidence, fixed_source
from experiments.phase_vi_hardening.reporting.measures import assemble
from experiments.phase_vi_hardening.reporting.lineage import resolve
from experiments.phase_vi_hardening.reporting.evidence import window

ROOT = Path(__file__).resolve().parents[3]
SUPPORT = SHADOW.parent
SPEC_FILE = ROOT / "experiments/phase_iii/forward/specification.json"
SPEC = json.loads(SPEC_FILE.read_bytes())
LABELS = {
    "nasdaq": "org.equity.research.nasdaq-shadow-v1",
    "decisions": "local.equity.research.decision-evaluation-v1",
    "shadow": "org.equity.research.phase-vi-collector-v1",
    "shadow_health": "org.equity.research.phase-vi-health-v1",
    "account_evidence": "org.equity.research.local-account-evidence-v1",
}


def source_json(path):
    raw = custody.read(path, missing=True)
    return json.loads(raw) if raw is not None else None


def older(receipt, asof, *keys):
    if receipt:
        for key in keys:
            if key in receipt:
                return receipt if stamp(receipt[key]) <= asof else None
    return None


def read_lock(file, timeout=15):
    import time

    until = time.monotonic() + timeout
    while True:
        try:
            fcntl.flock(file, fcntl.LOCK_SH | fcntl.LOCK_NB)
            return
        except BlockingIOError:
            if time.monotonic() >= until:
                raise TimeoutError("research source writer is busy")
            time.sleep(0.1)


def nasdaq_execution_trace(records):
    """Join each strategy and benchmark execution to its preceding sealed signal, order and mark."""
    previous = None
    fills, orders = [], 0
    counts = dict.fromkeys(["nasdaq_126", *SPEC["benchmarks"]], 0)
    for record in records:
        accounts = record["accounts"]
        if set(accounts) != set(counts):
            raise ValueError("unexpected registered Nasdaq account set")
        for name, account in accounts.items():
            orders += len(account["orders"])
            earlier = previous["accounts"][name] if previous else {}
            pending = {o["id"]: o for o in earlier.get("orders", [])}
            for index, fill in enumerate(account["executions"]):
                symbol, oid = fill["symbol"], fill["order_id"]
                origin = pending.get(oid)
                source = record["sources"].get(symbol)
                if not (
                    previous
                    and origin
                    and isinstance(earlier.get("signal"), dict)
                    and symbol in earlier["signal"]
                    and source
                    and origin["symbol"] == symbol
                    and fill["signal_date"] == previous["session"]
                    and origin["eligible_close"] == fill["date"] == record["session"]
                    and stamp(previous["sealed_utc"])
                    < market_close(date.fromisoformat(record["session"]))
                    <= stamp(source["observed_utc"])
                    <= stamp(record["sealed_utc"])
                    and isclose(fill["mark"], record["marks"][symbol], rel_tol=1e-12)
                    and isclose(
                        fill["notional"],
                        abs(fill["units"] * fill["mark"]),
                        rel_tol=1e-10,
                        abs_tol=1e-8,
                    )
                    and isclose(
                        fill["transaction_cost"],
                        sum(
                            fill[k]
                            for k in ("spread_cost", "slippage_cost", "commission")
                        ),
                        rel_tol=1e-10,
                        abs_tol=1e-8,
                    )
                ):
                    raise ValueError(
                        "Nasdaq execution lacks its original signal, prior order, matching mark or costs"
                    )
                counts[name] += 1
                label = "primary" if name == "nasdaq_126" else "benchmark/" + name
                fills.append(
                    {
                        "book": name,
                        "fill_id": f"nasdaq/{label}/fill/{record['session']}/{index}",
                        "original_order_id": oid,
                        "symbol": symbol,
                        "side": fill["side"],
                        "signal_session": fill["signal_date"],
                        "decision_and_order_sealed_at": previous["sealed_utc"],
                        "eligible_close": origin["eligible_close"],
                        "simulated_fill_session": record["session"],
                        "mark_source_observed_at": source["observed_utc"],
                        "mark_source_sha256": source["sha256"],
                        "fill_sealed_at": record["sealed_utc"],
                        "timeliness": fill["observation_quality"],
                    }
                )
        previous = record
    return {
        "orders": orders,
        "all_fills": len(fills),
        "fills_by_book": counts,
        "primary_fills": counts["nasdaq_126"],
        "benchmark_fills": sum(counts.values()) - counts["nasdaq_126"],
        "traces": fills,
        "order_rejection_tracking": "The frozen Nasdaq ledger records precommitted targets, orders and resulting executions; separate order-rejection events are unavailable.",
    }


def nasdaq(asof, *, history=None):
    home = SUPPORT / "EquityNasdaqShadow" / "state"
    with (home / "collector.lock").open("rb") as lock:
        read_lock(lock)
        files = sorted((home / "ledger").glob("*.json"))
        witness = source_json(home / "head.json")
        if not witness or witness["count"] != len(files) or not files:
            raise ValueError("Nasdaq journal and current head witness differ")
        parent = hashlib.sha256(SPEC_FILE.read_bytes()).hexdigest()
        items = []
        for p in files:
            env = source_json(p)
            r = env["record"]
            sha = hashlib.sha256((canonical(r) + "\n").encode()).hexdigest()
            if (
                sha != env["sha256"]
                or r["previous_sha256"] != parent
                or p.name != r["session"] + ".json"
            ):
                raise ValueError("Nasdaq journal hash or session mismatch")
            parent = sha
            if stamp(r["sealed_utc"]) <= asof:
                items.append(r)
        if parent != witness["sha256"]:
            raise ValueError("Nasdaq journal head mismatch")
    pending = {
        k: {"scheduled_date": d, "status": "pending"}
        for k, d in SPEC["checkpoints"].items()
    }
    fills = 0
    simulated_orders, simulated_fills = {}, {}
    for i, r in enumerate(items):
        primary = r["accounts"]["nasdaq_126"]
        for order in primary["orders"]:
            order_id = "nasdaq/primary/order/" + order["id"]
            simulated_orders[order_id] = {"id": order_id, "sealed_at": r["sealed_utc"]}
        for index, execution in enumerate(primary["executions"]):
            fill_id = f"nasdaq/primary/fill/{r['session']}/{index}"
            simulated_fills[fill_id] = {
                "id": fill_id,
                "order_id": "nasdaq/primary/order/" + execution["order_id"],
                "sealed_at": r["sealed_utc"],
            }

        fills += len(r["accounts"]["nasdaq_126"]["executions"])
        if str(i) in pending:
            pending[str(i)].update(
                status="sealed",
                sealed_at=r["sealed_utc"],
                accounts={k: a["checkpoint"] for k, a in r["accounts"].items()},
            )
    if history is not None:
        history.extend(
            {
                "day": r["session"],
                "timely": r["observed_timely"],
                "nav": r["accounts"]["nasdaq_126"]["state"]["equity"],
                "benchmark_nav": r["accounts"]["static_scaled_qqq"]["state"]["equity"],
                "risk_failure": any(
                    r["accounts"]["nasdaq_126"]["state"].get(k)
                    for k in ("insolvent", "liquidation", "margin_breach")
                ),
            }
            for r in items
        )
    last = items[-1] if items else {}
    status = older(source_json(home / "status.json"), asof, "as_of")
    att = older(
        source_json(SUPPORT / "EquityNasdaqShadowWitness" / "last_scheduled.json"),
        asof,
        "checked_utc",
    )
    st = {k: a["state"] for k, a in last.get("accounts", {}).items()}
    return dict(
        sessions=max(0, len(items) - 1),
        sealed_records=len(items),
        last_session=last.get("session"),
        latest_seal=last.get("sealed_utc"),
        simulated_primary_fills=fills,
        execution_trace=nasdaq_execution_trace(items),
        source_lineage={
            "orders": {
                "count": len(simulated_orders),
                "latest": list(simulated_orders.values())[-12:],
            },
            "fills": {
                "count": len(simulated_fills),
                "latest": list(simulated_fills.values())[-12:],
            },
        },
        late_marks=sum(not r["observed_timely"] for r in items),
        checkpoints=pending,
        accounts=st,
        collector_checked_at=status.get("as_of") if status else None,
        witness_checked_at=att.get("checked_utc") if att else None,
        next_due=status.get("earliest_collect") if status else None,
    )


def decisions(asof, start=None, end=None):
    home = SUPPORT / "EquityDecisionResearch"
    decisions = {}
    selected = {}
    groups = defaultdict(list)
    latest_outcomes = []
    counts = Counter()
    head = "0" * 64
    events = 0
    with tempfile.TemporaryDirectory() as tmp:
        mirror = Path(tmp) / "ledger.sqlite3"
        with (home / "cycle.lock").open("rb") as lock:
            read_lock(lock)
            for ext in ("", "-wal"):
                src = home / ("ledger.sqlite3" + ext)
                if custody.regular(src, missing=bool(ext)):
                    shutil.copyfile(src, Path(str(mirror) + ext))
        with closing(sqlite3.connect(mirror.as_uri() + "?mode=ro", uri=True)) as db:
            for seq, kind, identity, sealed, body, previous, digest in db.execute(
                "SELECT seq,kind,id,sealed,body,prev,hash FROM ledger ORDER BY seq"
            ):
                if stamp(sealed) > asof:
                    break
                actual = hashlib.sha256(
                    canonical([head, kind, identity, sealed, body]).encode()
                ).hexdigest()
                if seq != events + 1 or previous != head or digest != actual:
                    raise ValueError("Phase V registry prefix differs")
                head = digest
                events += 1
                local = stamp(sealed).astimezone(NY).date()
                in_window = (start is None or local >= start) and (
                    end is None or local <= end
                )
                if in_window:
                    counts[kind] += 1
                if kind == "decision":
                    r = json.loads(body)
                    decisions[identity] = (r["action"], r["origin"], r.get("ticker"))
                    if in_window:
                        selected[identity] = decisions[identity]
                elif kind == "outcome":
                    r = json.loads(body)
                    src = decisions.get(r["decision_id"])
                    if src is None:
                        raise ValueError("outcome lacks its captured source decision")
                    if in_window:
                        groups[(src[0], r["sessions"])].append(r)
                        latest_outcomes.append(
                            {
                                "id": "phase-v/outcome/" + identity,
                                "decision_id": "phase-v/decision/" + r["decision_id"],
                                "sealed_at": sealed,
                            }
                        )
                        latest_outcomes = latest_outcomes[-12:]
    quality = []
    for (action, horizon), rr in sorted(groups.items()):

        def avg(k):
            xs = [x[k] for x in rr if x.get(k) is not None]
            return mean(xs) if xs else None

        quality.append(
            dict(
                action=action,
                horizon=horizon,
                observed=len(rr),
                unique_decisions=len({x["decision_id"] for x in rr}),
                mean_security_return=avg("security_return"),
                mean_excess_spy=avg("excess_spy"),
                mean_excess_sector=avg("excess_sector"),
                mean_mfe=avg("mfe_close"),
                mean_mae=avg("mae_close"),
                mean_brier_positive=avg("brier_positive"),
                positive_excess_fraction=mean(x["excess_spy"] > 0 for x in rr),
            )
        )
    attempt = older(source_json(home / "last_attempt.json"), asof, "finished_utc")
    return dict(
        verified_events=events,
        source_head=head,
        decisions=counts["decision"],
        outcomes=counts["outcome"],
        recent_outcomes=latest_outcomes,
        actions=dict(Counter(x[0] for x in selected.values())),
        origins=dict(Counter(x[1] for x in selected.values())),
        tickers_mapped=sum(bool(x[2]) for x in selected.values()),
        quality=quality,
        checked_at=attempt.get("finished_utc") if attempt else None,
        status=attempt.get("status") if attempt else None,
    )


def authorization(asof):
    h = older(
        source_json(SUPPORT / "EquityBrokerResearch" / "health.json"),
        asof,
        "recorded_at",
    )
    if not h:
        return dict(auth_status="unverified", recorded_at=None, capability_status={})
    if h.get("private_values_emitted") is not False or h.get("schema_version") != 1:
        raise ValueError("unrecognized sanitized broker health schema")
    return {
        k: h.get(k)
        for k in (
            "recorded_at",
            "auth_status",
            "transport",
            "capability_status",
            "private_values_emitted",
            "quote_book_as_of",
            "probe_status",
        )
    }


def calendar(asof):
    day = asof.astimezone(NY).date()
    return {
        "settlement_review": {
            "begin_on": REVIEW_DATE,
            "decision_by": DECISION_BY,
            "review_open": str(day) >= REVIEW_DATE,
            "deadline_due": asof >= stamp(DECISION_BY),
        },
        "exchange_calendar": {
            "last_verified_year": 2028,
            "review_by": "2028-12-29",
            "deadline_due": day >= date(2028, 12, 29),
        },
    }


def issues(view, now):
    pending = []
    for service, active in view["loaded"].items():
        if not active:
            pending.append(service + "_job_unloaded")
    h = view["shadow_health"]
    if h["status"] != "ok" or h.get("stale_as_of"):
        pending.append(
            "shadow_health_" + ("stale" if h.get("stale_as_of") else h["status"])
        )
    pending.extend("shadow_" + str(tag) for tag in h.get("issues", []))
    for tag, at, limit in [
        ("decision_registry", view["decisions"]["checked_at"], 90),
        ("nasdaq_collector", view["nasdaq"]["collector_checked_at"], 90),
        ("nasdaq_witness", view["nasdaq"]["witness_checked_at"], 90),
    ]:
        if not at or (now - stamp(at)).total_seconds() > limit * 60:
            pending.append(tag + "_stale_or_missing")
    nd = view["nasdaq"].get("next_due")
    if nd and now > stamp(nd) + timedelta(minutes=30):
        pending.append("nasdaq_session_overdue")
    if view["decisions"]["status"] not in ("ok", None):
        pending.append("decision_registry_" + view["decisions"]["status"])
    a = view["broker"]
    if a["auth_status"] != "authenticated":
        pending.append("broker_" + str(a["auth_status"]))
    if not a["recorded_at"] or now - stamp(a["recorded_at"]) > timedelta(hours=26):
        pending.append("broker_health_stale")
    pending.extend(
        "calendar_" + k for k, x in view["calendar"].items() if x["deadline_due"]
    )
    return sorted(set(pending))


def current_inputs(cutoff, inputs, clock, *, support=SUPPORT):
    """Acquire current evidence. A healthy handoff may justify one newer as-of snapshot."""
    data = inputs(cutoff)
    view = data.overview()
    possible = []
    dec, nas = view["decisions"], view["nasdaq"]
    if dec["checked_at"] is None and dec["status"] is None:
        possible.append(
            (
                "decision_registry",
                "EquityDecisionResearch/last_attempt.json",
                "finished_utc",
                lambda r: (
                    r.get("status") == "ok" and r.get("input_and_price_errors") == 0
                ),
            )
        )
    if nas.get("collector_checked_at") is None and not nas.get("source_error"):
        possible.append(
            (
                "nasdaq_collector",
                "EquityNasdaqShadow/state/status.json",
                "as_of",
                lambda r: (
                    r.get("spec_sha256")
                    == hashlib.sha256(SPEC_FILE.read_bytes()).hexdigest()
                    and r.get("record_count", 0) > 0
                ),
            )
        )
    if nas.get("witness_checked_at") is None and not nas.get("source_error"):
        possible.append(
            (
                "nasdaq_witness",
                "EquityNasdaqShadowWitness/last_scheduled.json",
                "checked_utc",
                lambda r: (
                    r.get("mode") == "scheduled"
                    and r.get("gui_job_loaded") is True
                    and bool(r.get("head"))
                ),
            )
        )
    observed = []
    for name, relative, key, healthy in possible:
        try:
            receipt = source_json(support / relative)
            if receipt and healthy(receipt):
                observed.append((name, stamp(receipt[key])))
        except (OSError, ValueError, KeyError, TypeError):
            continue
    if observed:
        newer = clock()
        allowed = {
            role + "_stale_or_missing"
            for role, read_at in observed
            if cutoff < read_at <= newer
        }
        if allowed and newer - cutoff <= timedelta(seconds=60):
            # Only freshness exceptions directly explained by the overlap can clear.
            # Keep unrelated failures, even if they disappeared during this read.
            persistent = set(issues(view, cutoff)) - allowed
            data = inputs(newer)
            return newer, data, data.overview(), persistent
    return cutoff, data, view, set()


def nasdaq_view(at, *, history=None):
    try:
        return nasdaq(at, history=history)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return dict(
            sessions=None,
            sealed_records=None,
            simulated_primary_fills=None,
            last_session=None,
            collector_checked_at=None,
            witness_checked_at=None,
            source_error=type(exc).__name__,
            checkpoints={
                n: dict(scheduled_date=d, status="unverified")
                for n, d in SPEC["checkpoints"].items()
            },
        )


def decision_view(at, start=None, end=None):
    try:
        return decisions(at, start, end)
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error) as exc:
        return dict(
            decisions=None,
            outcomes=None,
            quality=[],
            checked_at=None,
            status="unverified",
            source_error=type(exc).__name__,
        )


def shadow_activity(ev):
    """Book-level outcomes and eligibility at the as-of cutoff, including the anchor."""
    trail = ev["trail"]
    states = {}
    for kind in ("order", "order_outcome"):
        for row in trail[kind]:
            b = row["body"]
            key = (b["book"], b["request"]["id"])
            if key not in states or stamp(row["sealed_at"]) >= stamp(
                states[key]["sealed_at"]
            ):
                states[key] = row
    recorded = ev["collector"].get("receipt") or {}
    traces = resolve(trail, trail["fill"]) if trail["fill"] else []
    first = date.fromisoformat(POLICY["first_full_session"])
    books = {}
    for book in ev["registration"]["portfolios"]:
        orders = [r["body"] for (owner, _), r in states.items() if owner == book]
        live = [
            r
            for r in orders
            if r["status"]
            not in {"filled", "rejected", "canceled", "expired", "unfilled"}
        ]
        assessment = Counter(
            r["body"]["status"]
            for r in trail["assessment"]
            if r["body"]["book"] == book
        )
        books[book] = {
            "assessments": dict(assessment),
            "orders": len(orders),
            "order_states": dict(Counter(str(o["status"]) for o in orders)),
            "open_simulated_orders": len(live),
            "next_order_eligible_at": min(
                (o["request"]["eligible_at"] for o in live), key=stamp, default=None
            ),
            "simulated_fills": sum(r["body"]["book"] == book for r in trail["fill"]),
        }
    return {
        "registered_at": ev["registration"]["registered_at"],
        "registered_anchor": POLICY["anchor"],
        "first_full_session": first.isoformat(),
        "first_eligible_full_close": market_close(first).isoformat(),
        "recorded_valuations": len(trail["valuation"]),
        "books": books,
        "collector_outcomes": {
            k: recorded.get(k)
            for k in (
                "checked_at",
                "last_collector_attempt",
                "next_required_close",
                "missed_sessions",
                "late_reconstructed_closes",
                "pending_sessions",
                "issues",
            )
        },
        "fill_traces": [
            {
                k: r.get(k)
                for k in (
                    "day",
                    "book",
                    "fill_id",
                    "order_id",
                    "order_event",
                    "decision_id",
                    "decision_event",
                    "decision_sealed_at",
                    "decision_packet",
                    "opportunity_id",
                    "allocation_event",
                    "comparison_event",
                    "position_event",
                    "fill_quote_verified",
                    "resolved",
                    "fill_sealed_at",
                    "issues",
                )
            }
            for r in traces
        ],
    }


class Inputs:
    def __init__(self, now):
        import os, subprocess

        self.now = now
        self.shadow = evidence(SHADOW, now)
        self.nasdaq_history = []
        self.nasdaq = nasdaq_view(now, history=self.nasdaq_history)
        self.registry = decision_view(now)
        self.live = {
            key: subprocess.run(
                ["/bin/launchctl", "print", f"gui/{os.getuid()}/{lab}"],
                capture_output=True,
            ).returncode
            == 0
            for key, lab in LABELS.items()
        }

    def overview(self):
        ev = self.shadow
        last = ev["trail"]["valuation"][-1]["body"] if ev["trail"]["valuation"] else {}
        fills = Counter(x["body"]["book"] for x in ev["trail"]["fill"])
        return dict(
            as_of=self.now.isoformat(),
            source_mode=ev["registration"]["mode"],
            registry_registered_at=ev["registration"]["registered_at"],
            shadow_head=ev["head"],
            shadow_events=ev["events"],
            shadow_activity=shadow_activity(ev),
            simulated_source_lineage={
                kind: {
                    "count": len(ev["trail"][kind]),
                    "latest": [
                        {
                            "id": "phase-vi/" + kind + "/" + r["key"],
                            "sealed_at": r["sealed_at"],
                        }
                        for r in ev["trail"][kind][-12:]
                    ],
                }
                for kind in ("order", "fill", "order_outcome")
            },
            shadow_sessions=last.get("session_number", 0),
            shadow_simulated_fills={b: fills[b] for b in "ABCDE"},
            shadow_last_session=last.get("day"),
            shadow_checkpoints={
                str(n): (
                    "sealed"
                    if any(r["key"] == str(n) for r in ev["trail"]["checkpoint"])
                    else "pending"
                )
                for n in (20, 60, 126, 252, 756)
            },
            shadow_health={k: v for k, v in ev["collector"].items() if k != "receipt"},
            nasdaq=self.nasdaq,
            decisions=self.registry,
            broker=authorization(self.now),
            calendar=calendar(self.now),
            loaded=self.live,
        )

    def report(self, kind, period, cutoff, checkpoint=None):
        if kind == "nasdaq":
            n = nasdaq(cutoff)
            check = n["checkpoints"][str(checkpoint)]
            if check["status"] != "sealed":
                raise ValueError("Nasdaq checkpoint has no original seal")
            return dict(
                kind=kind,
                cutoff=cutoff.isoformat(),
                nasdaq_checkpoint=check,
                session=checkpoint,
            )
        if kind == "daily":
            start = end = date.fromisoformat(period)
            limit = cutoff
        else:
            start, end, limit = window(
                kind, period if kind != "checkpoint" else None, checkpoint, cutoff
            )
        ev = (
            self.shadow
            if limit == self.now and checkpoint is None
            else evidence(SHADOW, limit, session_number=checkpoint)
        )
        r = assemble(ev, kind, start, end, checkpoint)
        r["requested_as_of"] = cutoff.isoformat()
        return dict(
            kind=kind,
            cutoff=ev["cutoff"].isoformat(),
            portfolio=r,
            instrument_pnl=instrument_pnl(ev, r),
            nasdaq=self.nasdaq
            if ev["cutoff"] == self.now
            else nasdaq_view(ev["cutoff"]),
            recommendations=decision_view(ev["cutoff"], start, end),
        )


def instrument_pnl(ev, r, *, source_home=SHADOW, prospective=True):
    """Attribute prior marked units at instrument total return and charge each simulated fill."""
    trail = ev["trail"]
    values = [x["body"] for x in trail["valuation"]]
    marks = {
        entry["day"]: entry
        for entry in trail["input"]
        if entry["body"]["phase"] == "close"
    }
    days = {x["day"] for x in r["books"]["A"]["daily"]}
    result = {
        b: dict(symbols={}, portfolio_change=None, cash_and_funding=None, residual=None)
        for b in r["books"]
    }
    if not days:
        return result
    with fixed_source(source_home, prospective=prospective) as (db, _):
        for previous, current in zip(values, values[1:]):
            day = current["day"]
            if day not in days:
                continue
            ref = marks[day]
            raw = db.execute(
                "SELECT body FROM ledger WHERE kind='input' AND id=? AND sealed=?",
                (ref["key"], ref["sealed_at"]),
            ).fetchone()
            if not raw:
                raise ValueError("market packet disappeared from its original seal")
            market = json.loads(raw[0])["market"]
            for b, z in result.items():
                weights = previous["risk"][b]["funded_weight_by_symbol"]
                nav = previous["performance"][b]["nav"]
                for symbol, w in weights.items():
                    if not w:
                        continue
                    pnl = z["symbols"].setdefault(
                        symbol, dict(holding_pnl=0.0, execution_costs=0.0, net=0.0)
                    )
                    pnl["holding_pnl"] += nav * w * market[symbol]["daily_return"]
    for f in r["simulated_fills"]:
        pnl = result[f["book"]]["symbols"].setdefault(
            f["symbol"], dict(holding_pnl=0.0, execution_costs=0.0, net=0.0)
        )
        pnl["execution_costs"] += f["fee"] + f["spread"] + f["slippage"]
    for b, z in result.items():
        for pnl in z["symbols"].values():
            pnl["net"] = pnl["holding_pnl"] - pnl["execution_costs"]
        x = r["books"][b]
        z["portfolio_change"] = x["ending_nav"] - x["period_open_nav"]
        z["cash_and_funding"] = x["engine_and_cash_pnl_usd"]["cash_and_funding"]
        z["residual"] = (
            z["portfolio_change"]
            - sum(s["net"] for s in z["symbols"].values())
            - z["cash_and_funding"]
        )
    return result
