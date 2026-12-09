"""Independent dated risk visibility for every recorded holding.

This projection never sizes orders, renews plans, invents loss thresholds or
authorizes notifications. Each quote is checked independently; missing portfolio
coverage cannot erase another holding's observation. Recorded average basis is
not an acquisition fill, and basis return is not portfolio drawdown.
"""
from __future__ import annotations

import csv
import json
import re
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path

from account_feedback_gate import RELATIVE as PENDING_FEEDBACK, UNRESOLVED as UNRESOLVED_FEEDBACK
from daily_common import (ET, ExclusiveFileLock, atomic_write_json, canonical_sha256,
                          is_us_market_session_date, latest_published_market_session,
                          sha256_file)
from investment_plans import load_plan_context, stamp

SCHEMA = "equity_held_position_risk_v1"
HOLDINGS_BRIEF_VERSION = "equity_holdings_email_v1"
POSITIONS = "05_risk_and_positions/current_positions.local.csv"
MARKET = "03_source_data/equity_research/market_data_snapshot.csv"
QUALITY = "03_source_data/equity_research/market_data_quality_report.csv"
ORDERS = "05_risk_and_positions/current_open_orders.local.json"
INPUTS = (POSITIONS, MARKET, QUALITY, ORDERS,
          "05_risk_and_positions/current_account_state.local.json",
          "05_risk_and_positions/account_record_policy.local.json",
          "05_risk_and_positions/investment_plans.local.json",
          "05_risk_and_positions/plan_source_resolutions.local.json", PENDING_FEEDBACK)
OUTPUT = "04_research/company_research/held_position_risk.local.json"
HISTORY = "05_risk_and_positions/generated/held_risk_observations.local"
ALERTS = {"RISK_ALERT", "PLAN_EXPIRED", "REVIEW_REQUIRED", "UNVERIFIED", "REDUCE_REVIEW", "EXIT_REVIEW"}


def number(value):
    try:
        value = Decimal(str(value))
        return value if value.is_finite() and value > 0 else None
    except (TypeError, ValueError, InvalidOperation):
        return None


def _csv(root, relative):
    try:
        with (root / relative).open(newline="", encoding="utf-8") as handle:
            return list(csv.DictReader(handle))
    except (OSError, UnicodeError, csv.Error):
        return []


def _inventory(root):
    try:
        with (root / POSITIONS).open(newline="", encoding="utf-8") as handle:
            reader = csv.DictReader(handle, strict=True)
            if not {"ticker", "shares_optional", "entry_price"} <= set(reader.fieldnames or []):
                return [], False
            rows = list(reader)
            return rows, all(None not in row and None not in row.values() for row in rows)
    except (OSError, UnicodeError, csv.Error):
        return [], False


def _zero_quantity(row):
    try:
        value = Decimal(str(row.get("shares_optional")))
        return value.is_finite() and value == 0
    except (ValueError, TypeError, InvalidOperation):
        return False


def _json(root, relative):
    try:
        value = json.loads((root / relative).read_text())
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError, UnicodeError):
        return {}


def _bindings(root):
    return {path: sha256_file(root / path) if (root / path).is_file() else None for path in INPUTS}


def _review_deadline(current):
    """Existing morning/afternoon review windows; never extend an order."""
    day = current.date()
    for _ in range(12):
        if is_us_market_session_date(day):
            for hour, minute in ((10, 30), (15, 5)):
                due = datetime.combine(day, datetime.min.time(), tzinfo=ET).replace(hour=hour, minute=minute)
                if due > current:
                    return due.isoformat()
        day += timedelta(days=1)
    raise ValueError("held_risk_review_calendar_unavailable")


