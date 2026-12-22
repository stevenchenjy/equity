"""Owner-facing facts derived from a single publication. No order or funding authority."""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal, InvalidOperation
import hashlib
import json
import re

from daily_common import ET
from opportunity_contract import inside

# Flag presentation issues. Never try to repair or rescale financial numbers.
_JOINED = re.compile(
    r"\b(?:[A-Za-z]{4,}|FCF|SBC|at|to|of|by|in|on|as|or)(?=\d)"
    r"|\d(?=[a-z]{3,}\b|[BMT]SBC\b)"
    # A change of case alone is normal in issuer names. Match fused date
    # fragments such as ExistingOctober-quarter without a brand allowlist.
    r"|(?-i:[a-z](?:January|February|March|April|May|June|July|August|September|October|November|December)\b)"
    r"|\b(?:asset|system|customer|recovery|price|share|owner|cash|risk|entry|position|annual|actual)"
    r"(?:cash|funding|economics|terms|limits?|review|assumptions?|issuance|growth|ownership|orders?)\b"
    r"|\b(?:the|an|a)\d+\b", re.I)
_MARKDOWN = re.compile(r"(?:^|\n)\s*(?:#{1,6}\s|[-*+]\s|>\s)|\*\*|__|[*`]|\[[^\]]+\]\(")
SCHEMA = "equity_decision_summary_v2"
_OPEN = {"open", "pending", "partial_fill", "partially_filled"}
_TASKS = {"review_cancellation", "verify_order_status"}


def presentation_issue(text):
    if not isinstance(text, str) or not text.strip():
        return "missing_explanation"
    if _MARKDOWN.search(text):
        return "bare_markdown"
    if _JOINED.search(text):
        return "joined_tokens"
    return ""


def validate_priority_entry(entry, orders):
    for key in ("reason", "next_step"):
        issue = presentation_issue(entry.get(key))
        if issue:
            raise ValueError("priority_" + key + "_" + issue)
    if entry.get("judgment", "routine") not in {
            "routine", "incomplete", "retain", "economics_failed", "risk_review", "replacement_review"}:
        raise ValueError("priority_judgment_invalid")
    tasks = entry.get("order_tasks", [])
    if not isinstance(tasks, list):
        raise ValueError("priority_order_tasks_invalid")
    if re.search(r"\b(?:owner|you|manually)\b.{0,50}\bcancel", entry["next_step"], re.I) and not tasks:
        raise ValueError("priority_structured_order_task_required")
    for task in tasks:
        if (not isinstance(task, dict) or set(task) != {"order_id", "kind"}
                or not task["order_id"] or task["kind"] not in _TASKS
                or len([o for o in orders if o.get("order_id") == task["order_id"]
                        and o.get("ticker") == entry["ticker"] and o.get("status") in _OPEN]) != 1):
            raise ValueError("priority_order_task_identity_invalid")


def _priorities(decision):
    review = decision.get("analyst_priority_review") or {}
    return review.get("entries", []) if review.get("status") == "current" else []


def _legacy_reviews(entries, orders, root):
    """Read the earlier typed risk attachment. Never infer cancellation from free text."""
    if root is None:
        return {}
    matches = {}
    sources = {src["sha256"]: src for entry in entries for src in entry.get("sources", [])
               if src.get("original_locator", "").endswith("/three-open-buy-risk-review.local.json")}
    for digest, src in sources.items():
        try:
            raw = inside(root, src["path"]).read_bytes()
            if hashlib.sha256(raw).hexdigest() != digest:
                continue
            data = json.loads(raw)
            if data.get("schema_version") != "private_read_only_three_pending_buy_review_v1":
                continue
            account = data["account_observation"]
            observed = account["orders_observed_at_et"]
            for item in account["open_buy_orders"]:
                ticker = item["ticker"]
                requests = [r for r in data["recommendations"] if r["ticker"] == ticker
                            and r["pending_buy_action"].startswith("Owner manually request cancellation of the remaining unfilled portion")]
                hits = [o for o in orders if o.get("ticker") == ticker and o.get("side") == "buy"
                        and o.get("time_in_force") == item["time_in_force"]
                        and o.get("session_date") == observed[:10]
                        and o.get("submitted_at", "") <= observed
                        and Decimal(str(o["remaining_quantity"])) == Decimal(item["shares"])
                        and Decimal(str(o["limit_price"])) == Decimal(item["limit_usd"])]
                if len(requests) == len(hits) == 1:
                    matches[hits[0]["order_id"]] = (observed, requests[0].get("reason", ""))
        except (OSError, KeyError, TypeError, ValueError, InvalidOperation):
            continue  # Keep the order-status task when the earlier request cannot be proved.
    return matches


