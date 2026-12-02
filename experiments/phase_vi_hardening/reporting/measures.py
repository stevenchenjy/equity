"""Descriptive measures on identical dated portfolio and benchmark intervals."""

from collections import Counter, defaultdict
from datetime import timedelta
from math import prod
from statistics import mean

from experiments.phase_vi.execution.calendar_clock import session
from experiments.phase_vi.risk.allocation import RULES
from experiments.phase_vi.shadow.common import ANCHOR, BOOKS, POLICY, NY, clock
from .lineage import resolve


def compound(values):
    return (
        prod(1 + v for v in values) - 1
        if values and all(v is not None for v in values)
        else None
    )


def drawdown(values):
    if len(values) < 2:
        return None
    high = values[0]
    loss = 0.0
    for nav in values[1:]:
        high = max(high, nav)
        if high > 0:
            loss = max(loss, 1 - nav / high)
    return loss


def coverage(start, end, cutoff, inputs):
    day = max(start, ANCHOR)
    future_unknown = []
    missed = []
    pending = []
    seen = {r["day"] for r in inputs if r["phase"] == "close"}
    while day <= min(end, cutoff.astimezone(NY).date()):
        try:
            is_session = session(day)
        except ValueError:
            future_unknown.append(str(day))
            break
        if is_session and str(day) not in seen and cutoff >= clock(day, 18):
            (missed if cutoff >= clock(day, 18, 30) else pending).append(str(day))
        day += timedelta(days=1)
    return dict(
        observed_closes=sorted(seen),
        missed_sessions=missed,
        pending_closes=pending,
        unknown_calendar_from=next(iter(future_unknown), None),
        late_sessions=[
            r["day"] for r in inputs if r["phase"] == "close" and not r["timely"]
        ],
        missing_quotes=[
            {"session": r["day"], "symbols": r["unavailable_quotes"]}
            for r in inputs
            if r["unavailable_quotes"]
        ],
        missing_source_packets=[
            {
                "session": r["day"],
                "phase": r["phase"],
                "registry": r["registry_status"],
                "preclose": r["preclose_status"],
            }
            for r in inputs
            if r["registry_status"] != "ok" or r["preclose_status"] not in (None, "ok")
        ],
    )


def control(values, b, name):
    pairs = [
        (v["performance"][b]["daily"], v["benchmarks"][name]["daily"]) for v in values
    ]
    valid = [(a, r) for a, r in pairs if a is not None and r is not None]
    own = compound([a for a, r in valid])
    bench = compound([r for a, r in valid])
    full = bool(pairs) and len(valid) == len(pairs)
    return dict(
        complete=full,
        paired_sessions=len(valid),
        missing_sessions=len(pairs) - len(valid),
        paired_book_return=own,
        paired_control_return=bench,
        period_control_return=bench if full else None,
        paired_difference_pp=100 * (own - bench) if own is not None else None,
    )


def instrument(inst):
    k = inst.get("leverage_multiple", 1)
    if k < 0:
        return "inverse_fund"
    if k > 1:
        return "leveraged_fund"
    return inst.get("kind", "unknown")


def holdings(b, last, trail, instruments):
    if not last:
        return None
    p = next(
        (
            r["body"]
            for r in reversed(trail["position"])
            if r["body"]["book"] == b and r["day"] == last["day"]
        ),
        None,
    )
    if p is None:
        raise ValueError("missing same-close position witness")
    weights = last["risk"][b]["funded_weight_by_symbol"]
    return {
        s: dict(
            quantity=q,
            instrument=instrument(instruments.get(s, {})),
            funded_weight=weights.get(s),
            sleeves={k: v[s] for k, v in p["sleeves"].items() if v.get(s)},
        )
        for s, q in p["positions"].items()
        if q
    }


