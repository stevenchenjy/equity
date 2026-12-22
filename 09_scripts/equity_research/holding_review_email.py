"""Present already admitted holding observations. No alert selection or order authority."""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime

from daily_common import ET
from risk_review_alerts import CROSSED, UNAVAILABLE, coverage_conditions_from_decision


def _time(value, *, seconds=False):
    stamp = datetime.fromisoformat(value).astimezone(ET)
    return stamp.strftime("%b %d, %Y at %H:%M:%S %Z" if seconds else "%b %d, %Y at %H:%M %Z")


def _gaps(row):
    plan = row.get("plan_state")
    explained = {plan, f"held_plan_{plan}", f"plan_{plan}", "current_ticker_close_unavailable",
                 "fresh_quote_and_available_shares_required"}
    return [code.replace("_", " ") for code in row.get("dependencies", []) if code not in explained]


def group_reviews(rows, conditions):
    """Use only the displayed episodes. A row's aggregate state may refer to another episode."""
    by_symbol = defaultdict(list)
    for condition in conditions:
        if condition["active"] is True:
            by_symbol[condition["ticker"]].append(condition)
    groups = {"risk": [], "verify": [], "routine": []}
    for row in rows:
        items = by_symbol[row["ticker"]]
        crossings = [c for c in items if c["trigger"] == CROSSED]
        missing = any(c["trigger"] == UNAVAILABLE for c in items)
        if crossings:
            groups["risk"].append((row, crossings))
        if missing:
            due_only = (row.get("plan_state") == "review_due" and row.get("quote")
                        and row.get("plan_id") and row.get("plan_version") and row.get("plan_record_hash")
                        and not _gaps(row))
            groups["routine" if due_only else "verify"].append((row, []))
    return groups


def summary_reviews(decision, changes):
    rows = decision.get("held_position_risk", {}).get("holdings", [])
    if changes is not None:
        rows = [r for r in rows if r["ticker"] in changes["changed_risk_tickers"]]
    return group_reviews(rows, coverage_conditions_from_decision(decision))


def names(group):
    return ", ".join(row["ticker"] for row, _ in group)


def _threshold(item):
    direction = {"at_or_below": "at or below", "at_or_above": "at or above"}[item["direction"]]
    label = {"company_reassessment": "reassessment", "company_invalidation": "invalidation",
             "recorded_stop_reference": "stop review"}[item["kind"]]
    price = f"${item['observed_price']:,.2f}"
    line = f"{item['ticker']} — {label.capitalize()} threshold met. {price} was {direction} ${item['reference']:,.2f}."
    if item["kind"] == "recorded_stop_reference":
        line += (f" The stop reference covers {item['reference_shares']:g} of "
                 f"{item['recorded_shares']:g} recorded shares. No fill is established.")
    when = _time(item["observation_at"], seconds=True)
    if item.get("expires_at"):
        return [line, f"Intraday last sale recorded {when}. Observation expires {_time(item['expires_at'], seconds=True)}. "
                      "Verify the current bid and ask before any decision."]
    return [line, f"Regular close recorded {when}. This price is historical."]


def _problem(row):
    plan = row.get("plan_state")
    issues = {
        "expired_pending_verification": "The recorded plan expired. Reassess the holding before relying on it.",
        "time_exit_due_pending_verification": "The exit deadline passed. Verify remaining shares and orders now.",
        "review_due": "The plan review is due.",
        "unrecorded": "No current plan is recorded.",
        "position_changed_pending_verification": "The position changed. Reconcile the share count with the plan.",
        "order_conflict_pending_review": "The order records conflict. Confirm actual fills and open quantities.",
    }
    details = []
    if plan != "maintained":
        details.append(issues.get(plan, f"Plan status is {str(plan).replace('_', ' ')}."))
    if not row.get("quote"):
        details.append("The closing price is unverified. The market data service must refresh it.")
    details.extend(issue.capitalize() + "." for issue in _gaps(row))
    return " ".join(details) or "The current plan and risk evidence require verification."