def _user_tasks(decision, root):
    from delivery_followthrough import continuation_requires_reconciliation
    review = decision.get("tactical_review", {}).get("open_orders") or {}
    closed = {(x["ticker"], x["order_id"], "sell") for x in
              decision.get("held_research_followthrough", {}).get("owner_cancelled_sell_orders", [])}
    orders = [o for o in review.get("orders", []) if o.get("status") in _OPEN
              and (o["ticker"], o.get("order_id"), o["side"]) not in closed]
    priority = decision.get("analyst_priority_review", {})
    priorities = (priority.get("entries", []) if priority.get("order_review_basis") == "verified_policy_only_migration"
                  and priority.get("status") == "inputs_changed" else _priorities(decision))
    requested = {t["order_id"]: t["kind"] for e in priorities for t in e.get("order_tasks", [])}
    legacy = _legacy_reviews(priorities, orders, root)
    tasks = []
    for order in orders:
        key = order.get("order_id")
        status = order.get("review_status", order["status"])
        kind = requested.get(key, "review_cancellation" if key in legacy else "verify_order_status")
        if status == "expired_pending_verification":
            kind = "verify_order_status"
        tasks.append(dict(id=key, ticker=order["ticker"], order_id=key, side=order["side"],
            kind=kind, status=status, as_of=legacy.get(key, (None,))[0] or order.get("submitted_at") or review.get("as_of"),
            review_reason=legacy[key][1] if key in legacy and priority.get("status") == "current" else "",
            remaining=order.get("remaining_quantity"), limit=order.get("limit_price"),
            prerequisites=["Verify any partial fills and the remaining quantity in Chase.",
                           "Confirm terminal status before replacement or reuse of funds."]))
    household = decision.get("household_planning") or {}
    blockers = decision.get("capital_decision", {}).get("global_blockers", [])
    if decision.get("account_conflicts") or "household_chase_ledger_requires_reconciliation" in blockers:
        tasks.append(dict(id="account", kind="reconcile_accounts", order_id=None, ticker="Chase",
            as_of=household.get("chase_observation_at") or decision.get("account", {}).get("last_updated"),
            status="records_differ", prerequisites=["Match dated balances, orders, settlements and holdings to the ledger before sizing."]))
    follow = (decision.get("capital_decision", {}).get("portfolio_comparison") or {}).get("follow_up") or {}
    if {"post_sale_settled_execution_funds_and_inventory_required", "no_verified_settled_execution_funds"}.intersection(
            follow.get("blockers", [])):
        sale = follow["proposal"]["incumbent"]
        tasks.append(dict(id="settlement/" + sale, kind="verify_settlement", ticker=sale, order_id=None,
            as_of=decision.get("account", {}).get("last_updated"), status=follow["sale_status"],
            prerequisites=["Confirm the complete order inventory, remaining shares and settled cash after the sale."]))
    prior = decision.get("delivery_followthrough") or {}
    if continuation_requires_reconciliation(prior):
        for action in prior.get("actions") or [{}]:
            ticker = action.get("ticker", "Earlier draft")
            tasks.append(dict(id="execution/" + ticker, kind="reconcile_execution", ticker=ticker,
                order_id=action.get("order_id"), side=action.get("side"), quantity=action.get("quantity"),
                as_of=prior.get("prior_sent_at"), status=prior["status"],
                prerequisites=["Check submission, fills and remaining shares before any new draft."]))
    return sorted(tasks, key=lambda t: str(t["id"]))


def _holdings(decision):
    return (decision.get("held_position_risk") or {}).get("holdings", [])


