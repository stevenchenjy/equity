"""Prospective eligibility from each frozen account's own sealed orders and NAV path."""

from collections import Counter
from datetime import date, timedelta
from decimal import Decimal
from math import isfinite

from experiments.operational_integration.operations import sources
from experiments.phase_vi.shadow.common import POLICY, next_session, stamp
from experiments.phase_vi_hardening.reporting.lineage import resolve


EXTERNAL_GATES = (
    "critical_clear",
    "broker_permissions",
    "account_current",
    "market_executable",
    "simulation_reconciled",
)
SCOPE = {
    "A": "Passive growth, cash-funded SPY",
    "B": "Bounded native Equity instructions, cash long only",
    "C": "Registered multihorizon cash allocation across core, native equities and tactical QQQ",
    "D": "Multihorizon allocation including leveraged funds and hedges",
    "E": "Tactical allocation permitting an inverse ETF hedge",
    "N": "Frozen weekly Nasdaq rotation permitting TQQQ and SQQQ",
}
ENGINES = {
    "A": "Strategic core",
    "B": "Native company instructions",
    "C": "Tactical trend",
    "D": "Portfolio protection",
}


def number(value):
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and isfinite(value)
    )


def performance(rows):
    """Measure the entire recorded path, retaining losses and costs on late-marked days."""
    complete = len(rows) > 1
    for prev, row in zip(rows, rows[1:]):
        if next_session(date.fromisoformat(prev["day"])).isoformat() != row["day"]:
            complete = False
    nav = [row["nav"] for row in rows]
    benchmark = [row["benchmark_nav"] for row in rows]
    valid_nav = bool(nav) and all(number(v) and v > 0 for v in nav)
    valid_benchmark = bool(benchmark) and all(number(v) and v > 0 for v in benchmark)
    if not complete or not valid_nav:
        return dict(
            net_return=None,
            benchmark_return=None,
            max_drawdown=None,
            complete_path=False,
        )
    levels = [Decimal(str(v)) for v in nav]
    peak = levels[0]
    drawdown = Decimal(0)
    for value in levels:
        peak = max(peak, value)
        drawdown = max(drawdown, (peak - value) / peak)
    return dict(
        net_return=float(levels[-1] / levels[0] - 1),
        benchmark_return=benchmark[-1] / benchmark[0] - 1 if valid_benchmark else None,
        max_drawdown=float(drawdown),
        complete_path=valid_benchmark,
    )


def row_result(
    book, sid, rows, trades, controls, healthy, lineage, benchmark, *, anchor
):
    m = performance(rows)
    if rows and rows[0]["day"] != anchor:
        m.update(
            net_return=None,
            benchmark_return=None,
            max_drawdown=None,
            complete_path=False,
        )
    sessions = sum(r["timely"] is True for r in rows[1:])
    net, loss = m["net_return"], m["max_drawdown"]
    # Compare terminal wealth with a common anchor without float round-off at equality.
    comparable = m["complete_path"] and (
        Decimal(str(rows[-1]["nav"])) * Decimal(str(rows[0]["benchmark_nav"]))
        >= Decimal(str(rows[-1]["benchmark_nav"])) * Decimal(str(rows[0]["nav"]))
    )
    control = controls.get(sid, {})
    gates = {
        "sessions_20": sessions >= 20,
        "completed_trades_5": trades >= 5,
        "positive_after_costs": net is not None and net > 0,
        "risk_matched_performance": comparable,
        "drawdown_below_10pct": loss is not None and loss < 0.10,
        **{k: control.get(k) is True for k in EXTERNAL_GATES},
        "authorized_instruments": book in ("A", "B", "C"),
        "source_integrity": healthy
        and m["complete_path"]
        and lineage
        and not any(r["risk_failure"] for r in rows[-1:]),
    }
    reconciled = trades > 0 and lineage
    gates["simulation_reconciled"] = gates["simulation_reconciled"] and reconciled
    return dict(
        strategy_id=sid,
        book=book,
        scope=SCOPE[book],
        benchmark=benchmark,
        anchor=rows[0]["day"] if rows else None,
        latest_session=rows[-1]["day"] if rows else None,
        sessions=sessions,
        observed_sessions=max(0, len(rows) - 1),
        completed_trades=trades,
        fill_lineage_verified=lineage,
        simulated_fill_reconciled=reconciled,
        **m,
        gates=gates,
        eligible=all(gates.values()),
        reasons=[k for k, v in gates.items() if not v],
    )


def book_trades(book, traces):
    own = [f for f in traces if f["book"] == book]
    orders = {}
    for f in own:
        orders.setdefault(f["order_id"], []).append(f)

    def complete(oid, fills):
        return (
            not oid.startswith("@risk/")
            and all(f["resolved"] and not f["observed_late"] for f in fills)
            and any("filled" in f["order_outcomes"] for f in fills)
        )

    return (
        sum(complete(oid, fills) for oid, fills in orders.items()),
        all(f["resolved"] for f in own),
        own,
    )


