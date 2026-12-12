"""Only applied account-writer receipts can advance a contingent comparison."""
from __future__ import annotations

import json
from decimal import Decimal, InvalidOperation, ROUND_CEILING

from daily_common import canonical_sha256
from investment_plans import stamp
from portfolio_comparison import CENT, COST, amount, comparison_terms, shares, usd

RECONCILIATION = "06_execution_records/reconciliation_report.csv"
PREFIX = "equity_replacement_sale_v1 "


def sale_reference(decision, proposal_id, feedback):
    """The owner links an actual sale to a published comparison, never vice versa."""
    comparison = decision["capital_decision"]["portfolio_comparison"]
    options = list(comparison["proposals"])
    if comparison.get("follow_up"):
        options.append(comparison["follow_up"]["proposal"])
    proposal = next((p for p in options if p["proposal_id"] == proposal_id), None)
    if (not proposal or canonical_sha256({k: v for k, v in proposal.items() if k != "proposal_id"}) != proposal_id
            or feedback["status"] not in {"partial", "filled"} or feedback["side"] != "sell"
            or feedback["ticker"].upper() != proposal["incumbent"]):
        raise ValueError("replacement_sale_reference_invalid")
    return proposal


def linked_sales(reconciliations):
    groups = {}
    for row in reconciliations:
        notes = row.get("notes") or ""
        if not notes.startswith(PREFIX):
            continue
        reference = json.loads(notes.removeprefix(PREFIX))
        proposal = reference["proposal"]
        key = proposal["proposal_id"]
        if (canonical_sha256({k: v for k, v in proposal.items() if k != "proposal_id"}) != key
                or row["reconciliation_status"] != "applied" or row["canonical_state_applied"] != "yes"
                or row["execution_status"] not in {"partial_fill", "filled"}
                or row["ticker"] != proposal["incumbent"]
                or amount(row["shares_before"]) - amount(row["shares_after"]) != amount(row["actual_shares_filled"])):
            raise ValueError("replacement_sale_reconciliation_invalid")
        groups.setdefault(key, []).append((proposal, row))
    return groups