def material_intraday_conditions(decision):
    report = decision.get("intraday_portfolio_risk", {})
    if report.get("status") != "current":
        return []
    result = []
    for key in ("plan_conditions", "reassessment_triggers"):
        for item in report.get(key, []):
            if (isinstance(item, dict) and item.get("status") in
                    {"triggered", "breached", "requires_reassessment", "price_condition_met_reassessment_required"}
                    and item.get("kind") != "reviewed_allocation_maximum_entry_price"
                    and item not in result):
                result.append(item)
    return result


def _quote(root, ticker, quotes, quality, current, expected, market_gate, inventory_tickers=()):
    matches = [row for row in quotes if str(row.get("ticker") or "").upper() == ticker]
    checks = [row for row in quality if str(row.get("ticker") or "").upper() == ticker]
    # The composer appends this marker when derived portfolio/account outputs
    # lag current holdings. It does not invalidate an independently bound quote.
    # All other global provenance failures still reject the observation.
    failures = [code for code in market_gate.get("failures", [])
                if code != "current_holdings_portfolio_outputs_not_recomposed"]
    known_tickers = {str(row.get("ticker") or "").upper() for row in quotes + quality} | set(inventory_tickers)
    if any(str(code).split(":", 1)[0] not in known_tickers for code in failures):
        return None
    if any(str(code).startswith(ticker + ":") for code in failures):
        return None
    if len(matches) != 1 or len(checks) != 1:
        return None
    row = matches[0]
    try:
        price = number(row.get("last_price"))
        observed = stamp(row.get("data_timestamp"))
        if (price is None or row.get("market_session_date") != expected
                or row.get("data_quality_label") != "ok"
                or checks[0].get("usable_for_scoring") != "yes"
                or not row.get("data_source") or observed > current):
            return None
    except (ValueError, TypeError):
        return None
    return {"price": float(price), "session": expected, "collected_at": row["data_timestamp"],
            "source": row["data_source"], "basis": "canonical completed close; not live"}


def _bound_order_observation(root, orders, reviewed, current):
    observation = orders.get("current_inventory_observation")
    if (reviewed.get("broker_inventory_verified") is not True or reviewed.get("global_blockers") != []
            or not isinstance(observation, dict) or observation != reviewed.get("current_inventory_observation")
            or not isinstance(observation.get("orders_shown"), list)
            or observation.get("complete") is not True or observation.get("as_of") != orders.get("as_of")):
        return None
    try:
        seen_at = stamp(observation["as_of"])
        source = observation["source"]
        relative = Path(source["path"])
        bound = root / relative
        if (not timedelta(0) <= current - seen_at <= timedelta(hours=24) or relative.is_absolute()
                or ".." in relative.parts or bound.resolve() != root.resolve() / relative
                or sha256_file(bound) != source["sha256"]):
            return None
        return observation
    except (OSError, ValueError, TypeError, KeyError):
        return None


def _targeted_sell_observation(root, order, current):
    """A single bound observation can be reported without clearing account-wide gates."""
    if (order.get("source") != "chase_targeted_order_status_observation"
            or order.get("current_status_verified") is not True
            or (order.get("status"), order.get("side"), order.get("order_type"),
                order.get("time_in_force")) != ("open", "sell", "LIMIT", "GTD")):
        return None
    try:
        source = order["source_observation"]
        relative = Path(source["path"])
        path = root / relative
        observed = stamp(order["broker_observed_at"]).astimezone(ET)
        expiry = date.fromisoformat(order["expiration_date"])
        remaining = number(order["remaining_quantity"])
        price = number(order["limit_price"])
        if (relative.is_absolute() or ".." in relative.parts
                or path.resolve() != root.resolve() / relative
                or sha256_file(path) != source["sha256"]
                or observed > current or expiry < observed.date()
                or remaining is None or price is None):
            return None
    except (OSError, ValueError, TypeError, KeyError):
        return None
    return {"observed_at": observed.isoformat(), "expires_on": expiry.isoformat(),
            "remaining": str(remaining), "price": str(price), "source": source}