def _record(row):
    count = row["recorded_shares"]
    parts = [f"{row['ticker']} — {count:g} recorded " + ("share" if count == 1 else "shares")]
    quote = row.get("quote")
    if quote:
        parts.append(f"${quote['price']:,.2f} close on {quote['session']}")
        if row.get("basis_price_change_pct") is not None:
            parts.append(f"{row['basis_price_change_pct']:+.2f}% vs. ${row['recorded_average_basis']:,.2f} basis")
    return " · ".join(parts)


def _analyst(group):
    by_time = defaultdict(list)
    for row, _ in group:
        by_time[row.get("review_due_by")].append(row["ticker"])
    lines = []
    for stamp, tickers in by_time.items():
        scope = " for " + ", ".join(tickers) if len(by_time) > 1 else ""
        due = " " + _time(stamp) if stamp else " at the next review"
        lines.append(f"Analyst review{scope} due{due}. The analyst will reassess the investment case and document any gaps.")
    return lines


def review_cards(groups, *, standalone=False):
    from attention_email import section

    cards = []
    for kind, group in groups.items():
        if not group:
            continue
        if kind == "risk":
            title = "Risk alert · " + names(group)
            lines = ["Verify the current price, available shares and open orders "
                     "with your broker before deciding whether to act."]
            for _, crossings in group:
                for item in crossings:
                    lines.extend(_threshold(item))
        elif kind == "verify":
            title = "Verification needed · " + names(group)
            lines = ["Confirm your shares, fills and open orders with your broker "
                     "if the records differ. Missing evidence alone cannot confirm a threshold crossing."]
            for row, _ in group:
                lines.append(f"{row['ticker']} — {_problem(row)}")
                if "Owner/account record:" in (row.get("next_step") or ""):
                    lines.append(f"Please report the remaining {row['ticker']} shares and the filled, cancelled "
                                 "or open quantity on each earlier order. Avoid duplicating a working order.")
        else:
            title = "Routine review"
            lines = ["The scheduled plan review is due. Report any changes to the shares or orders listed for these holdings."]
        lines.extend(_analyst(group))
        for row, _ in group:
            lines.append(_record(row))
            if "fundamental_weakening_requires_review" in row.get("capital_blockers", []):
                lines.append(f"{row['ticker']} — The analyst also needs to assess weaker fundamentals.")
            if not standalone and row.get("state") in {"REDUCE_REVIEW", "EXIT_REVIEW"}:
                lines.append(f"{row['ticker']} — Review a possible reduction or exit before making a decision.")
        card = section(title, lines, group="attention", kind=kind if kind != "routine" else "")
        references = [f"{r['plan_id']}, version {r['plan_version']}" for r, _ in group if r.get("plan_id")]
        if references:
            card["detail"] = "Plan records · " + " · ".join(references)
        cards.append(card)
    return cards


def render_notice(observation, selected):
    from attention_email import section
    from email_brief import _render_cards
    from equity_naming import subject_prefix

    conditions = [c for c in observation["conditions"] if c["episode_key"] in selected]
    groups = group_reviews(observation["risk_rows"], conditions)
    if groups["risk"]:
        title = "Risk alert · " + names(groups["risk"])
        step = "Review " + names(groups["risk"]) + " now. No order was created or renewed."
        kind = "risk"
    elif groups["verify"]:
        title = "Verification needed · " + names(groups["verify"])
        step = "Check " + names(groups["verify"]) + " before relying on the plan. No order was created or renewed."
        kind = "verify"
    else:
        count = len(groups["routine"])
        title = f"Routine review · {count} " + ("holding" if count == 1 else "holdings")
        step = "No immediate action is needed. The analyst handles this review. No trade is requested."
        kind = "inactive"
    cards = [section("Your next step", [step], group="action", kind=kind)]
    cards.extend(review_cards(groups, standalone=True))
    return _render_cards(f"{subject_prefix()} {title} · No new order", cards, title=title,
                         stamp="Checked " + _time(observation["generated_at"]) + ". Closing prices are historical.",
                         footer="Manual review only. Broker protection is unverified. Recorded basis may include "
                                "wash-sale adjustments. Changes from basis measure individual holdings only.")
