"""Measure accepted research changes and expose unfinished checkpoints.

No mutable queue of our own. Rebuild from the three versioned writer stores,
the existing held ledger and the validated discovery and risk projections.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import timedelta
from decimal import Decimal

from daily_common import read_json
from workflow_evaluation import aware

URGENT = {"RISK_ALERT", "EXIT_REVIEW", "REDUCE_REVIEW"}
LOOKBACK_DAYS = 14
ERRORS = (OSError, ValueError, KeyError, TypeError, AttributeError, ArithmeticError)


def _numbers(fields, names):
    return tuple(Decimal(str(fields[k])) if fields.get(k) is not None else None for k in names)


def _judgment(kind, row):
    """Conservative evidence of a changed conclusion. Ignore free text and clocks."""
    if kind == "thesis":
        return (row["review_state"], row["financial_period_end"],
                tuple(row[k]["status"] for k in ("business_case", "per_share_economics", "valuation")))
    if kind == "model":
        return (row["financial_period_end"], _numbers(row["scenario_prices"], ("bear", "base", "bull")),
                _numbers(row["fact_values"], sorted(row["fact_values"])))
    draft = row.get("order_draft") or {}
    return (row["role"], row["action"], row["state"], row.get("setup_status"), row["proposed_change_shares"],
            draft.get("side"), draft.get("type"), _numbers(draft, ("limit_price", "stop_price")),
            _numbers(row.get("reviewed_allocation") or {}, ("target_position_pct", "maximum_entry_price",
                                                           "invalidation_price", "reassessment_price")))


def _history(kind, records, current):
    """Keep the first pending date until a substantive, resolved update."""
    open_dates, last, resolved, updates = {}, {}, {}, []
    for row in records:
        stamp = aware(row["recorded_at"] if kind == "plan" else row["reviewed_at"])
        if stamp > current:
            raise ValueError("later_version_in_historical_replay")
        due = aware(row["review_at"] if kind == "plan" else row["next_review_at"])
        ticker = row["ticker"]
        identity = row.get("plan_id", ticker)
        meaning = _judgment(kind, row)
        unresolved = (row.get("review_state") == "evidence_incomplete" or
                      row.get("setup_status") == "unverified" or row.get("state") == "proposed")
        changed = meaning != last.get(identity)
        last[identity] = meaning
        previous_due = open_dates.get(identity)
        completed = changed and not unresolved and previous_due is not None and previous_due <= stamp
        if changed and not unresolved:
            resolved[ticker] = stamp
            open_dates.pop(identity, None)
        if row.get("state") not in {"completed", "cancelled", "superseded"}:
            open_dates[identity] = min(due, open_dates.get(identity, due))
        if current - stamp <= timedelta(days=LOOKBACK_DAYS):
            updates.append(dict(writer=kind, ticker=ticker, version=row["version"], recorded_at=stamp.isoformat(),
                                completed_due_at=previous_due.isoformat() if completed else None,
                                hours_due_to_structured_change=_hours(stamp, previous_due) if completed else None,
                                record_hash=row.get("record_hash") or row["record_sha256"],
                                result="unresolved" if unresolved else
                                "changed_judgment" if changed else "no_structured_change"))
    return open_dates, resolved, updates


def _writers(root, current):
    import company_valuation
    import investment_plans
    import thesis_evidence
    from delivery_assessments import _priority_store

    dates, resolved, updates, errors = {}, {}, [], []
    for kind, path, validate in (
        ("plan", investment_plans.RELATIVE_PATH, lambda doc: investment_plans.validate_ledger(doc, root=root)),
        ("thesis", thesis_evidence.STORE_REL, thesis_evidence.validate_store),
        ("model", company_valuation.STORE_REL, company_valuation.validate_store),
    ):
        try:
            doc = read_json(root / path)
            validate(doc)
            dates[kind], resolved[kind], changes = _history(kind, doc["records"], current)
            updates.extend(changes)
        except ERRORS:
            errors.append(kind + "_writer_history_unverified")
    dates["held"] = {}
    try:
        for row in _priority_store(root, current)["records"]:
            for entry in row["entries"]:
                if "held_research" not in entry:
                    continue
                ticker = entry["ticker"]
                # Narrative-only priority refreshes cannot close investment work.
                if any(ticker in resolved.get(k, {}) and resolved[k][ticker] > aware(row["recorded_at"])
                       for k in ("model", "thesis")):
                    continue
                due = aware(row["next_review_at"])
                dates["held"][ticker] = min(due, dates["held"].get(ticker, due))
    except ERRORS:
        dates["held"] = {}
        errors.append("held_writer_history_unverified")
    return dates, sorted(updates, key=lambda r: r["recorded_at"]), errors


def _hours(current, stamp):
    return round(max(0, (current - stamp).total_seconds() / 3600), 2) if stamp else None


def _handoff(decision, request):
    """Keep the verified quote separate from issuer review and portfolio gates."""
    ticker = request["ticker"]
    reopened = request["reason"] == "issuer_reassessment_required"
    if reopened and not request.get("market_session"):
        return "Reassess issuer evidence before requesting a price again.", [request["reason"], *request["research_blockers"]]
    if request["status"] != "priced" and not reopened:
        reason = request["reason"]
        task = ("Pricing deferred because the refresh limit was reached. Recheck capacity and source validity."
                if reason == "request_capacity_deferred" else
                f"Pricing {request['status']}. Check {reason.replace('_', ' ')}.")
        return task, [reason]
    capital = decision.get("capital_decision", {})
    case = capital.get("portfolio_comparison", {}).get("investment_cases", {}).get(ticker, {})
    outcome = next((r for r in capital.get("decisions", []) if r["ticker"] == ticker), {})
    gaps = list(dict.fromkeys([*case.get("blockers", []), *outcome.get("blockers", [])]))
    if not case:
        gaps.append("investment_case_unavailable")
    if not outcome:
        gaps.append("capital_decision_unavailable")
    task = [f"Verified close on {request['market_session']}.",
            "Investment case " + case.get("judgment", "unavailable").replace("_", " ") + "."]
    if reopened:
        task.append("Reassess changed or unverified issuer evidence before renewing the request.")
        gaps = list(dict.fromkeys([request["reason"], *request["research_blockers"], *gaps]))
    if "current_issuer_scan_missing" in gaps:
        task.append("Complete the issuer scan.")
    if "company_review_not_recorded" in gaps:
        task.append("Record a company review.")
    if "current_source_bound_model_required" in gaps:
        task.append("Verify a current valuation model against its sources.")
    if len(task) == 2 and gaps:
        task.append("Check " + gaps[0].split(":")[0].replace("_", " ") + ".")
    if outcome:
        task.append("Capital decision " + outcome["decision"].lower().replace("_", " ") + ".")
    return " ".join(task), gaps


def _queue(decision, current, dates, admissions):
    rows = []
    notes = {r["ticker"]: r for r in decision.get("held_research_followthrough", {}).get("rows", [])}
    held = {r["ticker"]: r for r in decision.get("held_position_risk", {}).get("holdings", [])}
    for ticker, risk in held.items():
        note = notes.get(ticker, {})
        due = {}
        for kind in ("plan", "held", "thesis", "model"):
            key = risk.get("plan_id") if kind == "plan" else ticker
            clock = dates.get(kind, {}).get(key)
            published = {"plan": risk.get("plan_review_at"), "held": note.get("next_review_at")}.get(kind)
            if published:
                clock = min(clock or aware(published), aware(published))
            if clock and clock <= current:
                due[kind] = clock
        state = risk.get("state", "UNVERIFIED")
        if not due and state == "REVIEWED_HOLD" and note.get("status", "reviewed") == "reviewed":
            continue
        first = min(due.values(), default=None)
        task = ("Reassess the triggered condition and the permitted risk response." if state in URGENT else
                "Reconcile the plan with the recorded inventory and reassess the original purpose."
                if risk.get("plan_state") == "position_changed_pending_verification" else
                "Check issuer evidence, valuation and counterevidence against the held case." if note else
                "Reassess the allocation and the recorded plan.")
        rows.append(dict(ticker=ticker, category="held", status=state, urgent=state in URGENT,
                         task=task, checkpoints={k: v.isoformat() for k, v in due.items()},
                         first_due_at=first.isoformat() if first else None, overdue_hours=_hours(current, first),
                         blockers=sorted(set(risk.get("capital_blockers", []) + risk.get("dependencies", [])))))
    queue = decision.get("research_opportunities", {}).get("priority_queue", [])
    first_seen = {r["ticker"]: r.get("first_seen_at") for r in queue}
    handoffs = {r["ticker"] for r in decision.get("research_opportunities", {}).get("decision_candidates", [])
                if r["state"] == "eligibility_review"}
    for request in admissions:
        ticker = request["ticker"]
        if ticker in held:
            continue
        stamp = request.get("first_seen_at") or first_seen.get(ticker)
        pricing_requested = ticker in handoffs or bool(request.get("requested_at"))
        if pricing_requested:
            task, blockers = _handoff(decision, request)
        else:
            gaps = request["research_blockers"]
            task = "Review " + ", ".join(g.replace("_", " ") for g in gaps or [request["reason"]]) + "."
            blockers = [request["reason"], *gaps]
        rows.append(dict(ticker=ticker, category="outsider", status=request["status"], urgent=False,
                         task=task, blockers=blockers, first_due_at=None, overdue_hours=None, first_seen_at=stamp,
                         queue_age_hours=_hours(current, aware(stamp)) if stamp else None,
                         pricing_requested=pricing_requested))
    return sorted(rows, key=lambda r: (not r["urgent"], -(r["overdue_hours"] or r.get("queue_age_hours") or 0),
                                       r["ticker"]))


def select(tasks, *, limit=2, recently_checked=()):
    """Urgent risks preempt ordinary work. Reserve a slot for independent work."""
    urgent = [t for t in tasks if t["urgent"]]
    other = sorted((t for t in tasks if not t["urgent"]),
                   key=lambda t: (t["ticker"] in recently_checked, t["status"] == "rejected"))
    chosen = urgent[:limit]
    if len(chosen) < limit and other:
        chosen.append(other.pop(0))
    if len(chosen) < limit and other:
        chosen.append(next((t for t in other if t["category"] != chosen[0]["category"]), other[0]))
    return chosen


def build(decision, *, root, current):
    from candidate_pricing import view

    admissions = view(decision, root, current)
    dates, updates, errors = _writers(root, current)
    tasks = _queue(decision, current, dates, admissions)
    suggested = select(tasks)
    held = {r["ticker"] for r in decision.get("held_position_risk", {}).get("holdings", [])}
    from run_full_universe_market_data import APPROVED_CANDIDATE_TICKERS
    for row in updates:
        row["category"] = ("held" if row["ticker"] in held else
                           "seed" if row["ticker"] in APPROVED_CANDIDATE_TICKERS else "outsider")
    counts = defaultdict(Counter)
    for row in updates:
        counts[row["category"]][row["result"]] += 1
    backlog = decision.get("research_backlog", {})
    return dict(schema_version="equity_research_progress_v1", as_of=current.isoformat(),
                candidate_admissions=admissions, analyst_tasks=tasks, suggested_next=suggested,
                outside_suggested_queue=[dict(ticker=t["ticker"], category=t["category"],
                                             reason="outside_current_priority_cut") for t in tasks if t not in suggested],
                lookback_calendar_days=LOOKBACK_DAYS, writer_history_errors=errors, writer_updates=updates,
                writer_counts_by_current_membership={k: dict(v) for k, v in counts.items()},
                queue_counts=dict(Counter(t["category"] for t in tasks)),
                objective_last_run={k: backlog.get(k) for k in ("objective_dossiers_completed",
                                     "financial_fields_completed", "canonical_numeric_updates")},
                interpretation="Structured changes to accepted versions are separate from priority notes, objective "
                "work and review deadlines. Current approval and publication require their own checks.",
                automatic_action_allowed=False, capital_authority=False)