def build(decision, *, root: Path, current: datetime, legacy_order_display=False) -> dict:
    current = current.astimezone(ET)
    bindings = _bindings(root)
    inventory, inventory_available = _inventory(root)
    inventory = [row for row in inventory if not _zero_quantity(row)]
    quotes, quality = _csv(root, MARKET), _csv(root, QUALITY)
    orders = _json(root, ORDERS)
    reviewed_orders = ((decision.get("tactical_review") or {}).get("open_orders") or {})
    order_observation = None if legacy_order_display else _bound_order_observation(root, orders, reviewed_orders, current)
    expected = latest_published_market_session(current).isoformat()
    # Read raw inventory even when portfolio recomposition or company research
    # failed. An invalid row stays visible with an unavailable recommendation.
    held = [{"ticker": str(r.get("ticker") or "").upper(), "current_shares": r.get("shares_optional")}
            for r in inventory]
    try:
        context = load_plan_context(root, held, current)
    except (ValueError, TypeError, KeyError, OSError):
        context = {"status": "invalid", "global_blockers": ["plan_context_unavailable"], "plans": []}
    plans = {p["ticker"]: p for p in context.get("plans", [])}
    capital = {p["ticker"]: p for p in decision.get("capital_decision", {}).get("decisions", [])}
    global_issues = list(context.get("global_blockers", []))
    global_issues += [code for code in decision.get("workflow_integrity", {}).get("global_blockers", [])
                      if any(word in code for word in ("account", "inventory", "execution", "cash"))]
    if context.get("feedback_fill_tickers") is not None:
        # Pending fills block capital until cash is reconciled. For a no-change
        # observation, only the named holdings have an unresolved share count.
        global_issues = [code for code in global_issues if code != UNRESOLVED_FEEDBACK]
    global_issues = [code for code in global_issues if code != "account_held_share_units_unreconciled"]
    next_review = _review_deadline(current)
    rows = []
    for item in inventory:
        ticker = str(item.get("ticker") or "").upper()
        qty, basis = number(item.get("shares_optional")), number(item.get("entry_price"))
        p, c = plans.get(ticker, {}), capital.get(ticker, {})
        issues = list(dict.fromkeys(global_issues + context.get("ticker_blockers", {}).get(ticker, [])))
        valid_inventory = (qty is not None
                           and re.fullmatch(r"[A-Z][A-Z0-9.-]{0,14}", ticker)
                           and sum(str(r.get("ticker") or "").upper() == ticker for r in inventory) == 1)
        if not valid_inventory:
            issues.append("recorded_quantity_or_identity_unverified")
        mark = _quote(root, ticker, quotes, quality, current, expected, decision.get("market_gate", {}),
                      [row["ticker"] for row in held])
        if mark is None:
            issues.append("current_ticker_close_unavailable")
        from market_splits import UNIT_REVIEW, unit_review_required
        action_session = next((q.get("last_share_change_session") for q in quotes if q.get("ticker") == ticker), None)
        needs_units = unit_review_required(root, action_session, p) or UNIT_REVIEW in issues
        if needs_units:
            issues.append(UNIT_REVIEW)
        plan_state = UNIT_REVIEW if needs_units else p.get("status", "unrecorded")
        if plan_state != "maintained":
            issues.append("held_plan_" + plan_state)
        confirmed_inventory = ticker in context.get("post_action_inventory_proofs", {})
        observed = Decimal(str(mark["price"])) if mark and (not needs_units or confirmed_inventory) else None
        conditions = []
        allocation = p.get("reviewed_allocation") or {}
        draft = p.get("historical_order_draft") or {}
        refs = [("company_invalidation", allocation.get("invalidation_price"), "at_or_below"),
                ("company_reassessment", allocation.get("reassessment_price"), "at_or_above")]
        if draft.get("side") == "sell" and draft.get("type") == "STOP":
            refs.append(("recorded_stop_reference", draft.get("stop_price"), "at_or_below"))
        for kind, raw, direction in refs:
            threshold = number(raw)
            if threshold is None:
                continue
            crossed = (None if observed is None or needs_units else observed <= threshold if direction == "at_or_below" else observed >= threshold)
            # Only the latest evaluated plan for this inventory is inspected.
            # Never resurrect a closed position's historical stop lineage.
            expired = plan_state in {"expired_pending_verification", "time_exit_due_pending_verification"}
            revalidation = plan_state != "maintained"
            conditions.append({"kind": kind, "reference": float(threshold), "direction": direction,
                "crossed_at_observation": crossed, "reference_expired": expired,
                "reference_requires_revalidation": revalidation,
                "plan_id": p.get("plan_id"), "plan_version": p.get("version"),
                "meaning": ("Expired plan reference only; no renewed order and no assertion it was crossed while valid."
                            if expired else "Prior plan reference requires revalidation; no current order or fill inferred."
                            if revalidation else "Existing plan condition requires review when crossed; no fill inferred.")})
        intraday = [x for x in material_intraday_conditions(decision) if x.get("ticker") == ticker and not needs_units]
        crossed = any(x["crossed_at_observation"] is True for x in conditions) or bool(intraday)
        account_problem = needs_units or not valid_inventory or bool(global_issues) or plan_state in {
            "position_changed_pending_verification", "order_conflict_pending_review", "conflict",
            "account_feedback_pending_verification"}
        if account_problem or mark is None:
            state = "UNVERIFIED"
        elif crossed:
            state = "RISK_ALERT"
        elif plan_state in {"expired_pending_verification", "time_exit_due_pending_verification"}:
            state = "PLAN_EXPIRED"
        elif c.get("decision") in {"REDUCE_REVIEW", "EXIT_REVIEW"}:
            state = c["decision"]
        elif plan_state != "maintained" or c.get("decision") != "HOLD" or c.get("blockers") or p.get("blockers"):
            state = "REVIEW_REQUIRED"
        else:
            state = "REVIEWED_HOLD"
        pending = [x for x in orders.get("orders", []) if isinstance(x, dict) and x.get("ticker") == ticker
                   and x.get("status") in {"open", "pending", "partial_fill", "partially_filled"}]
        changes = c.get("blockers", [])
        owner_record_problem = (not valid_inventory or bool(global_issues)
                                or plan_state in {"order_conflict_pending_review", "account_feedback_pending_verification"})
        earlier_execution_unreconciled = "earlier_instruction_execution_unreconciled" in changes
        remaining = [number(row.get("remaining_quantity")) for row in pending]
        confirmed_working_sales = bool(
            pending and order_observation and not account_problem and not earlier_execution_unreconciled
            and not reviewed_orders.get("ticker_blockers", {}).get(ticker)
            and None not in remaining and sum(remaining) <= qty
            and all(row.get("side") == "sell" and row.get("status") in {"open", "partial_fill", "partially_filled"}
                    and row in order_observation["orders_shown"] for row in pending))
        if pending:
            if not confirmed_working_sales:
                issues.append("known_order_remaining_quantity_requires_reconciliation_before_replacement")
            if state == "REVIEWED_HOLD":
                state = "REVIEW_REQUIRED"
        next_step = ("Recurring analyst: review the existing purpose, current adverse evidence and permitted reduce/exit response; "
                     "record a source-bound plan or exact unresolved dependency by the next review window.")
        if plan_state == "position_changed_pending_verification" and valid_inventory:
            next_step += f" Reconcile the prior plan with the current recorded {qty:g} shares before proposing a replacement."
        if owner_record_problem or (pending and not confirmed_working_sales) or earlier_execution_unreconciled:
            next_step += " Owner/account record: provide actual remaining shares and each earlier order's filled, cancelled or remaining quantity; never duplicate a reserved sale."
        elif confirmed_working_sales:
            next_step += " The verified working sell order reserves its remaining shares. Reassess the held plan with that reservation in place."
        if confirmed_inventory:
            next_step += " The post-action opening fill supports the recorded shares and basis. Review plan price references separately."
        elif needs_units:
            next_step += " Reconcile recorded shares, average basis and plan price references to the corporate action before comparing them."
        if mark is None:
            next_step += " Public-data worker: restore this ticker's dated canonical close; retain other independently verified observations."
        if state == "REVIEWED_HOLD":
            next_step = "Recurring analyst: reassess by the recorded plan deadline, sooner if the stated invalidation or material evidence changes."
        rows.append({"ticker": ticker, "recorded_shares": float(qty) if qty else None,
            "strategy": p.get("role", item.get("horizon_class", "unclassified")),
            "state": state, "plan_state": plan_state, "plan_review_at": p.get("review_at"),
            "plan_id": p.get("plan_id"), "plan_version": p.get("version"), "plan_record_hash": p.get("record_hash"),
            "quote": mark, "recorded_average_basis": float(basis) if basis else None,
            "basis_label": "Recorded average basis; may include wash-sale adjustments; not an acquisition fill.",
            "basis_price_change_pct": round(float((observed / basis - 1) * 100), 4) if observed and basis else None,
            "unrealized_change_usd": round(float((observed - basis) * qty), 2) if observed and basis and valid_inventory else None,
            "conditions": conditions, "intraday_conditions": intraday, "dependencies": sorted(set(issues)),
            "capital_blockers": c.get("blockers", []),
            "capital_outcome": c.get("decision", "unavailable"),
            "action_draft_available": bool(c.get("order_draft")) and not needs_units,
            "order_observed_at": orders.get("as_of"), "known_pending_orders": pending,
            "broker_protection": "Current broker protection unverified; a research draft is not a resting order.",
            "rationale": p.get("reason", "No current source-bound rationale available."),
            "invalidation": (p.get("purpose") or {}).get("failure_condition", "No current structured invalidation verified."),
            "next_step": next_step,
            "review_due_by": p.get("review_at") if state == "REVIEWED_HOLD" else next_review,
            "review_deadline_is_service_expectation": True})
        if not legacy_order_display:
            rows[-1]["observed_working_orders_verified"] = confirmed_working_sales
        if decision.get("email_holdings_display") == HOLDINGS_BRIEF_VERSION:
            rows[-1]["dated_sell_observations"] = [observation for order in pending
                if (observation := _targeted_sell_observation(root, order, current)) is not None]
    if bindings != _bindings(root):
        raise ValueError("held_risk_inputs_changed_during_assessment")
    report = {"schema_version": SCHEMA, "generated_at": current.isoformat(), "source_bindings": bindings,
        "expected_market_session": expected, "holdings": rows,
        "coverage": "complete" if inventory and all(row["quote"] for row in rows) else "partial_or_unavailable",
        "inventory_available": inventory_available,
        "attention_tickers": [row["ticker"] for row in rows if row["state"] in ALERTS],
        "limitations": ["Basis-relative observations exclude cash flows, realized trades, dividends and costs; they are not portfolio performance or peak drawdown.",
                        "No generic percentage-loss threshold is approved here. Tactical budgets apply only to their approved strategy.",
                        "Review deadlines are service expectations, not evidence a review or execution occurred."],
        "automatic_action_allowed": False, "trading_eligibility_granted": False, "email_authorized": False}
    if not legacy_order_display:
        report["observed_orders_display_version"] = 1
    report["content_sha256"] = canonical_sha256(report)
    return report