def recommendation_events(trail, period):
    versions = {r["body"]["version_id"]: r["body"] for r in trail["opportunity"]}
    counts = defaultdict(Counter)
    by_book = defaultdict(Counter)
    blocked = Counter()
    reasons = []
    for r in period["opportunity"]:
        x = r["body"]
        counts[x["engine"]][x["status"]] += 1
        if x["status"] in ("REJECTED", "DEFERRED"):
            reasons.append(
                dict(
                    day=r["day"],
                    stage="engine",
                    book=None,
                    engine=x["engine"],
                    version=x["version_id"],
                    status=x["status"],
                    reason=x["reason"],
                )
            )
    for r in period["assessment"]:
        x = r["body"]
        op = versions[x["version"]]
        by_book[x["book"] + "/" + op["engine"]][x["status"]] += 1
    for kind in ("disposition", "allocation", "order_outcome", "order", "cancellation"):
        for r in period[kind]:
            x = r["body"]
            request = x.get("request", {})
            if (
                kind == "allocation"
                and x["reason"] == "registered target with source and lot constraints"
            ):
                continue
            if kind in ("order", "order_outcome") and x["status"] not in (
                "unfilled",
                "partially_filled",
                "expired",
                "rejected",
                "canceled",
            ):
                continue
            version = x.get("version", request.get("version_id"))
            eng = versions.get(version, {}).get("engine", request.get("engine"))
            status = x.get("status", "withheld" if kind == "allocation" else "canceled")
            blocked[(x["book"], kind, status)] += 1
            reasons.append(
                dict(
                    day=r["day"],
                    stage=kind,
                    book=x["book"],
                    engine=eng,
                    version=version,
                    status=status,
                    reason=x["reason"],
                )
            )
    return dict(
        unique_opportunity_versions_by_engine={e: dict(counts[e]) for e in "ABCD"},
        assessments_by_book_and_engine=dict(by_book),
        execution_dispositions=[
            dict(book=b, stage=k, status=s, count=n)
            for (b, k, s), n in sorted(blocked.items())
        ],
        reasons=reasons,
    )


def observed_risk(v, b):
    nav = v["performance"][b]["nav"]
    k = v["risk"][b]["metrics"]
    limits = {x["id"]: x for x in RULES["profiles"]}
    profile = RULES["shadow"].get(b, {}).get("profile")
    ceiling = limits[profile]["effective_leverage"] if profile else 1
    limits_dd = limits[profile]["drawdown_threshold"] if profile else None
    out = []
    if k["gross_leg_delta"] is not None and k["gross_leg_delta"] > ceiling + 1e-8:
        out.append("marked_gross_delta_above_registered_ceiling")
    if limits_dd is not None and -k["drawdown"] >= limits_dd:
        out.append("marked_drawdown_at_registered_threshold")
    if k["margin_call"]:
        out.append("margin_call")
    if k["insolvent"] or nav <= 0:
        out.append("insolvent")
    return [dict(day=v["day"], book=b, kind=kind) for kind in out]