def _signals(decision, tasks):
    """A change of prose, publication time or source digest is not a new incident."""
    comparison = decision.get("capital_decision", {}).get("portfolio_comparison") or {}
    follow = comparison.get("follow_up") or {}
    risk = {}
    for row in _holdings(decision):
        observed = [x for x in row.get("conditions", []) if x.get("crossed_at_observation")]
        observed.extend(row.get("intraday_conditions", []))
        risk[row["ticker"]] = [row["state"], row.get("recorded_shares"),
            sorted([[x.get("kind"), x.get("reference"), x.get("direction")] for x in observed], key=str)]
    if decision.get("held_position_risk", {}).get("inventory_available") is False:
        risk["Inventory"] = ["UNVERIFIED", None, []]
    events = {row["ticker"]: [event["event_id"], event["assumption"], event["materiality"]]
              for row in _priorities(decision) if (event := row.get("material_event"))
              and event["materiality"] in {"material", "critical"}}
    return {
        **({"material_events": events} if events else {}),
        "priority": {e["ticker"]: e.get("judgment", "routine") for e in _priorities(decision)},
        "risk": risk,
        "tasks": {t["id"]: [t.get(k) for k in ("kind", "status", "ticker", "side", "remaining", "limit", "quantity")]
                  for t in tasks},
        "portfolio": [comparison.get("portfolio_preference", "incomplete"),
            [follow.get("proposal", {}).get(k) for k in ("incumbent", "challenger")],
            [follow.get(k) for k in ("sale_status", "actual_sale_shares", "remaining_incumbent_shares", "funded_draft_shares")],
            sorted([[p.get(k) for k in ("incumbent", "challenger", "status", "sale_shares", "conditional_shares")]
                    for p in comparison.get("proposals", [])], key=str)],
    }


def signals(decision, root=None):
    if "decision_summary" in decision:
        return decision["decision_summary"]["signals"]
    return _signals(decision, _user_tasks(decision, root))


def material_changes(before, after, *, root=None):
    """Pure replay. Sending separately requires verified receipts and current publication."""
    from delivery_assessments import _actions
    old, new = signals(before, root), signals(after, root)
    changed = lambda name: sorted(k for k, v in new[name].items() if old[name].get(k) != v)
    basis = after.get("analyst_priority_review", {}).get("change_basis")
    priority = [k for k in changed("priority") if basis != "unchanged_review" and
                (new["priority"][k] != "routine" or basis in {"risk_reassessment", "source_bound_event_change"})]
    if basis != "unchanged_review":
        priority = sorted(set(priority) | {ticker for ticker, event in new.get("material_events", {}).items()
                          if old.get("material_events", {}).get(ticker) != event})
    prior = {r["ticker"]: r for r in _actions(before)}
    current = {r["ticker"]: r for r in _actions(after)}
    result = dict(changed_priority_tickers=priority, changed_risk_tickers=changed("risk"),
        changed_task_ids=changed("tasks"), portfolio_changed=old["portfolio"] != new["portfolio"],
        changed_action_tickers=sorted(k for k, v in current.items() if prior.get(k) != v),
        removed_action_tickers=sorted(set(prior) - set(current)))
    return {**result, "material": any(result.values())}