def validate_publication(decision, *, root: Path, current: datetime):
    report = decision.get("held_position_risk")
    if report is None:
        return  # Preserve the renderer/validation of immutable legacy emails.
    generated = stamp(report.get("generated_at"))
    if "held_research_followthrough" in decision:
        from held_research_followthrough import build as held_followthrough
        if decision["held_research_followthrough"] != held_followthrough(decision, root=root, current=generated):
            raise ValueError("held_research_publication_changed_recompose_required")
    legacy_order_display = "observed_orders_display_version" not in report
    if generated > current or report != build(decision, root=root, current=generated, legacy_order_display=legacy_order_display):
        raise ValueError("held_risk_publication_changed_recompose_required")


def publish(root: Path, report: dict, *, history_only: bool = False):
    """Small immutable observations, with no new row for an unchanged result."""
    meaning = {k: v for k, v in report.items() if k not in {"generated_at", "content_sha256"}}
    digest = canonical_sha256(meaning)
    path = root / HISTORY / (digest + ".json")
    with ExclusiveFileLock(root / HISTORY / "writer.lock"):
        if path.exists():
            retained = json.loads(path.read_text())
            if {k: v for k, v in retained.items() if k not in {"generated_at", "content_sha256"}} != meaning:
                raise ValueError("held_risk_history_conflict")
        else:
            atomic_write_json(path, report)
        if not history_only:
            from decision_publication import publish_projection
            publish_projection(root, OUTPUT, report)


