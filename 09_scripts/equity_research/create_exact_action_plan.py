from __future__ import annotations

import json
import math
from decimal import Decimal
from pathlib import Path

from calculate_dynamic_weights import confirmed_thesis_break, load_thesis_reviews
from account_common import (
    format_shares,
    ACCOUNT_STATE,
    C5_PACKETS,
    CURRENT_POSITIONS,
    DYNAMIC_WEIGHTS,
    EXACT_ACTION_PLAN,
    PORTFOLIO_SUMMARY,
    REVIEW_QUEUE,
    ROOT,
    append_run_log,
    as_float,
    optional_cap,
    load_research_account_state,
    load_active_inhibit,
    load_packets,
    load_portfolio_summary,
    load_positions,
    read_csv,
    write_csv,
)


VALUATION_SCENARIO_PATH = (
    ROOT / "04_data" / "equity_research" / "valuation_scenarios.local.json"
)
VALUATION_POLICY_PATH = (
    ROOT / "01_policies" / "valuation_scenario_policy.json"
)


ACTION_FIELDS = [
    "ticker",
    "asset_role",
    "current_shares",
    "current_price",
    "current_value",
    "current_weight_pct",
    "current_label",
    "recommended_action",
    "target_weight_pct",
    "target_value",
    "whole_shares_to_change",
    "target_shares",
    "estimated_cash_change",
    "resulting_weight_pct",
    "holding_horizon",
    "maximum_buy_price",
    "trim_price_or_condition",
    "invalidation_price_or_condition",
    "recommendation_confidence",
    "reason",
    "human_confirmation_required",
    "automatic_action_allowed",
]
REVIEW_FIELDS = [
    "priority",
    "ticker",
    "asset_role",
    "current_weight_pct",
    "concentration_status",
    "current_research_score",
    "current_label",
    "recommended_action",
    "whole_share_scenario",
    "next_review_condition",
    "human_confirmation_required",
    "automatic_action_allowed",
]
ALLOWED_ACTIONS = {
    "hold",
    "hold_pending_research",
    "trim_specific_shares_review",
    "add_specific_dollars_review",
    "core_allocation_tranche_review",
    "wait_for_pullback",
    "watch_only",
    "reject",
    "exit_review",
}


def valuation_trim_review_required(
    valuation: dict[str, object],
    current_price: float,
    policy: dict[str, object],
) -> bool:
    if valuation.get("status") != "complete" or current_price <= 0:
        return False
    prices = valuation.get("scenario_prices", {})
    if (
        not isinstance(prices, dict)
        or "bull" not in prices
        or "expected_upside_pct" not in valuation
        or valuation.get("reward_to_risk") is None
    ):
        return False
    bull_price = as_float(str(prices.get("bull", 0) or 0), "bull_price")
    expected_upside = as_float(
        str(valuation.get("expected_upside_pct", 0) or 0),
        "expected_upside_pct",
    )
    reward_to_risk = as_float(
        str(valuation.get("reward_to_risk", 0) or 0),
        "reward_to_risk",
    )
    return (
        policy.get("require_current_price_above_bull_scenario") is True
        and bull_price > 0
        and current_price > bull_price
        and expected_upside <= as_float(
            str(policy["maximum_expected_upside_pct"]),
            "maximum_expected_upside_pct",
        )
        and reward_to_risk < as_float(
            str(policy["exclusive_maximum_reward_to_risk"]),
            "exclusive_maximum_reward_to_risk",
        )
    )


def whole_share_reduction(shares, maximum_remaining):
    """A whole-share sale can leave the acquired fraction in the account."""
    held = Decimal(str(shares))
    keep = Decimal(str(maximum_remaining))
    change = min(int(held), max(0, math.ceil(held - keep)))
    return change, float(held - change)