def build_summary(decision, prior_decision=None, *, root=None):
    contract = decision.get("capital_decision") or {}
    comparison = contract.get("portfolio_comparison") or {}
    tasks = _user_tasks(decision, root)
    research = decision.get("research_progress") or {}
    fallback = [dict(ticker=r["ticker"], task="Review the holding and its invalidation conditions.",
                     first_due_at=r.get("review_due_by"), status=r["state"]) for r in _holdings(decision)
                if r["state"] != "REVIEWED_HOLD"]
    explanation_issues = {}
    for row in [*_priorities(decision), *decision.get("held_research_followthrough", {}).get("rows", [])]:
        for field in ("reason", "next_step", "valuation_input", "falsifier"):
            if field in row and (fault := presentation_issue(row[field])):
                explanation_issues.setdefault(row["ticker"], {})[field] = fault
    summary = dict(schema_version=SCHEMA,
        investment_judgment={ticker: case["judgment"] for ticker, case in comparison.get("investment_cases", {}).items()},
        capital_outcomes={r["ticker"]: r.get("decision") for r in contract.get("decisions", [])},
        holding_states={r["ticker"]: r["state"] for r in _holdings(decision)},
        portfolio_preference=comparison.get("portfolio_preference", "incomplete"),
        execution_readiness=comparison.get("execution_readiness", "conditional_draft" if
            any(r.get("order_draft") for r in contract.get("decisions", [])) else "no_verified_draft"),
        blocking_reasons={"global": contract.get("global_blockers", []), "comparison": comparison.get("blockers", []),
            "by_ticker": {r["ticker"]: r["blockers"] for r in contract.get("decisions", []) if r.get("blockers")}},
        user_tasks=tasks, analyst_tasks=research.get("analyst_tasks") or fallback,
        presentation_issues=explanation_issues, signals=_signals(decision, tasks))
    summary["material_changes"] = (material_changes(prior_decision, {**decision, "decision_summary": summary}, root=root)
                                   if prior_decision else {"material": False, "baseline": "absent"})
    return summary


def validate_summary(decision, root):
    expected = build_summary(decision, root=root)
    # Prior generation changes are diagnostic. Delivery recomputes its own delta
    # against the last verified, archived substantive receipt.
    if any(decision["decision_summary"].get(k) != v for k, v in expected.items() if k != "material_changes"):
        raise ValueError("decision_summary_changed_recompose_required")


def _date(value):
    if not value:
        return "date unavailable"
    return datetime.fromisoformat(value).astimezone(ET).strftime("%b %d, %H:%M %Z")


def _task_line(task):
    stamp = _date(task.get("as_of"))
    if task["kind"] == "reconcile_accounts":
        return f"Chase records differ ({stamp}). " + task["prerequisites"][0]
    if task["kind"] in {"reconcile_execution", "verify_settlement"}:
        return f"{task['ticker']} · {stamp}. " + task["prerequisites"][0]
    price = f" at ${Decimal(str(task['limit'])):,.2f}" if task.get("limit") is not None else ""
    label = "Review cancellation" if task["kind"] == "review_cancellation" else "Verify status"
    status = ("terminal status unknown" if task["status"] == "expired_pending_verification"
              else task["status"].replace("_", " "))
    remaining = "unknown" if task["remaining"] is None else task["remaining"]
    ticket = str(task["order_id"] or "unknown")[-8:]
    return (f"{label} · {task['ticker']} {task['side']}{price} · ticket …{ticket}. "
            f"{stamp}, {status}, {remaining} remaining on record.")


def _selected_tasks(decision, changes):
    return [t for t in decision["decision_summary"]["user_tasks"]
            if changes is None or t["id"] in changes["changed_task_ids"]]


def summary_subject(decision, changes=None):
    from attention_email import direct_action
    titles = []
    modern = decision["decision_summary"].get("schema_version") == SCHEMA
    if modern:
        from holding_review_email import summary_reviews, names as tickers
        groups = summary_reviews(decision, changes)
        for category, label in (("risk", "Risk alert"), ("verify", "Verification needed"), ("routine", "Routine review")):
            if groups[category]:
                titles.append(label + " · " + tickers(groups[category]))
    tasks = _selected_tasks(decision, changes)
    if tasks:
        cancel = any(t["kind"] == "review_cancellation" for t in tasks)
        names = sorted({t["ticker"] for t in tasks if not cancel or t["kind"] == "review_cancellation"})
        titles.append(("Cancellation review" if cancel else "Account checks") + " · " + ", ".join(names))
    if changes is not None:
        for field, label in (("changed_risk_tickers", "risk changed"), ("changed_priority_tickers", "research priority"),
                             ("removed_action_tickers", "earlier draft withdrawn")):
            changed = changes[field]
            if modern and field == "changed_risk_tickers":
                shown = {r["ticker"] for group in groups.values() for r, _ in group}
                changed = [ticker for ticker in changed if ticker not in shown]
                label = "holding update"
            if changed:
                titles.append(", ".join(changed) + " " + label)
        if changes["portfolio_changed"]:
            titles.append("Portfolio review · " + decision["decision_summary"]["portfolio_preference"].replace("_", " "))
    for row in decision.get("capital_decision", {}).get("decisions", []):
        if row.get("order_draft") and (changes is None or row["ticker"] in changes["changed_action_tickers"]):
            titles.append(direct_action(decision, row)[0])
    if titles:
        return " | ".join(titles)
    if modern and decision["decision_summary"]["portfolio_preference"] == "incomplete":
        return "No new trade · Research incomplete"
    return "No new trade · " + decision["decision_summary"]["portfolio_preference"].replace("_", " ")