def evaluate(as_of, *, controls=None, inputs=None):
    """Use an as-of-clipped, independently verified store. Unknown control evidence fails closed."""
    cutoff = stamp(as_of)
    controls = controls or {}
    inputs = inputs or sources.Inputs(cutoff)
    if inputs.now != cutoff:
        raise ValueError("readiness source cutoff mismatch")
    ev = inputs.shadow
    if ev["cutoff"] != cutoff or ev["registration"]["mode"] != "prospective":
        raise ValueError(
            "pilot evaluation requires cutoff-matched prospective evidence"
        )
    trail = ev["trail"]
    traces = resolve(trail, trail["fill"]) if trail["fill"] else []
    health = ev["collector"]
    ok = (
        health["status"] == "ok"
        and health.get("head_verified") is True
        and health.get("head_is_latest_as_of") is True
        and health.get("stale_as_of") is False
        and not health["issues"]
    )
    snapshots = [r["body"] for r in trail["valuation"]]
    result = []
    for b, sid in ev["registration"]["portfolios"].items():
        if POLICY["portfolios"][b]["id"] != sid:
            raise ValueError("unregistered portfolio identity")
        daily = []
        for i, v in enumerate(snapshots):
            if v["session_number"] != i or v["anchor"] != (i == 0):
                raise ValueError("noncontiguous frozen portfolio session numbers")
            risk = v["risk"][b]["metrics"]
            daily.append(
                dict(
                    day=v["day"],
                    nav=v["performance"][b]["nav"],
                    benchmark_nav=v["benchmarks"]["matched_" + b]["nav"],
                    timely=v["timely"],
                    risk_failure=bool(risk["insolvent"] or risk["margin_call"]),
                )
            )
        completed, lineage, own = book_trades(b, traces)
        row = row_result(
            b,
            sid,
            daily,
            completed,
            controls,
            ok,
            lineage,
            "prior_net_beta_SPY_cash/" + b,
            anchor=POLICY["anchor"],
        )
        instruments = ev["instruments"].get(b, {})
        eligible_history = all(
            f["method"] == "ordinary"
            and instruments.get(f["symbol"], {}).get("kind") in {"stock", "fund"}
            and instruments[f["symbol"]].get("leverage_multiple") == 1
            for f in own
        ) and all(
            0 <= v["risk"][b]["metrics"]["effective_leverage"] <= 1 + 1e-9
            and v["risk"][b]["metrics"]["cash"] >= -1e-8
            for v in snapshots
        )
        if not eligible_history and row["gates"]["authorized_instruments"]:
            row["gates"]["authorized_instruments"] = False
            row["reasons"].append("authorized_instruments")
            row["eligible"] = False
        row.update(
            fills=len(own),
            executed_symbols=sorted({f["symbol"] for f in own}),
            execution_methods=sorted({f["method"] for f in own if f["method"]}),
            source_head=ev["head"],
            simulation_cost_basis="frozen net NAV after spread, slippage and direct fees",
        )
        result.append(row)

    nas = inputs.nasdaq
    history = inputs.nasdaq_history
    trace = nas.get("execution_trace", {})
    own = [f for f in trace.get("traces", []) if f["book"] == "nasdaq_126"]
    # Nasdaq engine seals a terminal fill per executed order at its single eligible close.
    completed = {f["original_order_id"] for f in own if f["timeliness"] == "timely"}

    def fresh_at(k):
        return bool(
            nas.get(k)
            and timedelta(0) <= cutoff - stamp(nas[k]) <= timedelta(minutes=90)
        )

    healthy = (
        fresh_at("collector_checked_at")
        and fresh_at("witness_checked_at")
        and (
            bool(nas.get("next_due"))
            and cutoff <= stamp(nas["next_due"]) + timedelta(minutes=30)
            or len(history) - 1 == 126
        )
    )
    row = row_result(
        "N",
        "nasdaq_126",
        history,
        len(completed),
        controls,
        healthy,
        bool(history) and bool(trace) and len(own) == trace.get("primary_fills"),
        "static_scaled_qqq",
        anchor=sources.SPEC["calendar"]["expected_anchor"],
    )
    row.update(
        fills=len(own),
        executed_symbols=sorted({f["symbol"] for f in own}),
        execution_methods=["ETF rotation"] if own else [],
        source_latest_seal=nas.get("latest_seal"),
        simulation_cost_basis="frozen net equity including trading costs and cash interest",
    )
    result.append(row)
    counts = Counter(
        f["engine"] for f in traces if f["resolved"] and not f["observed_late"]
    )
    return dict(
        as_of=cutoff.isoformat(),
        strategies=result,
        registry_mode="prospective",
        thresholds=dict(
            sessions=20,
            completed_simulated_trades=5,
            net_return_above=0,
            benchmark_excess_at_least=0,
            max_drawdown_below=0.10,
        ),
        engine_monitoring={
            k: dict(
                name=name,
                attributed_fill_events=counts[k],
                eligible=False,
                basis="Sleeve observations across books lack an independently capitalized net NAV and matched benchmark.",
            )
            for k, name in ENGINES.items()
        },
        measurement="Completed trades count distinct voluntary, fully executed simulated orders. Partial fills and benchmark trades add no completed order. Performance covers every sealed interval since the registered anchor. The session threshold counts timely prospective sessions. The matched control must cover the identical path.",
    )