def _observed_order_line(order, observed_at):
    if (order.get("source"), order.get("status"), order.get("side"),
            order.get("order_type"), order.get("time_in_force")) != (
            "chase_statement_observation", "open", "sell", "LIMIT", "GTD"):
        return None
    price = number(order.get("limit_price"))
    remaining = number(order.get("remaining_quantity"))
    if price is None or remaining is None:
        return None
    try:
        observed = stamp(observed_at).astimezone(ET)
        expires = date.fromisoformat(order.get("expiration_date"))
    except (ValueError, TypeError):
        return None
    if expires <= observed.date():
        return None
    unit = "share" if remaining == 1 else "shares"
    return (f"Existing Chase order observed on {observed:%Y-%m-%d %H:%M:%S %Z}. "
            f"Sell limit ${price:.2f} for {remaining.normalize():f} remaining {unit}, "
            f"GTD through {expires:%B} {expires.day}, {expires.year}. "
            "The recorded order reserves these shares.")


def cards(decision):
    report = decision.get("held_position_risk")
    if not isinstance(report, dict):
        return []
    lines = ["Dated risk observations; conditional order drafts are shown separately."]
    shared_next_steps = []
    if not report.get("inventory_available"):
        lines.append("UNVERIFIED — the current position inventory is unavailable; no holding recommendation can be made.")
    for row in report.get("holdings", []):
        mark, change = row["quote"], row["basis_price_change_pct"]
        label = row["state"].replace("_", " ")
        lines.append(f"{row['ticker']} — {label}: {row['recorded_shares']:g} recorded shares." if row["recorded_shares"] is not None else f"{row['ticker']} — UNVERIFIED: recorded quantity unavailable.")
        if mark:
            text = f"Close ${mark['price']:.2f} on {mark['session']}; not live."
            if change is not None:
                text += f" {change:+.2f}% vs recorded average basis ${row['recorded_average_basis']:.2f}."
            lines.append(text)
        else:
            lines.append("Current ticker price unavailable; no current return is inferred.")
        lines.append(f"Plan: {row['plan_state'].replace('_', ' ')}; recorded review {row['plan_review_at'] or 'unavailable'}.")
        if report.get("observed_orders_display_version") == 1 and row.get("observed_working_orders_verified") is True:
            for order in row.get("known_pending_orders", []):
                order_line = _observed_order_line(order, row.get("order_observed_at"))
                if order_line:
                    lines.append(order_line)
        for condition in row["conditions"]:
            if condition["crossed_at_observation"]:
                lines.append(f"Observed crossing: {condition['kind'].replace('_', ' ')} ${condition['reference']:.2f}. {condition['meaning']}")
        for condition in row.get("intraday_conditions", []):
            lines.append("Dated intraday risk observation: " + str(condition.get("condition") or condition.get("message"))
                         + " See the separately bound intraday observation clock and expiry; no fill inferred.")
        if row["state"] == "REVIEWED_HOLD":
            lines.append("Rationale: " + row["rationale"])
            lines.append("Review/invalidation: " + row["invalidation"])
        next_step = row["next_step"] + " Due: " + str(row["review_due_by"]) + "."
        if next_step not in shared_next_steps:
            shared_next_steps.append(next_step)
        if row["dependencies"]:
            lines.append("Unresolved: " + "; ".join(code.replace("_", " ") for code in row["dependencies"]) + ".")
        extra = [code for code in row.get("capital_blockers", []) if code not in row["dependencies"]]
        if extra:
            lines.append("Decision work: " + "; ".join(code.replace("_", " ") for code in extra) + ".")
    lines.extend(shared_next_steps)
    lines.append("Recorded basis may include wash-sale adjustments. These changes are not total portfolio drawdown. Current broker protection is unverified.")
    return [{"title": "Positions requiring attention" if report.get("attention_tickers") else
                     "UNVERIFIED holdings" if not report.get("inventory_available") else
                     "Reviewed holdings" if report.get("holdings") else "No holdings recorded",
             "body": "\n".join(lines), "group": "action", "kind": "inactive", "sources": []}]