def _holding_lines(row, *, modern=False):
    qty = row.get("recorded_shares")
    position = (f"{qty:g} recorded " + ("share" if qty == 1 else "shares")) if qty is not None else "quantity unverified"
    quote = row.get("quote")
    mark = f"${quote['price']:,.2f} on {quote['session']}" if quote else "price unavailable"
    reason = {
        "UNVERIFIED": "Verify position and risk inputs.",
        "REVIEW_REQUIRED": "Reassess the current case.",
        "PLAN_EXPIRED": "Earlier terms have lapsed.",
        "REDUCE_REVIEW": "Assess a smaller position.",
        "EXIT_REVIEW": "Reassess the case for exiting.",
        "RISK_ALERT": "Review the breached condition promptly.",
        "REVIEWED_HOLD": "Current review supports retaining the position.",
    }[row["state"]]
    if row["state"] == "REVIEWED_HOLD" and not presentation_issue(row.get("rationale")):
        reason = row["rationale"]
    label = row["state"].replace("_", " ")
    if modern and row["state"] == "RISK_ALERT":
        # Only the separate condition cards identify verified crossings.
        label = "REVIEW REQUIRED"
        reason = "Recheck the current plan and latest observation before acting."
    elif modern and row["state"] == "REVIEW_REQUIRED":
        label, reason = "Analyst review", ""
    if row.get("plan_state") == "unrecorded":
        reason = "A current plan is missing."
    if "fundamental_weakening_requires_review" in row.get("capital_blockers", []):
        reason = (reason + " Recheck weakening fundamentals.").strip()
    lines = [f"{row['ticker']} — {label} · {position} · {mark}. {reason}".rstrip()]
    for item in ([] if modern else row.get("conditions", [])):
        if item.get("crossed_at_observation"):
            lines.append(f"{item['kind'].replace('_', ' ')} crossed at the observation. Reference ${item['reference']:,.2f}.")
    for item in row.get("intraday_conditions", []):
        condition = item.get("condition") or item.get("message")
        lines.append(condition if not presentation_issue(condition) else "An intraday condition requires reassessment.")
    return lines


def _capital_lines(decision):
    comparison = decision.get("capital_decision", {}).get("portfolio_comparison", {})
    summary = decision["decision_summary"]
    preference = summary["portfolio_preference"]
    lead = comparison.get("summary") or {
        "retain": "The reviewed alternatives do not justify replacing the holding.",
        "conditional_replacement": "Replacement is preferred only if funding, exposure and fresh evidence checks pass.",
        "incomplete": "The evidence is incomplete. No supported replacement has been established.",
        "cash_or_core": "The comparison favors available cash or the Index Core.",
        "add_review": "The evidence supports reviewing an addition.",
    }.get(preference, "The portfolio comparison requires review.")
    from portfolio_comparison import review_lines
    lines = [lead, *review_lines(comparison)]
    if comparison.get("research_comparisons"):
        from paired_research import lines as paired_lines
        lines.extend(paired_lines(pair) for pair in comparison["research_comparisons"])
    failed = [ticker for ticker, result in summary["investment_judgment"].items() if result == "economics_or_thesis_fail"]
    if failed:
        lines.append("The economics or thesis failed review for " + ", ".join(sorted(failed)) + ".")
    if preference == "conditional_replacement":
        lines.append("Scenario probabilities are unknown. Actual sale confirmation and a fresh funding review are required.")
    closest = decision.get("capital_deployment_escalation", {}).get("closest_candidate") or {}
    if closest.get("ticker") and closest.get("blockers") and preference == "incomplete":
        code = closest["blockers"][0]
        if code == "entry":
            detail = (" Entry and reward-to-risk checks failed." if "reward_to_risk" in closest["blockers"]
                      else " The entry criteria are not met.")
            lines.append(f"{closest['ticker']} does not qualify.{detail}")
        elif code == "expired_pending_verification":
            lines.append(f"{closest['ticker']} needs a fresh plan because the prior terms expired.")
        else:
            lines.append(f"{closest['ticker']} remains blocked by {code.replace('_', ' ')}.")
    checks = [x for x in summary["blocking_reasons"]["global"] if x != "household_chase_ledger_requires_reconciliation"]
    if checks:
        lines.append("Open checks · " + ", ".join(x.replace("_", " ") for x in checks) + ".")
    return lines


