"""Validate canonical source, signed intent, funded portfolio and exact P&L linkage."""

from collections import Counter
from datetime import date, timedelta
from math import exp, sin

from experiments.phase_vi.engines.schema import validate
from experiments.phase_vi.shadow import books
from experiments.phase_vi.shadow.common import close, digest
from experiments.phase_vi.shadow.test_independent import ANCHOR, D1, D2, native, pack

SECTORS = {"SPY": "broad", "QQQ": "growth", "EXM": "synthetic company"}


def packet(day, phase="close", registry=None, **kwargs):
    p = pack(day, phase, registry, **kwargs)
    # SPY below its trend, QQQ above its trend. Correlated innovations raise funded
    # QQQ's measured beta, which can trigger Engine D after the first asset fill.
    for symbol, (growth, noise) in {
        "SPY": (-0.0008, 0.003),
        "QQQ": (0.0015, 0.009),
        "TQQQ": (0.0045, 0.027),
        "SH": (0.0008, -0.003),
    }.items():
        record = p["market"][symbol]
        for bar in record["bars"]:
            t = (date.fromisoformat(bar["date"]) - ANCHOR).days
            bar["close"] = 100 * exp(growth * t + noise * sin(t))
        prices = record["bars"]
        record.update(
            mark=prices[-1]["close"],
            daily_return=prices[-1]["close"] / prices[-2]["close"] - 1,
            sha256=digest([symbol, prices]),
        )
    return p


def exercise(invalidate=False):
    preclose = (close(D1) - timedelta(microseconds=1)).isoformat()
    current = native(D1, "HOLD" if invalidate else "ACTIONABLE_BUY", cutoff=preclose)
    packets = [
        packet(ANCHOR),
        packet(D1, "intraday", native(D1)),
        packet(D1, registry=current, preclose_registry=current),
        packet(D2),
    ]
    state = books.initial()
    ledger = {}
    summaries = []
    for p in packets:
        state, events, summary = books.step(state, p, SECTORS)
        for (kind, key), body in events.items():
            if kind == "opportunity":
                validate(body)
            if (kind, key) in ledger and ledger[kind, key] != body:
                raise ValueError("conflicting event lineage")
            ledger[kind, key] = body
        if summary:
            summaries.append(summary)
    ids = {
        body["request"]["id"]: body["request"]
        for (kind, key), body in ledger.items()
        if kind == "order"
    }
    connected = []
    for (kind, key), body in ledger.items():
        if kind != "fill":
            continue
        order = ids[body["order_id"]]
        alloc = ledger["allocation", order["allocation_id"]]
        comparison = ledger["comparison", alloc["comparison_id"]]
        assess = ledger["assessment", body["decision_id"]]
        opp = ledger["opportunity", digest(["opportunity", order["version_id"]])]
        if not (
            body["opportunity_id"]
            == opp["opportunity_id"]
            == assess["opportunity_id"]
            == alloc["opportunity_id"]
            and assess["version"]
            == comparison["version"]
            == alloc["version"]
            == opp["version_id"]
            and comparison["decision_id"] == alloc["decision_id"] == body["decision_id"]
        ):
            raise ValueError("broken economic or research identity")
        connected.append(
            {
                "book": body["book"],
                "engine": opp["engine"],
                "symbol": body["symbol"],
                "opportunity": opp["opportunity_id"],
                "decision": body["decision_id"],
                "source_digest": opp["sources"][0]["sha256"],
                "direction": opp["direction"],
                "reason": opp["reason"],
                "side": opp["implementation"]["side"],
                "holding_sessions": opp["holding_period"]["expected_sessions"],
                "information_cutoff": opp["information_cutoff"],
                "filled": body["at"],
                "units": body["quantity"],
                "order": body["order_id"],
                "allocation_profile": alloc["profile"],
                "comparisons": len(comparison["alternatives"]),
            }
        )
    counts = Counter(v["status"] for (k, _), v in ledger.items() if k == "opportunity")
    return {
        "label": "synthetic_frozen_engine_replay",
        "sessions": state["sessions"],
        "books": list(state["books"]),
        "dispositions": dict(sorted(counts.items())),
        "connected_fills": connected,
        "invalidations": [v for (k, _), v in ledger.items() if k == "cancellation"],
        "no_action_marked_as_fill": False,
        "attribution_error_usd": max(
            abs(r["identity_error"])
            for s in summaries
            for r in s["attribution"].values()
        ),
        "closing_nav": summaries[-1]["performance"],
        "last_sleeve_attribution": summaries[-1]["sleeve_dollars"],
    }