def book_report(b, all_values, values, last, previous, trail, fills, instruments):
    capital = POLICY["capital"]
    prior = previous["performance"][b]["nav"] if previous else capital
    navs = [v["performance"][b]["nav"] for v in values]
    active = [v for v in all_values if not v["anchor"]]
    nav = last["performance"][b]["nav"] if last else None
    live = last["risk"][b]["metrics"] if last else None
    rows = [
        dict(day=v["day"], sealed_market_timely=v["timely"], **v["performance"][b])
        for v in values
    ]
    months = defaultdict(list)
    for r in rows:
        months[r["day"][:7]].append(r["daily"])
    calendar_months = defaultdict(list)
    for v in active:
        m = v["day"][:7]
        if m in months:
            calendar_months[m].append(v["performance"][b]["daily"])
    names = POLICY["controls"][:-1] + ["matched_" + b]
    comparisons = {n: control(values, b, n) for n in names}
    own_fills = [f for f in fills if f["book"] == b]
    buy = sum(max(0, f["signed_notional"]) for f in own_fills)
    sell = sum(-min(0, f["signed_notional"]) for f in own_fills)
    avg = mean([prior] + navs) if navs else None
    charges = (
        "financing",
        "borrow",
        "fees",
        "spread_cost",
        "slippage",
        "cash_interest",
    )
    # Accounting totals are cumulative. Difference them at the two marked endpoints.
    start_metrics = previous["risk"][b]["metrics"] if previous else {}
    costs = {
        k: (live[k] - start_metrics.get(k, 0.0) if values else None) for k in charges
    }
    costs["execution_total"] = (
        sum(costs[k] for k in ("fees", "spread_cost", "slippage")) if values else None
    )
    attr = defaultdict(float)
    sleeves = defaultdict(float)
    for v in values:
        for key, amount in v["attribution"][b]["dollars"].items():
            attr[key] += amount
        for key, amount in v["sleeve_dollars"][b].items():
            sleeves[key] += amount
    latest_keys = (
        "cash",
        "settled",
        "unsettled",
        "spendable",
        "gross_exposure",
        "net_exposure",
        "gross_leg_delta",
        "net_delta",
        "effective_leverage",
        "margin_utilization",
        "initial_required",
        "maintenance_required",
    )
    positions = holdings(b, last, trail, instruments)
    types = defaultdict(
        lambda: dict(
            fills=0,
            buy_notional=0.0,
            sell_notional=0.0,
            ending_positions=0,
            ending_abs_weight=0.0,
        )
    )
    for f in own_fills:
        group = types[instrument(instruments.get(f["symbol"], {}))]
        group["fills"] += 1
        w = f["signed_notional"]
        group["buy_notional" if w > 0 else "sell_notional"] += abs(w)
    for p in (positions or {}).values():
        g = types[p["instrument"]]
        g["ending_positions"] += 1
        g["ending_abs_weight"] += abs(p["funded_weight"] or 0)
    return dict(
        registered_opening_capital=capital,
        closing_mark_session=last["day"] if last else None,
        ending_nav=nav,
        period_open_nav=prior if values else None,
        period_return=compound([r["daily"] for r in rows]),
        cumulative_return=(nav / capital - 1 if active and nav is not None else None),
        period_max_drawdown=drawdown([prior] + navs),
        inception_max_drawdown=drawdown(
            [capital] + [v["performance"][b]["nav"] for v in active]
        ),
        daily=rows,
        monthly_within_period={
            m: dict(observed_sessions=len(rr), compounded_return=compound(rr))
            for m, rr in months.items()
        },
        calendar_month_to_last_mark={
            m: dict(observed_sessions=len(rr), compounded_return=compound(rr))
            for m, rr in calendar_months.items()
        },
        benchmarks=comparisons,
        closing_exposure={k: live[k] for k in latest_keys} if live else None,
        capital_utilization=live["gross_exposure"] if live else None,
        positions=positions,
        instruments=dict(types),
        turnover=dict(
            fills=len(own_fills),
            buy_notional=buy,
            sell_notional=sell,
            signed_net_notional=buy - sell,
            gross_notional=buy + sell,
            mean_endpoint_nav=avg,
            gross_traded_fraction=(buy + sell) / avg if avg and avg > 0 else None,
            half_gross_fraction=(buy + sell) / (2 * avg) if avg and avg > 0 else None,
        ),
        costs_usd=costs,
        attribution_usd=dict(attr),
        engine_and_cash_pnl_usd=dict(sleeves),
        pnl_reconciliation_error=(
            navs[-1] - prior - sum(attr.values()) if navs else None
        ),
        risk_events=[e for v in values for e in observed_risk(v, b)],
    )