def _priority_lines(decision, changes):
    summary = decision["decision_summary"]
    holdings = {r["ticker"]: r for r in _holdings(decision)}
    lines, fallback = [], []
    for row in _priorities(decision):
        ticker = row["ticker"]
        if changes is not None and ticker not in changes["changed_priority_tickers"]:
            continue
        event = summary["signals"].get("material_events", {}).get(ticker)
        if event:
            lines.append(f"{ticker} · {event[2].capitalize()} development affecting {event[1].replace('_', ' ')}.")
        if ticker in summary["presentation_issues"] or len((row["reason"] + " " + row["next_step"]).split()) > 65:
            if changes is not None and ticker in holdings and ticker not in changes["changed_risk_tickers"]:
                lines.extend(_holding_lines(holdings[ticker]))
            # A valid countercase survives even when another paragraph fails.
            note = row.get("held_research", {}).get("falsifier")
            if not presentation_issue(note) and len(note.split()) <= 45:
                lines.append(ticker + " · " + note)
            else:
                reason = next((t.get("review_reason") for t in summary["user_tasks"]
                               if t["ticker"] == ticker and t.get("review_reason")), "")
                # Quote only complete sentences from the matching retained review.
                sentences = re.split(r"(?<=[.!?])\s+", reason)
                brief = " ".join(sentences[:2])
                if len(brief.split()) > 36:
                    brief = sentences[0]
                if not presentation_issue(brief) and len(brief.split()) <= 36:
                    lines.append(ticker + " · " + brief)
                else:
                    fallback.append(ticker)
            continue
        lines.extend([f"{ticker} — {row['reason']}", row["next_step"]])
    if fallback:
        lines.append("Further analysis is pending for " + ", ".join(fallback) +
                     ". Unclear source wording was omitted. See the full notes in the local report.")
    return lines