def _dated_sale_lines(row):
    notes = []
    for order in row.get("dated_sell_observations", []):
        observed = stamp(order["observed_at"]).astimezone(ET)
        expires = date.fromisoformat(order["expires_on"])
        remaining = Decimal(order["remaining"])
        unit = "share" if remaining == 1 else "shares"
        notes.append(f"Chase last showed an open sell at ${Decimal(order['price']):,.2f} on "
                     f"{observed:%b %d at %H:%M %Z}. {remaining.normalize():f} {unit} then remaining, "
                     f"GTD through {expires:%b %d, %Y}. Verify its status before replacing it.")
    if notes:
        return notes
    if row.get("observed_working_orders_verified") is True:
        notes = [line for order in row["known_pending_orders"]
                 if (line := _observed_order_line(order, row.get("order_observed_at")))]
        if notes:
            return notes
    if row.get("known_pending_orders"):
        return ["An earlier order remains unresolved. Confirm its fill, cancellation or expiry before replacing it."]
    return []


def concise_cards(decision):
    """Show current evidence and the next holding decision after any order cards."""
    from attention_email import current_priorities
    from email_brief import _safe_source, _RESEARCH_HOSTS
    from household_planning import held_research_notes

    report = decision.get("held_position_risk")
    if not report or not report.get("inventory_available") or not report.get("holdings"):
        return cards(decision)
    priorities = {row["ticker"]: row for row in current_priorities(decision)}
    notes = held_research_notes(decision)
    followthrough = {r["ticker"]: r for r in (decision.get("held_research_followthrough") or {}).get("rows", [])}
    result = []
    for row in report["holdings"]:
        ticker = row["ticker"]
        risk_state = row["state"]
        qty = row["recorded_shares"]
        position = (f"{qty:g} recorded Chase {'share' if qty == 1 else 'shares'}"
                    if qty is not None else "recorded Chase quantity unverified")
        has_draft = row["action_draft_available"]
        action = "ORDER REVIEW" if has_draft else "HOLD" if risk_state == "REVIEWED_HOLD" else "WAIT"
        if row.get("intraday_conditions") and not has_draft:
            action = "WAIT"
        title = f"{ticker} — {action} · {position}"
        mark = row.get("quote")
        lines = []
        if mark:
            line = f"Regular close ${mark['price']:,.2f} on {mark['session']}."
            if row["basis_price_change_pct"] is not None:
                line += f" {row['basis_price_change_pct']:+.2f}% versus recorded average basis."
            lines.append(line)
        else:
            lines.append("Verified reference close unavailable.")
        lines.extend(_dated_sale_lines(row))
        if not has_draft and action == "WAIT":
            due = stamp(row["review_due_by"]).astimezone(ET) if row["review_due_by"] else None
            if ticker in followthrough and due:
                overdue = due <= stamp(decision["generated_at"])
                label = "Risk-plan review was due" if overdue else "Risk-plan review due"
                lines.append(f"New orders 0. {label} {due:%b %d at %H:%M %Z}.")
            else:
                lines.append(f"New orders 0. Analyst review due by {due:%b %d at %H:%M %Z}."
                             if due else "New orders 0. Analyst review pending.")
        sources = []
        priority = priorities.get(ticker)
        note = notes.get(ticker)
        if priority:
            lines.extend(["What matters: " + priority["reason"], "Next check: " + priority["next_step"]])
            sources = [link for source in priority.get("sources", [])
                       if (link := _safe_source(source.get("source_url"), _RESEARCH_HOSTS))]
        elif (note and risk_state not in {"RISK_ALERT", "REDUCE_REVIEW", "EXIT_REVIEW"}
              and not row.get("intraday_conditions") and qty is not None
              and Decimal(str(qty)) == Decimal(note["account_shares"]["Chase"])):
            lines.extend(["Analyst context: " + note["condition"], "Next check: " + note["next_check"]])
        elif row["plan_state"] == "maintained":
            lines.extend(["Last review: " + row["rationale"], "Reassess if: " + row["invalidation"]])
        elif row["plan_state"] != "unrecorded":
            lines.append("The prior plan needs a new review before its terms can be used.")
        if ticker in followthrough:
            from held_research_followthrough import lines as review_lines
            lines.extend(review_lines(followthrough[ticker]))
        for condition in row["conditions"]:
            if condition["crossed_at_observation"]:
                lines.append(f"Observed risk reference ${condition['reference']:,.2f}. {condition['meaning']}")
        if risk_state == "UNVERIFIED" and "recorded_quantity_or_identity_unverified" in row["dependencies"]:
            lines.append("The recorded quantity and supported share units require reconciliation.")
        result.append({"title": title, "body": "\n".join(lines), "group": "attention",
                       "kind": "inactive", "sources": list(dict.fromkeys(sources))})
    cancelled = (decision.get("held_research_followthrough") or {}).get("owner_cancelled_sell_orders", [])
    if cancelled:
        summary = ", ".join(f"{r['ticker']} ({r['observed_date']})" for r in cancelled)
        result.append({"title": "Chase sell order status", "body": "Owner confirmed cancellation: " + summary
            + ". Remaining quantity on these tickets is zero. Historical fills require separate evidence.",
            "kind": "inactive", "group": "attention", "sources": []})
    return result


def sell_reservation_conflicts(decision):
    """Name the affected ticker when an admitted order check has found a mismatch."""
    report = decision.get("held_position_risk") or {}
    orders = decision.get("tactical_review", {}).get("open_orders", {})
    if (not report.get("inventory_available")
            or "sell_reservations_exceed_observed_holdings" not in orders.get("global_blockers", [])):
        return []
    shares = {row["ticker"]: row["recorded_shares"] for row in report.get("holdings", [])}
    reserved = {}
    for order in orders.get("orders", []):
        remaining = number(order.get("remaining_quantity"))
        if (order.get("side") != "sell" or order.get("status") not in
                {"open", "pending", "partial_fill", "partially_filled"} or remaining is None):
            continue
        ticker = order["ticker"]
        reserved[ticker] = reserved.get(ticker, Decimal(0)) + remaining
    return [f"{ticker}: {qty.normalize():f} shares reserved to sell against {recorded:g} recorded. "
            "Confirm the earlier order outcome; do not duplicate it."
            for ticker, qty in sorted(reserved.items())
            if (recorded := shares.get(ticker, 0)) is not None and qty > Decimal(str(recorded))]