def assemble(ev, frequency, start, end, session_number):
    cutoff = ev["cutoff"]
    end = end or cutoff.astimezone(NY).date()
    trail = ev["trail"]
    period = defaultdict(
        list,
        {
            k: [r for r in rows if r["day"] and str(start) <= r["day"] <= str(end)]
            for k, rows in trail.items()
        },
    )
    allv = [r["body"] for r in trail["valuation"] if r["day"] <= str(end)]
    values = [r["body"] for r in period["valuation"] if not r["body"]["anchor"]]
    cutoff_before = values[0]["day"] if values else str(start)
    previous = next((v for v in reversed(allv) if v["day"] < cutoff_before), None)
    last = allv[-1] if allv else None
    fills = resolve(trail, period["fill"])
    inputs = [r["body"] for r in period["input"]]
    missing = (
        coverage(start, end, cutoff, inputs)
        if ev["registration"]
        else {
            "observed_closes": [],
            "missed_sessions": [],
            "pending_closes": [],
            "late_sessions": [],
            "missing_quotes": [],
            "missing_source_packets": [],
            "unknown_calendar_from": None,
        }
    )
    missing["unobserved_markouts"] = [
        dict(watch_id=x["body"]["watch_id"], horizon=x["body"]["horizon"])
        for x in period["opportunity_outcome"]
        if x["body"]["status"] != "observed"
    ]
    missing["incomplete_benchmark_observations"] = [
        dict(session=v["day"], control=k)
        for v in values
        for k, c in v["benchmarks"].items()
        if c["daily"] is None
    ]
    missing["unclassified_attribution"] = [
        dict(session=v["day"], book=b, symbols=v["attribution"][b]["unclassified"])
        for v in values
        for b in BOOKS
        if v["attribution"][b]["unclassified"]
    ]
    missing["missing_risk_inputs"] = [
        dict(
            session=v["day"],
            book=b,
            status=v["risk"][b]["market_risk"]["status"],
            missing_positions=v["risk"][b]["missing_positions"],
        )
        for v in values
        for b in BOOKS
        if v["risk"][b]["missing_positions"]
        or v["risk"][b]["market_risk"]["beta"] is None
    ]
    books = {
        b: book_report(
            b, allv, values, last, previous, trail, fills, ev["instruments"].get(b, {})
        )
        for b in BOOKS
    }
    for r in period["risk_decision"]:
        x = r["body"]
        books[x["book"]]["risk_events"].append(
            dict(
                day=r["day"],
                book=x["book"],
                kind="sealed_reduction",
                decision_id=x["decision_id"],
            )
        )
    status = "descriptive" if values else "no_completed_return_intervals"
    period_status = "closed"
    if not ev["registration"]:
        period_status = "before_registration"
    elif frequency == "checkpoint":
        period_status = (
            "sealed_checkpoint" if ev["checkpoint"] else "partial_checkpoint"
        )
    elif missing["unknown_calendar_from"]:
        period_status = "calendar_unverified"
    else:
        final = end
        try:
            while final >= start and not session(final):
                final -= timedelta(days=1)
            if cutoff < clock(final, 18):
                period_status = "in_progress"
        except ValueError:
            period_status = "calendar_unverified"
    if missing["missed_sessions"]:
        period_status = "incomplete_due_closes"
    elif missing["pending_closes"]:
        period_status = "awaiting_due_close"
    return dict(
        schema_version=1,
        period_status=period_status,
        frequency=frequency,
        start=str(start),
        end=str(end),
        effective_cutoff=cutoff.isoformat(),
        registered_at=(ev["registration"] or {}).get("registered_at"),
        evidence_class=(ev["registration"] or {}).get("mode"),
        sealed_prefix=dict(event_count=ev["events"], head=ev["head"]),
        sample=dict(
            status=status,
            return_intervals=len(values),
            inception_return_intervals=sum(not v["anchor"] for v in allv),
            late_return_intervals=sum(not v["timely"] for v in values),
        ),
        period_calendar_elapsed=cutoff.astimezone(NY).date() > end
        or (cutoff.astimezone(NY).date() == end and cutoff >= clock(end, 18)),
        requested_checkpoint=session_number,
        checkpoint_status=("sealed" if ev["checkpoint"] else "pending")
        if frequency == "checkpoint"
        else None,
        sealed_checkpoint=ev["checkpoint"],
        books=books,
        recommendations=recommendation_events(trail, period),
        simulated_fills=fills,
        unresolved_fills=sum(not f["resolved"] for f in fills),
        coverage=missing,
        collector_health={k: v for k, v in ev["collector"].items() if k != "receipt"},
    )