def review(reconciliations, *, root, cases, plans, held, order_review, current, account):
    """Recheck recorded proceeds, settlement, remaining shares and both current cases.

    A later independently reviewed plan supersedes an expired pairing. A changed
    incumbent inventory never implies that a purchase filled.
    """
    groups = linked_sales(reconciliations)
    if not groups:
        return None
    # One active pair per generation. Older closed links remain in reconciliation.
    events = max(groups.values(), key=lambda group: stamp(group[-1][1]["reference_price_timestamp"]))
    p, last = events[-1]
    old, new = p["incumbent"], p["challenger"]
    observed = stamp(last["reference_price_timestamp"])
    deadline = stamp(p["expires_at"])
    plan = plans.get(new, {})
    ids = [r["execution_id"] for _, r in events]
    if len(set(ids)) != len(ids):
        raise ValueError("duplicate_replacement_sale")
    sold = sum(amount(r["actual_shares_filled"]) for _, r in events)
    net = sum(amount(r["actual_shares_filled"])*amount(r["fill_price"])-amount(r["fees"]) for _, r in events)
    remaining = amount(held.get(old, {}).get("current_shares", 0))
    blocks = []
    if sold > p["sale_shares"] or remaining != amount(p["incumbent_shares_before"]) - sold:
        blocks.append("replacement_remaining_shares_require_reconciliation")
    if amount(held.get(new, {}).get("current_shares", 0)) != amount(p["challenger_shares_before"]):
        blocks.append("challenger_holdings_changed_reassess_before_any_repeat")
    if observed > current or current >= deadline:
        blocks.append("replacement_expired_or_late_fill")
    if {old, new}.intersection(order_review["active_tickers"]):
        blocks.append("existing_order_remainder_requires_verification")
    funds = order_review.get("broker_balance_observation") or {}
    try:
        from account_feedback_store import read, sha, MANUAL
        settled = amount(funds["amount_usd"])
        source = funds["source"]
        if not source["path"].startswith("06_execution_records/dashboard_feedback.local/observations/"):
            raise ValueError
        observed_bytes = read(root, source["path"])
        manual = json.loads(read(root, MANUAL))
        if sha(observed_bytes) != source["sha256"] or manual["source"] != source:
            raise ValueError
        receipt = json.loads(observed_bytes)["feedback"]
        statement = manual.get("chase_statement")
        if statement:
            if amount(statement["unsettled_proceeds"]) or settled != amount(statement["available_to_trade"]):
                raise ValueError
        elif settled != amount(receipt["available_settled_cash"]):
            raise ValueError
        as_of = stamp(funds["as_of"])
        if not (funds.get("settled_cash_verified") is True
                and order_review.get("broker_inventory_verified") is True
                and funds["source"] == order_review["current_inventory_observation"]["source"]
                and stamp(account["last_updated"]) == as_of and observed < as_of <= current
                and settled <= amount(account["cash_available"])):
            raise ValueError
        # A new independent assessment can supersede an expired pair only
        # after the whole current cash balance is confirmed available.
        if (current >= deadline and plan.get("status") == "maintained" and plan.get("recorded_at")
                and max(deadline, observed) < stamp(plan["recorded_at"]) <= current
                and not (plan.get("reviewed_allocation") or {}).get("replacement_review")
                and settled == amount(account["cash_available"])
                and not {old, new}.intersection(order_review["active_tickers"])):
            return None
    except (OSError, KeyError, ValueError, TypeError, InvalidOperation):
        settled = Decimal(0)
        blocks.append("post_sale_settled_execution_funds_and_inventory_required")
    if settled == 0:
        blocks.append("no_verified_settled_execution_funds")
    quantity = 0
    additional = Decimal(0)
    terms = None
    try:
        a, b = cases[old], cases[new]
        allocation = plan["reviewed_allocation"]
        if (a["blockers"] or b["blockers"] or b["judgment"] != "supported"
                or not a["horizon"] == b["horizon"] == p["horizon"]
                or plan["role"] != "long_term_growth"
                or any(cases[k]["model_sha256"] != p["case_refs"][k]["model"]
                       or cases[k]["review_sha256"] != p["case_refs"][k]["review"] for k in (old, new))):
            raise ValueError
        # A post-sale update through the normal source-bound plan writer
        # must address both tagged overlap and unknown look-through explicitly.
        assessment = allocation.get("replacement_review") or {}
        additional = amount(assessment.get("additional_costs_and_tax_usd", 0)).quantize(CENT, rounding=ROUND_CEILING)
        # A new holding since the comparison can add another shared risk
        # or an unknown exposure. A stale overlap review must not clear it.
        required = set(p["exposure_review_required"])
        seen = set()
        for ticker in sorted(set(held) | {new}):
            tags = cases.get(ticker, {}).get("risk_tags", [])
            if not tags:
                required.add(ticker)
            required.update(seen.intersection(tags))
            seen.update(tags)
        if (stamp(allocation["reviewed_at"]) <= observed or assessment.get("proposal_id") != p["proposal_id"]
                or sorted(assessment.get("assessed_exposures", [])) != sorted(required)):
            blocks.append("post_sale_overlap_and_tax_review_required")
        price, limit = amount(b["price"]), amount(allocation["maximum_entry_price"])
        if price > limit or limit > amount(p["price_ceiling"]):
            blocks.append("challenger_price_or_limit_above_review")
        else:
            quantity = int(min(p["conditional_shares"], max(Decimal(0), net) // (limit*(1+COST))))
            if quantity:
                # Test the worst allowed entry price, including execution stress.
                terms = comparison_terms(a, {**b, "price": limit}, sold, quantity, net_proceeds=net)
                if Decimal(str(terms["minimum_advantage_usd"])) <= additional:
                    blocks.append("advantage_lost_after_fill_or_repricing")
            else:
                blocks.append("net_sale_below_one_share_after_costs")
    except (KeyError, TypeError, ValueError, InvalidOperation, ZeroDivisionError):
        blocks.append("post_sale_price_or_evidence_requires_reassessment")
    return dict(proposal=p, execution_ids=ids, actual_sale_shares=int(sold), net_proceeds_usd=usd(net),
                sale_status="partial" if sold < p["sale_shares"] else "filled",
                remaining_incumbent_shares=float(remaining), verified_settled_cash_usd=usd(settled),
                current_comparison=terms, maximum_shares=0 if blocks else quantity, blockers=blocks,
                reviewed_additional_costs_and_tax_usd=usd(additional),
                funded_draft_shares=0, summary=f"The account records a sale of {shares(sold)} of {old}, with {remaining} remaining. "
                f"Keep uncommitted proceeds in cash pending a fresh review of {new}, available settled funds and Core.")


def reserve_proceeds(follow_up, available):
    """Keep the linked sale separate even when another candidate is sized first."""
    reserved = min(available, max(Decimal(0), Decimal(str(follow_up["net_proceeds_usd"]))))
    follow_up.update(reserved_proceeds_usd=usd(reserved),
                     reserved_proceeds_after_costs_usd=usd(reserved), entry_cost_stress_usd=0.0)
    return reserved


def affordable_shares(follow_up, available, entry):
    """Both the purchase stress and reviewed extra costs must fit verified proceeds."""
    additional = amount(follow_up["reviewed_additional_costs_and_tax_usd"])
    quantity = int(max(Decimal(0), available - additional) // (entry * (1 + COST)))
    if not quantity:
        threshold = (entry * (1 + COST) + additional).quantize(CENT, rounding=ROUND_CEILING)
        follow_up["summary"] += f" One share requires ${threshold:,.2f} including purchase cost stress, extra costs and tax."
        follow_up["blockers"].append("linked_proceeds_below_all_in_entry")
    return quantity


def confirm_size(follow_up, cases, plan, quantity, entry):
    """A smaller affordable purchase changes the residual cash in every case."""
    if not 0 < quantity < follow_up["maximum_shares"]:
        return quantity
    pair = follow_up["proposal"]
    a, b = cases[pair["incumbent"]], cases[pair["challenger"]]
    terms = comparison_terms(a, {**b, "price": entry}, follow_up["actual_sale_shares"], quantity,
                             net_proceeds=amount(follow_up["net_proceeds_usd"]))
    follow_up["current_comparison"] = terms
    review = plan["reviewed_allocation"]["replacement_review"]
    if Decimal(str(terms["minimum_advantage_usd"])) <= amount(review["additional_costs_and_tax_usd"]):
        follow_up["blockers"].append("advantage_lost_at_final_quantity")
        return 0
    return quantity


def finalize(follow_up, rows):
    if not follow_up:
        return
    ticker = follow_up["proposal"]["challenger"]
    row = next((r for r in rows if r["ticker"] == ticker), {})
    if row.get("decision") in {"ACTIONABLE_ADD", "ACTIONABLE_BUY"}:
        follow_up["funded_draft_shares"] = row["shares"]
        principal = amount(row["estimated_notional"])
        stress = (principal * COST).quantize(CENT, rounding=ROUND_CEILING)
        additional = amount(follow_up["reviewed_additional_costs_and_tax_usd"])
        remaining = amount(follow_up["reserved_proceeds_usd"]) - principal - stress - additional
        if remaining < 0:
            raise ValueError("linked_proceeds_below_all_in_entry")
        follow_up.update(entry_cost_stress_usd=usd(stress), reserved_proceeds_after_costs_usd=usd(remaining))
        follow_up["summary"] = (f"Remaining {follow_up['proposal']['incumbent']} exposure after the recorded sale "
            f"is {shares(follow_up['remaining_incumbent_shares'])}. A fresh conditional draft covers "
            f"{shares(row['shares'])} of {ticker}. After ${stress:,.2f} purchase cost stress and "
            f"${additional:,.2f} reviewed extra costs and tax, ${remaining:,.2f} of reserved funds would remain in cash.")
    else:
        if {"advantage_lost_after_fill_or_repricing", "advantage_lost_at_final_quantity"}.intersection(follow_up["blockers"]):
            follow_up["summary"] += " The switch no longer improves every scenario after costs and tax."
        if follow_up["reserved_proceeds_usd"]:
            follow_up["summary"] += (f" ${follow_up['reserved_proceeds_usd']:,.2f} of verified proceeds "
                                     "remain reserved for this review.")
        follow_up["blockers"] = sorted(set(follow_up["blockers"] + (row.get("blockers") or ["fresh_canonical_entry_not_eligible"])))