def main() -> None:
    load_active_inhibit()
    account = load_research_account_state()
    positions = {str(row["ticker"]): row for row in load_positions()}
    packets = load_packets()
    thesis_reviews = load_thesis_reviews()
    weights = read_csv(DYNAMIC_WEIGHTS)
    valuation_payload = json.loads(VALUATION_SCENARIO_PATH.read_text(encoding="utf-8"))
    valuation_by_ticker = {
        row["ticker"]: row
        for row in valuation_payload.get("records", [])
        if isinstance(row, dict) and row.get("ticker")
    }
    valuation_policy = json.loads(VALUATION_POLICY_PATH.read_text(encoding="utf-8"))
    held_review_policy = valuation_policy["held_position_review"]
    summary = load_portfolio_summary()
    account_total = as_float(summary["account_total_value"], "account_total_value")
    default_cap = optional_cap(
        account["single_stock_default_cap_pct"],
        "single_stock_default_cap_pct",
    )
    hard_cap = optional_cap(account["single_stock_hard_cap_pct"], "single_stock_hard_cap_pct")
    default_cap_value = account_total * default_cap / 100.0 if default_cap is not None else None
    cap_value = account_total * hard_cap / 100.0 if hard_cap is not None else None

    actions: list[dict[str, str]] = []
    reviews: list[dict[str, str]] = []
    for weight_row in weights:
        ticker = weight_row["ticker"]
        position = positions[ticker]
        packet = packets[ticker]
        shares = as_float(weight_row["current_shares"], f"{ticker}.current_shares")
        price = as_float(weight_row["latest_price"], f"{ticker}.latest_price")
        value = as_float(weight_row["current_value"], f"{ticker}.current_value")
        weight = as_float(weight_row["current_weight_pct"], f"{ticker}.current_weight_pct")
        label = weight_row["current_recommendation_label"]
        valuation = valuation_by_ticker.get(ticker, {})
        asset_role = weight_row.get("asset_role", "active_stock")

        if asset_role == "core_allocation":
            recommended_action = "hold"
            change = 0
            target_shares = shares
            target_weight = weight
            target_value = value
            cash_change = 0.0
            resulting_weight = weight
            reason = (
                f"{ticker} is an approved index-core holding governed by the combined SPY + QQQM core-sleeve "
                "allocation policy, not the individual-stock concentration cap."
            )
            trim_condition = (
                "Review through the core-allocation policy if the index-core thesis, "
                "reserve constraint, or target allocation changes."
            )
        elif label == "exit_review" and confirmed_thesis_break(thesis_reviews.get(ticker, {}), position):
            recommended_action = "exit_review"
            change, target_shares = whole_share_reduction(shares, 0)
            target_value = target_shares * price
            target_weight = target_value / account_total * 100.0
            cash_change = change * price
            resulting_weight = target_weight
            assessment = thesis_reviews[ticker]
            reason = (
                f"Reviewed thesis invalidation: {assessment['reason']}; "
                f"primary source {assessment['source_url']} dated {assessment['evidence_date']}. "
                "This is an exit research proposal; no automatic transaction is allowed."
            )
            trim_condition = "Exit review only if the documented thesis or evidence is materially impaired and a human confirms."
        elif hard_cap is not None and weight > hard_cap + 1e-9:
            change, target_shares = whole_share_reduction(shares, cap_value / price)
            target_weight = hard_cap
            target_value = cap_value
            cash_change = change * price
            resulting_weight = target_shares * price / account_total * 100.0
            recommended_action = "trim_specific_shares_review"
            reason = (
                f"Dynamic weight {weight:.4f}% exceeds the {hard_cap:.2f}% hard cap; "
                f"reducing {change} whole share(s) is the minimum current-price scenario at or below the cap."
            )
            trim_condition = (
                f"Review only while refreshed weight remains above {hard_cap:.2f}%; "
                f"at ${price:.2f}, the minimum whole-share scenario reduces {change} share(s)."
            )
        elif (
            default_cap is not None and weight > default_cap + 1e-9
            and valuation_trim_review_required(
                valuation,
                price,
                held_review_policy,
            )
        ):
            change, target_shares = whole_share_reduction(shares, default_cap_value / price)
            target_weight = default_cap
            target_value = default_cap_value
            cash_change = change * price
            resulting_weight = target_shares * price / account_total * 100.0
            recommended_action = "trim_specific_shares_review"
            bull_price = as_float(
                str(valuation["scenario_prices"]["bull"]),
                f"{ticker}.bull_price",
            )
            expected_upside = as_float(
                str(valuation["expected_upside_pct"]),
                f"{ticker}.expected_upside_pct",
            )
            reward_to_risk = as_float(
                str(valuation["reward_to_risk"]),
                f"{ticker}.reward_to_risk",
            )
            reason = (
                f"Dynamic weight {weight:.4f}% exceeds the {default_cap:.2f}% default cap, "
                f"current price ${price:.2f} is above the ${bull_price:.2f} bull scenario, "
                f"the base-scenario gap is {expected_upside:.2f}%, and reward/risk is {reward_to_risk:.2f}; "
                f"reducing {change} whole share(s) is the minimum default-cap review scenario."
            )
            trim_condition = (
                "Human review only while complete valuation remains adverse and the refreshed "
                f"weight remains above {default_cap:.2f}%; this is not an automatic sell rule."
            )
        else:
            pending_research = label in {"hold_pending_research", "exit_review"}
            recommended_action = "hold_pending_research" if pending_research else "hold"
            change = 0
            target_shares = shares
            target_weight = weight
            target_value = value
            cash_change = 0.0
            resulting_weight = weight
            reason = (
                "Research score or an unverified prior exit label requires further evidence review; "
                "no source-bound thesis invalidation is confirmed. Keep shares unchanged."
            ) if pending_research else (
                "No fixed single-stock percentage cap applies. No concentration-only trim is recommended; "
                "any add requires a company-specific supported allocation and its independent current gates."
            ) if hard_cap is None else (
                f"Dynamic weight {weight:.4f}% is at or below the {hard_cap:.2f}% hard cap; "
                "no concentration-only trim is recommended, and no add is recommended today."
            )
            trim_condition = (
                "Review the documented thesis against dated primary evidence before proposing an exit; "
                "a daily price or technical-score change alone is insufficient."
            ) if pending_research else (
                "Reassess on adverse thesis or valuation evidence, a maintained plan's exit condition, "
                "or an aggregate allocation constraint; weight above the retired name cap is not a sell trigger."
            ) if hard_cap is None else (
                f"Reopen trim review only if refreshed weight rises above {hard_cap:.2f}% or independent research evidence weakens."
            )

        if recommended_action in {"exit_review", "trim_specific_shares_review"} and target_shares and change == int(shares) and shares != int(shares):
            reason += " The retained fractional balance requires a separate broker-specific review."
        if recommended_action not in ALLOWED_ACTIONS:
            raise ValueError(f"unsupported C9 action {recommended_action}")
        action_row = {
            "ticker": ticker,
            "asset_role": asset_role,
            "current_shares": format_shares(shares),
            "current_price": f"{price:.2f}",
            "current_value": f"{value:.2f}",
            "current_weight_pct": f"{weight:.4f}",
            "current_label": label,
            "recommended_action": recommended_action,
            "target_weight_pct": f"{target_weight:.4f}",
            "target_value": f"{target_value:.2f}",
            "whole_shares_to_change": str(change),
            "target_shares": format_shares(target_shares),
            "estimated_cash_change": f"{cash_change:.2f}",
            "resulting_weight_pct": f"{resulting_weight:.4f}",
            "holding_horizon": str(position["horizon_class"]),
            "maximum_buy_price": "",
            "trim_price_or_condition": trim_condition,
            "invalidation_price_or_condition": str(position["invalidation_rule"]),
            "recommendation_confidence": packet["recommendation_confidence"],
            "reason": reason,
            "human_confirmation_required": (
                "yes" if recommended_action in {"exit_review", "trim_specific_shares_review", "add_specific_dollars_review"} else "no"
            ),
            "automatic_action_allowed": "no",
        }
        actions.append(action_row)
        reviews.append(
            {
                "priority": "1" if recommended_action in {"exit_review", "trim_specific_shares_review"} else "2",
                "ticker": ticker,
                "asset_role": asset_role,
                "current_weight_pct": f"{weight:.4f}",
                "concentration_status": weight_row["concentration_status"],
                "current_research_score": weight_row["current_research_score"],
                "current_label": label,
                "recommended_action": recommended_action,
                "whole_share_scenario": (
                    f"change={change}; target_shares={format_shares(target_shares)}; resulting_weight_pct={resulting_weight:.4f}"
                ),
                "next_review_condition": trim_condition,
                "human_confirmation_required": (
                "yes" if recommended_action in {"exit_review", "trim_specific_shares_review", "add_specific_dollars_review"} else "no"
            ),
                "automatic_action_allowed": "no",
            }
        )

    actions.sort(key=lambda row: (row["recommended_action"] != "trim_specific_shares_review", -float(row["current_weight_pct"])))
    reviews.sort(key=lambda row: (int(row["priority"]), -float(row["current_weight_pct"])))
    write_csv(EXACT_ACTION_PLAN, actions, ACTION_FIELDS)
    write_csv(REVIEW_QUEUE, reviews, REVIEW_FIELDS)
    append_run_log(
        Path(__file__).name,
        "create_exact_action_plan",
        "complete",
        [ACCOUNT_STATE, CURRENT_POSITIONS, DYNAMIC_WEIGHTS, PORTFOLIO_SUMMARY, C5_PACKETS],
        [EXACT_ACTION_PLAN, REVIEW_QUEUE],
        position_count=len(actions),
        notes="whole_share_scenarios_dynamic=yes; adds_to_current_positions=no; manual_confirmation=action_transitions_only",
    )
    print(f"Equity Research exact action plan complete; position_actions={len(actions)}")


if __name__ == "__main__":
    main()