def render_summary(decision, changes=None):
    from attention_email import section, direct_action
    from capital_presentation import optional_rotation_cards
    from email_brief import _render_cards
    from equity_naming import subject_prefix
    from market_evidence_clock import close_stamp
    summary = decision["decision_summary"]
    capital = decision.get("capital_decision") or {}
    sections = []
    title = summary_subject(decision, changes)
    # Keep v1 rendering byte-identical for historical delivery and duplicate checks.
    modern = summary.get("schema_version") == SCHEMA
    reviewed = set()
    if modern:
        from holding_review_email import summary_reviews, review_cards, names
        groups = summary_reviews(decision, changes)
        reviewed = {row["ticker"] for group in groups.values() for row, _ in group}
    tasks = _selected_tasks(decision, changes)
    task_card = None
    if tasks:
        lines = [_task_line(t) for t in tasks]
        if any(t["kind"] in _TASKS for t in tasks):
            lines.append("Check each ticket in Chase for partial fills and remaining shares. Confirm the outcome before replacing an order or reusing funds.")
        task_card = section("Your checks", lines, group="action", kind="inactive")
    for row in capital.get("decisions", []):
        if row.get("order_draft") and (changes is None or row["ticker"] in changes["changed_action_tickers"]):
            label, lines = direct_action(decision, row)
            sections.append(section(label, lines, group="action", kind=row["order_draft"]["side"]))
    if changes is not None:
        for ticker in changes["removed_action_tickers"]:
            sections.append(section(ticker + " — earlier draft withdrawn",
                ["Do not repeat the prior quantity. Reconcile any existing orders and fills."], group="action"))
    else:
        sections.extend(optional_rotation_cards(decision))
        if not sections:
            outcome = ["Zero new shares for purchase or sale. No current order price qualifies."]
            if task_card:
                task_card["body"] = outcome[0] + "\n" + task_card["body"]
            else:
                if modern:
                    if groups["risk"]:
                        outcome.append("Review the flagged threshold now for " + names(groups["risk"]) + ".")
                    elif groups["verify"] or decision.get("held_position_risk", {}).get("inventory_available") is False:
                        outcome.append("Check the unresolved holding records below before making a decision.")
                    elif any(row.get("state") in {"RISK_ALERT", "EXIT_REVIEW", "REDUCE_REVIEW", "UNVERIFIED", "PLAN_EXPIRED"}
                             for row in _holdings(decision)):
                        outcome.append("Review the flagged holdings and check current orders before acting.")
                    else:
                        outcome.append("No trade is requested. Report any changes to shares or open orders. "
                                       "The analyst handles the remaining research.")
                sections.append(section("No new trade", outcome, group="action", kind="inactive"))
    if task_card:
        sections.append(task_card)
    if modern:
        sections.extend(review_cards(groups))
    risk_lines = []
    if decision.get("held_position_risk", {}).get("inventory_available") is False:
        if changes is None or "Inventory" in changes["changed_risk_tickers"]:
            risk_lines.append("Verify the share count and open orders with your broker. Inventory is unconfirmed."
                              if modern else "UNVERIFIED inventory. Current holding quantities and risk could not be confirmed.")
    for row in _holdings(decision):
        if row["ticker"] not in reviewed and (changes is None or row["ticker"] in changes["changed_risk_tickers"]):
            risk_lines.extend(_holding_lines(row, modern=modern))
    if risk_lines:
        risk = decision.get("intraday_portfolio_risk", {})
        if risk.get("status") == "current" and risk.get("expires_at"):
            risk_lines.append(f"Intraday observations apply through {_date(risk['expires_at'])}.")
        risk_lines.append("Broker protection is unverified. A review state creates no order.")
        sections.append(section("Holding reviews", risk_lines, group="attention"))
    if changes is None or changes["portfolio_changed"]:
        lines = _capital_lines(decision)
        if changes is None:
            policy = decision.get("effective_policy", {}).get("summary")
            floor = decision.get("allocation_policy", {}).get("core_minimum_pct")
            lines.append(policy or (f"Combined SPY and QQQM minimum {float(floor):g}%." if floor is not None
                                    else "Index Core policy unverified."))
            if capital.get("planning_cash") is not None:
                lines.append(f"Recorded planning cash ${Decimal(str(capital['planning_cash'])):,.2f}. Available funds require verification.")
            household = decision.get("household_planning") or {}
            if household.get("status") == "observed":
                lines.append(f"Household snapshot {_date(household['observed_at'])} · "
                    f"${Decimal(household['household_total_usd']):,.2f} including outside assets. "
                    f"SPY and QQQM ${Decimal(household['core_value_usd']):,.2f}. Only Chase funds can support Chase orders.")
        sections.append(section("New capital opportunities", lines, group="attention"))
    priority = _priority_lines(decision, changes)
    if changes is None and decision.get("analyst_priority_review", {}).get("order_review_basis") == "verified_policy_only_migration":
        priority.append("The policy changed. The earlier ticket checks still apply, but the investment case needs fresh review.")
    # A verified market handoff must remain visible even behind urgent holding work.
    # It does not generate a separate alert or change any investment authority.
    if changes is None:
        handoffs = [r for r in summary["analyst_tasks"] if r.get("pricing_requested")]
        if handoffs:
            lines = [f"{r['ticker']} · {r['task']}" for r in handoffs if r["status"] == "priced"]
            pending = {}
            for row in handoffs:
                if row["status"] != "priced":
                    pending.setdefault(row["task"], []).append(row["ticker"])
            lines.extend(", ".join(names) + " · " + task for task, names in pending.items())
            sections.append(section("Research candidates", lines, group="attention"))
    if changes is None and summary["analyst_tasks"] and not summary["analyst_tasks"][0].get("pricing_requested"):
        row = summary["analyst_tasks"][0]
        task = row.get("task")
        if not presentation_issue(task):
            due = row.get("first_due_at")
            priority.append(f"{row['ticker']} · {task}" + (f" Original checkpoint {_date(due)}." if due else ""))
    if priority:
        sections.append(section("Analyst review", priority, group="attention"))
    if changes is not None:
        unchanged = sorted(set(summary["signals"]["priority"]) - set(changes["changed_priority_tickers"]))
        if unchanged:
            earlier = [", ".join(unchanged) + " remain under review. This update does not renew earlier drafts."]
            unchanged_tasks = {t["ticker"] for t in summary["user_tasks"] if t["ticker"] in unchanged
                               and t["kind"] == "review_cancellation" and t["id"] not in changes["changed_task_ids"]}
            if unchanged_tasks:
                earlier.append("Cancellation reviews remain open for " + ", ".join(sorted(unchanged_tasks)) + ".")
            sections.append(section("Unchanged priorities", earlier, group="attention"))
    stamp = "Prepared " + _date(decision["generated_at"]) + ". " + close_stamp(decision)
    footer = "Manual review only. No fill or cancellation is assumed. Local detail in 04_research/company_research/daily_decision.md."
    if changes and re.fullmatch(r"[a-f0-9]{64}", changes.get("prior_text_sha256", "")):
        footer += " Earlier review in 07_automation/email_delivery/sent_decisions.local/" + changes["prior_text_sha256"] + ".txt"
    if modern and reviewed:
        footer = "Review notices create no order. Verify broker protection separately. " + footer
    subject, plain, document = _render_cards(subject_prefix() + " " + title, sections, title=title, stamp=stamp, footer=footer)
    if changes is not None and unchanged:
        document = document.replace(">Unchanged priorities</h2>", ' id="prior-review">Unchanged priorities</h2>')
        from html import escape
        document = document.replace("</h1>", '</h1><a href="#prior-review">Earlier context for ' +
            escape(", ".join(unchanged)) + '</a>', 1)
    return subject, plain, document


def summary_markdown(decision):
    summary = decision["decision_summary"]
    lines = ["", "## Portfolio review", "", *_capital_lines(decision), "", "### Account checks", ""]
    for task in summary["user_tasks"]:
        lines.append("- " + _task_line(task) + " " + " ".join(task["prerequisites"]))
        if task.get("order_id"):
            lines.append("  Ticket `" + task["order_id"] + "`")
    lines += ["", "### Holding reviews", ""]
    for row in _holdings(decision):
        lines.extend("- " + line for line in _holding_lines(row))
    lines += ["", "### Analyst checkpoints", ""]
    for row in summary["analyst_tasks"]:
        clock = row.get("first_due_at") or "deadline unavailable"
        if row.get("queue_age_hours") is not None:
            clock = f"queued for {row['queue_age_hours']:g} hours"
        lines.append(f"- {row.get('ticker', 'Portfolio')} · {row.get('task')} · {clock}")
        if row.get("pricing_requested") and row["blockers"]:
            lines.append("  Open checks · " + ", ".join(f"`{code}`" for code in row["blockers"]))
    lines += ["", "### Original research evidence", "", "Verbatim analyst inputs, including any text flagged for editing.", ""]
    for row in [*_priorities(decision), *decision.get("held_research_followthrough", {}).get("rows", [])]:
        lines.append("#### " + row["ticker"])
        for field in ("reason", "next_step", "reviewed_at", "valuation_input", "falsifier", "next_review_at"):
            if row.get(field):
                lines.extend(["", field.replace("_", " ").capitalize(), "", "    " + str(row[field]).replace("\n", "\n    ")])
        for source in row.get("sources", []):
            lines.append("- `" + str(source.get("source_url") or source.get("original_locator") or source.get("path")) + "`")
    return "\n".join(lines) + "\n"
