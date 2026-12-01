from __future__ import annotations

from equity_naming import report_heading

import json
import math
import subprocess
import sys
from pathlib import Path

from active_config import load_active_config
from account_common import (
    ACCOUNT_STATE,
    CASH_DEPLOYMENT_PLAN,
    C5_PACKETS,
    C9_ALLOCATION_REPORT,
    C9_MEMO,
    C9_NEW_RECOMMENDATIONS,
    C9_POSITION_RECOMMENDATIONS,
    C9_SCORES,
    CURRENT_POSITIONS,
    DYNAMIC_WEIGHTS,
    EXACT_ACTION_PLAN,
    MARKET_SNAPSHOT,
    PORTFOLIO_SUMMARY,
    POST_ACTION_PORTFOLIO,
    REVIEW_QUEUE,
    ROOT,
    TARGET_ALLOCATION_REPORT,
    WEEKLY_DECISION_SUMMARY,
    append_run_log,
    approved_core_tickers,
    is_core_allocation_ticker,
    as_float,
    optional_cap,
    dynamic_candidate_fit,
    load_research_account_state,
    load_active_inhibit,
    load_packets,
    read_csv,
    score_from_packet,
    timestamp,
    write_csv,
    write_text,
)
from household_planning import current_allocation
from portfolio_construction import individual_sizing_decision, remaining_core_floor_cost
from instrument_metadata import is_fund
from build_current_research_baseline import (
    PRICE_UNVERIFIED_ROLE, requested_coverage_tickers, requested_only_price_unverified,
)
from daily_common import canonical_sha256, latest_published_market_session, now_et


SCRIPTS_DIR = Path(__file__).resolve().parent
CHILD_SCRIPTS = [
    SCRIPTS_DIR / "create_account_state.py",
    SCRIPTS_DIR / "calculate_dynamic_weights.py",
    SCRIPTS_DIR / "create_exact_action_plan.py",
    SCRIPTS_DIR / "create_cash_deployment_plan.py",
]
SCORE_FIELDS = [
    "weekly_rank",
    "ticker",
    "asset_role",
    "current_weight_pct",
    "business_quality_score",
    "earnings_revenue_trend_score",
    "valuation_reasonableness_score",
    "catalyst_news_quality_score",
    "technical_entry_discipline_score",
    "portfolio_fit_score",
    "account_aware_conviction_score",
    "holding_horizon_candidate",
    "recommendation_label",
    "recommendation_confidence",
    "concentration_status",
    "portfolio_rule_applied",
    "human_action_required",
    "automatic_action_allowed",
    "score_formula",
]
POSITION_FIELDS = [
    "priority",
    "ticker",
    "current_value",
    "current_price",
    "current_weight_pct",
    "concentration_status",
    "account_aware_conviction_score",
    "recommendation_label",
    "recommended_action",
    "target_weight_pct",
    "target_value",
    "whole_shares_to_change",
    "target_shares",
    "resulting_weight_pct",
    "holding_horizon",
    "trim_price_or_condition",
    "invalidation_price_or_condition",
    "recommendation_confidence",
    "reason",
    "human_confirmation_required",
    "automatic_action_allowed",
    "valuation_bear_price",
    "valuation_base_price",
    "valuation_bull_price",
    "expected_upside_pct",
    "reward_to_risk_estimate",
    "strongest_positive_evidence",
    "strongest_negative_evidence",
    "valuation_source",
    "company_valuation_admission",
    "valuation_method",
    "valuation_horizon",
]
NEW_FIELDS = [
    "weekly_rank",
    "ticker",
    "asset_role",
    "theme",
    "account_aware_conviction_score",
    "portfolio_fit_score",
    "recommendation_confidence",
    "controlled_research_packet_exists",
    "valuation_applicability",
    "expected_upside_pct",
    "reward_to_risk_estimate",
    "weekly_score_pass",
    "confidence_pass",
    "expected_upside_pass",
    "reward_to_risk_pass",
    "entry_discipline_pass",
    "portfolio_fit_pass",
    "resulting_caps_pass",
    "eligibility_label",
    "recommended_action",
    "reason",
    "human_confirmation_required",
    "automatic_action_allowed",
    "current_price",
    "valuation_bear_price",
    "valuation_base_price",
    "valuation_bull_price",
    "maximum_review_price",
    "suggested_whole_shares",
    "suggested_position_pct",
    "sizing_tier",
    "reviewed_allocation",
    "reviewed_allocation_semantic_sha256",
    "capital_budget_basis",
    "small_account_exception_used",
    "gate_blockers",
    "holding_horizon",
    "invalidation_condition",
    "strongest_positive_evidence",
    "strongest_negative_evidence",
    "valuation_source",
    "company_valuation_admission",
    "valuation_method",
    "valuation_horizon",
]

VALUATION_SCENARIO_PATH = (
    ROOT / "04_data" / "equity_research" / "valuation_scenarios.local.json"
)


def price_unverified_score(ticker, packet):
    row = {field: "" for field in SCORE_FIELDS}
    row.update({"ticker": ticker, "asset_role": "individual_stock_candidate",
                "current_weight_pct": "0.0000", "concentration_status": "not_held",
                "holding_horizon_candidate": "unverified", "recommendation_label": "watch_for_price_evidence",
                "recommendation_confidence": "unverified", "portfolio_rule_applied": "current_price_unverified",
                "human_action_required": "no", "automatic_action_allowed": "no",
                "score_formula": "not_computed_current_price_unverified"})
    return row


def price_unverified_recommendation(ticker, packet):
    row = {field: "" for field in NEW_FIELDS}
    row.update({"ticker": ticker, "asset_role": "individual_stock_candidate", "theme": packet["theme"],
                "recommendation_confidence": "unverified", "controlled_research_packet_exists": "yes",
                "valuation_applicability": "current_price_unverified",
                "eligibility_label": "wait_for_more_evidence", "recommended_action": "watch_only",
                "reason": "Owner-requested research is outside current approved market coverage; a current completed close is unverified. No price, conviction score, valuation range or eligible shares supplied.",
                "human_confirmation_required": "no", "automatic_action_allowed": "no",
                "suggested_whole_shares": "0", "suggested_position_pct": "0.0000",
                "sizing_tier": "no_allocation", "small_account_exception_used": "no",
                "gate_blockers": "current_price_unverified,outside_current_approved_market_coverage",
                "holding_horizon": "unverified", "invalidation_condition": packet["exit_or_trim_conditions"],
                "valuation_source": packet.get("primary_source_url", "")})
    row.update({field: "no" for field in NEW_FIELDS if field.endswith("_pass")})
    return row


def reviewed_allocation_semantics(plan: dict) -> dict:
    """Retain investment meaning, excluding clock-only plan renewals."""
    allocation = plan.get("reviewed_allocation") or {}
    if not allocation:
        return {}
    return {"role": plan.get("role"), "strategy_horizon": plan.get("strategy_horizon"),
            "purpose": plan.get("purpose"),
            "reviewed_allocation": {key: value for key, value in allocation.items()
                                    if key != "reviewed_at"}}


def etf_research_recommendation(ticker, packet, score, market_row):
    """A fund research route cannot inherit company earnings or stock sizing."""
    row = {field: "" for field in NEW_FIELDS}
    row.update(ticker=ticker, asset_role="etf_research_candidate", theme=packet["theme"],
        weekly_rank=score["weekly_rank"], account_aware_conviction_score=score["account_aware_conviction_score"],
        portfolio_fit_score=score["portfolio_fit_score"], recommendation_confidence="unverified",
        controlled_research_packet_exists="yes", valuation_applicability="not_applicable_etf",
        eligibility_label="wait_for_etf_strategy_review", recommended_action="watch_only",
        reason="Fund research requires verified mandate, holdings overlap, fees and an adopted allocation route. Company EV/revenue, issuer earnings incorporation and stock sizing do not apply. No additional fund allocation is authorized.",
        human_confirmation_required="no", automatic_action_allowed="no",
        current_price=market_row.get("last_price", ""), suggested_whole_shares="0",
        suggested_position_pct="0.0000", sizing_tier="no_allocation", small_account_exception_used="no",
        gate_blockers="etf_allocation_strategy_review_required", holding_horizon="unverified",
        invalidation_condition="No entry before a sourced fund review and an adopted allocation route.")
    row.update({field: "no" for field in NEW_FIELDS if field.endswith("_pass")})
    return row


def rank_candidate_budget_rows(rows: list[dict]) -> list[dict]:
    """Allocate new capital by evidence score, without a held-name preference."""
    def key(row: dict) -> tuple:
        try:
            score = float(row.get("account_aware_conviction_score", ""))
            if not math.isfinite(score):
                raise ValueError("nonfinite_candidate_score")
        except (TypeError, ValueError):
            return (True, 0.0, row.get("ticker", ""))
        return (False, -score, row.get("ticker", ""))
    return sorted(rows, key=key)


def shared_candidate_budget(*, policy: dict, core_plan: dict, account_total: float,
                            deployable_cash: float, active_weight_pct: float,
                            current_core_value: float, stock_committed_value: float,
                            core_unit_price: float | None = None,
                            core_unit_prices: list[float] | None = None) -> dict:
    """Reserve actual eligible core whole shares and prior ranked research buys.

    This is a shared proposal budget, not a cash reserve or an assumed fill.
    An ineligible core plan contributes no commitment; the strategic core floor
    still protects remaining capital independently of whether a draft qualifies.
    """
    core_commitment = (float(core_plan.get("planned_amount", 0) or 0)
                       if core_plan.get("status") == "selected_review" else 0.0)
    values = (account_total, deployable_cash, active_weight_pct, current_core_value,
              stock_committed_value, core_commitment)
    if (not all(math.isfinite(value) for value in values) or core_commitment < 0
            or account_total <= 0 or min(deployable_cash, current_core_value, stock_committed_value) < 0
            or core_commitment + stock_committed_value > deployable_cash + 1e-8):
        raise ValueError("shared_candidate_budget_invalid")
    remaining = max(0.0, deployable_cash - core_commitment - stock_committed_value)
    effective_core = current_core_value + core_commitment
    core_gap = remaining_core_floor_cost(account_total=account_total,
        current_core_value=effective_core, core_minimum_pct=float(policy.get("core_minimum_pct", 0)),
        core_unit_price=core_unit_price, core_unit_prices=core_unit_prices)
    return {"deployable_cash": remaining,
            "active_weight_pct": active_weight_pct + stock_committed_value / account_total * 100,
            "current_core_value": effective_core,
            "core_tranche_budget": core_commitment,
            "stock_committed_value": stock_committed_value,
            "core_unit_price": core_unit_price,
            "core_unit_prices": core_unit_prices,
            "remaining_core_floor_cost": core_gap,
            "spendable_after_core_floor": max(0.0, remaining - core_gap)}


def run_children() -> None:
    for script in CHILD_SCRIPTS:
        result = subprocess.run(
            [sys.executable, str(script)],
            cwd=script.parents[2],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
        if result.returncode != 0:
            raise RuntimeError(f"C9 child stage failed safely: {script.name}")


def main() -> None:
    inhibit = load_active_inhibit()
    maintenance_active = inhibit.get("active") is True
    run_children()
    account = load_research_account_state()
    construction_policy = load_active_config()["account"]
    from reviewed_allocation import current_allocations
    allocation_reviews = current_allocations(ROOT, now_et())
    valuation_payload = json.loads(VALUATION_SCENARIO_PATH.read_text(encoding="utf-8"))
    valuation_by_ticker = {
        row["ticker"]: row for row in valuation_payload.get("records", [])
        if isinstance(row, dict) and row.get("ticker")
    }
    packets = load_packets()
    weights = {row["ticker"]: row for row in read_csv(DYNAMIC_WEIGHTS)}
    actions = {row["ticker"]: row for row in read_csv(EXACT_ACTION_PLAN)}
    summary_rows = read_csv(PORTFOLIO_SUMMARY)
    if len(summary_rows) != 1:
        raise ValueError("C9 portfolio summary must contain one row")
    summary = summary_rows[0]
    market_by_ticker = {
        row["ticker"].strip().upper(): row
        for row in read_csv(MARKET_SNAPSHOT)
        if row.get("ticker", "").strip()
    }
    cash_plans = read_csv(CASH_DEPLOYMENT_PLAN)
    core_plans = {row["ticker_or_category"]: row for row in cash_plans
                  if row.get("asset_role") == "core_allocation" and row.get("ticker_or_category") in approved_core_tickers()}
    selected_core_plans = [row for row in core_plans.values() if row.get("status") == "selected_review"]
    if len(selected_core_plans) > 1:
        raise ValueError("duplicate_shared_core_tranche")
    shared_core_plan = next(iter(selected_core_plans), {})
    core_plan = shared_core_plan or next(iter(core_plans.values()), {})
    active_weight = as_float(summary["current_active_stock_weight_pct"], "current_active_stock_weight_pct")
    requested = requested_coverage_tickers()
    expected_session = latest_published_market_session(now_et()).isoformat()
    household = current_allocation(ROOT, now_et(), summary, market_by_ticker.values(), expected_session)
    allocation_total = float(summary["account_total_value"])
    allocation_core = float(summary["current_core_value"])
    allocation_stocks = float(summary["current_active_stock_value"])
    secondary_positions = {}
    household_error = household.get("reason") if household else None
    if household and not household_error:
        allocation_total = float(household["total"])
        allocation_core = float(household["core"])
        allocation_stocks = float(household["stocks"])
        active_weight = allocation_stocks / allocation_total * 100
        secondary_positions = household["moomoo_positions"]
    if household_error:
        shared_core_plan = {}
    price_unverified = set()

    scored: list[dict[str, str]] = []
    for ticker, packet in packets.items():
        if packet.get("research_role") == PRICE_UNVERIFIED_ROLE:
            if not requested_only_price_unverified(ticker, held=set(weights), requested=requested,
                                                  market_row=market_by_ticker.get(ticker, {}), expected_session=expected_session):
                raise ValueError(f"invalid research-only price-unverified scope for {ticker}")
            price_unverified.add(ticker)
            scored.append(price_unverified_score(ticker, packet))
            continue
        if ticker in weights:
            weight_row = weights[ticker]
            role = "current_position"
            weight = weight_row["current_weight_pct"]
            fit = as_float(weight_row["portfolio_fit_score"], f"{ticker}.portfolio_fit_score")
            score = as_float(weight_row["current_research_score"], f"{ticker}.current_research_score")
            label = weight_row["current_recommendation_label"]
            concentration = weight_row["concentration_status"]
            rule = (
                "core_allocation_policy"
                if weight_row.get("asset_role") == "core_allocation"
                else "dynamic_single_stock_weight_and_current_research"
            )
        elif is_core_allocation_ticker(ticker):
            role = "core_allocation_candidate"
            weight = "0.0000"
            fit = 9.0
            score = score_from_packet(packet, fit)
            label = "core_allocation_candidate"
            concentration = "separate_core_sleeve"
            rule = "separate_core_allocation_policy"
        else:
            role = ("etf_research_candidate" if packet.get("research_role") == "etf_research_candidate"
                    else "individual_stock_candidate")
            weight = "0.0000"
            fit = dynamic_candidate_fit(packet["theme"], active_weight, account)
            score = score_from_packet(packet, fit)
            label = "wait_for_more_evidence"
            concentration = "not_held"
            rule = "eligibility_evidence_incomplete"
        scored.append(
            {
                "weekly_rank": "",
                "ticker": ticker,
                "asset_role": role,
                "current_weight_pct": weight,
                "business_quality_score": packet["business_quality_score"],
                "earnings_revenue_trend_score": packet["earnings_revenue_trend_score"],
                "valuation_reasonableness_score": packet["valuation_reasonableness_score"],
                "catalyst_news_quality_score": packet["catalyst_news_quality_score"],
                "technical_entry_discipline_score": packet["technical_entry_discipline_score"],
                "portfolio_fit_score": f"{fit:.1f}",
                "account_aware_conviction_score": f"{score:.2f}",
                "holding_horizon_candidate": packet["holding_horizon_candidate"],
                "recommendation_label": label,
                "recommendation_confidence": packet["recommendation_confidence"],
                "concentration_status": concentration,
                "portfolio_rule_applied": rule,
                "human_action_required": (
                    "yes" if label in {"exit_review", "trim_review", "add_review"} else "no"
                ),
                "automatic_action_allowed": "no",
                "score_formula": "0.25*business+0.20*earnings+0.15*valuation+0.15*catalyst+0.15*technical+0.10*dynamic_portfolio_fit",
            }
        )
    role_order = {"current_position": 0, "core_allocation_candidate": 1, "individual_stock_candidate": 2,
                  "etf_research_candidate": 3}
    scored.sort(key=lambda row: (3 if row["ticker"] in price_unverified else role_order[row["asset_role"]],
                                -float(row["account_aware_conviction_score"]) if row["ticker"] not in price_unverified else 0,
                                row["ticker"]))
    for rank, row in enumerate(scored, start=1):
        row["weekly_rank"] = str(rank) if row["ticker"] not in price_unverified else ""
    write_csv(C9_SCORES, scored, SCORE_FIELDS)

    score_by_ticker = {row["ticker"]: row for row in scored}
    position_rows: list[dict[str, str]] = []
    for priority, action in enumerate(
        sorted(actions.values(), key=lambda row: (row["recommended_action"] != "trim_specific_shares_review", -float(row["current_weight_pct"]))),
        start=1,
    ):
        ticker = action["ticker"]
        score = score_by_ticker[ticker]
        valuation = valuation_by_ticker.get(ticker, {})
        prices = valuation.get("scenario_prices", {})
        position_rows.append(
            {
                "priority": str(priority),
                "ticker": ticker,
                "current_value": action["current_value"],
                "current_price": action["current_price"],
                "current_weight_pct": action["current_weight_pct"],
                "concentration_status": weights[ticker]["concentration_status"],
                "account_aware_conviction_score": score["account_aware_conviction_score"],
                "recommendation_label": score["recommendation_label"],
                "recommended_action": action["recommended_action"],
                "target_weight_pct": action["target_weight_pct"],
                "target_value": action["target_value"],
                "whole_shares_to_change": action["whole_shares_to_change"],
                "target_shares": action["target_shares"],
                "resulting_weight_pct": action["resulting_weight_pct"],
                "holding_horizon": action["holding_horizon"],
                "trim_price_or_condition": action["trim_price_or_condition"],
                "invalidation_price_or_condition": action["invalidation_price_or_condition"],
                "recommendation_confidence": action["recommendation_confidence"],
                "reason": action["reason"],
                "human_confirmation_required": action["human_confirmation_required"],
                "automatic_action_allowed": "no",
                "valuation_bear_price": str(prices.get("bear", "")),
                "valuation_base_price": str(prices.get("base", "")),
                "valuation_bull_price": str(prices.get("bull", "")),
                "expected_upside_pct": str(valuation.get("expected_upside_pct", "")),
                "reward_to_risk_estimate": "" if valuation.get("reward_to_risk") is None else str(valuation["reward_to_risk"]),
                "strongest_positive_evidence": valuation.get("strongest_positive_evidence", ""),
                "strongest_negative_evidence": valuation.get("strongest_negative_evidence", ""),
                "valuation_source": valuation.get("fundamental_source_url", ""),
                "company_valuation_admission": json.dumps(valuation.get("company_model_admission", {}), sort_keys=True),
                "valuation_method": valuation.get("metric_interpretation", {}).get("method_status", ""),
                "valuation_horizon": valuation.get("metric_interpretation", {}).get("horizon", ""),
            }
        )
    write_csv(C9_POSITION_RECOMMENDATIONS, position_rows, POSITION_FIELDS)

    new_rows: list[dict[str, str]] = []
    stock_committed_value = 0.0
    deployable_cash = as_float(summary["deployable_cash"], "deployable_cash")
    account_total = allocation_total
    if household_error:
        deployable_cash = 0.0
    default_cap_pct = optional_cap(account["single_stock_default_cap_pct"], "single_stock_default_cap_pct")
    active_hard_pct = as_float(account["active_stock_hard_cap_pct"], "active_stock_hard_cap_pct")
    core_unit_prices = [as_float(market_by_ticker[t]["last_price"], f"{t}.core_floor_unit_price")
                        for t in approved_core_tickers() if is_core_allocation_ticker(t)
                        and market_by_ticker.get(t, {}).get("data_quality_label") == "ok"
                        and market_by_ticker[t].get("market_session_date") == expected_session
                        and market_by_ticker[t].get("data_timestamp") and market_by_ticker[t].get("data_source")
                        and float(market_by_ticker[t].get("last_price", 0) or 0) > 0]
    for score in rank_candidate_budget_rows(scored):
        ticker = score["ticker"]
        if ticker in price_unverified:
            new_rows.append(price_unverified_recommendation(ticker, packets[ticker]))
            continue
        if (packets[ticker].get("research_role") == "etf_research_candidate"
                or (is_fund(ticker, root=ROOT) and not is_core_allocation_ticker(ticker))):
            new_rows.append(etf_research_recommendation(ticker, packets[ticker], score,
                                                      market_by_ticker.get(ticker, {})))
            continue
        is_core = is_core_allocation_ticker(ticker)
        packet = packets[ticker]
        valuation = valuation_by_ticker.get(ticker, {})
        prices = valuation.get("scenario_prices", {}) if valuation.get("status") == "complete" else {}
        market_row = market_by_ticker.get(ticker, {})
        current_price = as_float(
            str(valuation.get("current_price") or market_row.get("last_price") or 0),
            f"{ticker}.current_price",
        )
        expected_upside = as_float(str(valuation.get("expected_upside_pct", 0) or 0), f"{ticker}.expected_upside_pct")
        reward_to_risk = as_float(str(valuation.get("reward_to_risk", 0) or 0), f"{ticker}.reward_to_risk")
        base_price = as_float(str(prices.get("base", 0) or 0), f"{ticker}.base_price")
        entry_score = as_float(packet["technical_entry_discipline_score"], f"{ticker}.technical")
        allocation_plan = allocation_reviews.get(ticker, {})
        allocation_review = allocation_plan.get("reviewed_allocation", {})
        allocation_semantics = reviewed_allocation_semantics(allocation_plan)
        budget = shared_candidate_budget(
            policy=construction_policy, core_plan=shared_core_plan, account_total=account_total,
            deployable_cash=deployable_cash, active_weight_pct=active_weight,
            current_core_value=allocation_core,
            stock_committed_value=stock_committed_value,
            core_unit_prices=core_unit_prices,
        )
        # Both the close-based projection and a higher admitted entry ceiling
        # must fit. The final adapter separately validates the actual entry.
        sizing_price = max(current_price, float(allocation_review.get("maximum_entry_price", 0) or 0))
        sizing = individual_sizing_decision(
            policy=construction_policy,
            valuation_complete=valuation.get("status") == "complete",
            score=float(score["account_aware_conviction_score"]),
            confidence=score["recommendation_confidence"],
            expected_upside_pct=expected_upside,
            reward_to_risk=reward_to_risk,
            entry_score=entry_score,
            portfolio_fit_score=float(score["portfolio_fit_score"]),
            current_price=sizing_price,
            account_total=account_total,
            deployable_cash=budget["deployable_cash"],
            active_weight_pct=budget["active_weight_pct"],
            active_hard_cap_pct=active_hard_pct,
            single_stock_default_cap_pct=default_cap_pct,
            reviewed_target_pct=allocation_review.get("target_position_pct"),
            current_position_value=float(weights.get(ticker, {}).get("current_value", 0) or 0) + float(secondary_positions.get(ticker, 0)),
            current_core_value=budget["current_core_value"],
            core_unit_prices=core_unit_prices,
        )
        gate_results = sizing["gate_results"]
        weekly_pass = bool(gate_results["score"])
        confidence_pass = bool(gate_results["confidence"])
        entry_pass = bool(gate_results["entry"])
        fit_pass = bool(gate_results["portfolio_fit"])
        expected_upside_pass = bool(gate_results["upside"])
        reward_to_risk_pass = bool(gate_results["reward_to_risk"])
        suggested_whole_shares = int(sizing["suggested_whole_shares"])
        suggested_position_pct = suggested_whole_shares * current_price / account_total * 100
        caps_pass = suggested_whole_shares >= 1
        sizing_tier = str(sizing["sizing_tier"])
        maximum_review_price = (
            base_price
            / (1.0 + float(construction_policy["candidate_sizing_tiers"][-1]["minimum_expected_upside_pct"]) / 100.0)
            if base_price > 0
            else 0.0
        )
        if valuation.get("company_model_admission"):
            minimum_rr = min(float(t["minimum_reward_to_risk"]) for t in construction_policy["candidate_sizing_tiers"])
            bear_price = as_float(str(prices.get("bear", 0)), f"{ticker}.bear_price")
            maximum_review_price = min(maximum_review_price, (base_price + minimum_rr * bear_price)/(1 + minimum_rr))
            maximum_review_price = math.floor(maximum_review_price * 100)/100
        if is_core:
            core_plan = core_plans.get(ticker, {})
            core_status = "not_selected" if household_error else core_plan.get("status", "not_selected")
            suggested_whole_shares = 0 if household_error else int(core_plan.get("planned_shares", "0") or 0)
            suggested_position_pct = as_float(
                core_plan.get("core_weight_after", "0") or "0",
                f"{ticker}.core_weight_after",
            )
            sizing_tier = core_plan.get("sizing_tier", "no_allocation")
            maximum_review_price = current_price
            eligibility_label = (
                "eligible_core_starter_review"
                if core_status == "selected_review"
                else "core_review_blocked_maintenance"
                if core_status == "blocked_maintenance"
                else "wait_for_core_entry"
            )
            action = (
                "core_allocation_tranche_review"
                if core_status in {"selected_review", "blocked_maintenance"}
                else "watch_only"
            )
            reason = (
                "Approved index-core fund valuation is not an individual-company EV/revenue exercise. "
                f"The separate core policy produced status={core_status}, {suggested_whole_shares} whole share(s), "
                f"and a resulting core weight of {suggested_position_pct:.4f}%. "
                + core_plan.get("reason", "")
            )
            resulting_caps_pass = "yes" if suggested_whole_shares >= 1 else "no"
            gate_blockers = ",".join(
                part.strip()
                for part in core_plan.get("reason", "").partition("Failed gates:")[2].rstrip(".").split(",")
                if part.strip() and part.strip() != "none"
            )
            if household_error:
                gate_blockers = household_error
            valuation_applicability = "not_applicable_broad_market_etf"
        elif suggested_whole_shares >= 1:
            stock_committed_value += suggested_whole_shares * sizing_price
            eligibility_label = "eligible_buy_review"
            action = "eligible_buy_review"
            reason = (
                f"The {sizing_tier} gates pass with a base-scenario gap of {expected_upside:.2f}%, "
                f"reward/risk {reward_to_risk:.2f}, and a {suggested_whole_shares}-share scenario is "
                f"{suggested_position_pct:.4f}% of the account. The proposal shares a bounded budget "
                "with the eligible core tranche and higher-ranked stock proposals; "
                "this is no cash reserve or assumed fill. Independent human review is required."
            )
            resulting_caps_pass = "yes"
            gate_blockers = ""
            valuation_applicability = "applicable_company_specific_valuation" if valuation.get("company_model_admission") else "applicable_company_ev_to_revenue"
        else:
            eligibility_label = "wait_for_more_evidence"
            action = "watch_only"
            failed = list(sizing["failed_gates"]) + ([household_error] if household_error else [])
            failed.extend(valuation.get("input_limitations", []) if any(str(x).startswith("company_model_admission_unverified:")
                          for x in valuation.get("input_limitations", [])) else [])
            if failed == ["whole_share_affordability"] and all(gate_results.values()):
                failed = ["shared_capital_or_allocation_budget_below_one_share"]
            reason = ("Current evidence passed but the reviewed target/shared capital budget cannot fund another whole share: "
                      if failed == ["shared_capital_or_allocation_budget_below_one_share"] else
                      "Deterministic purchase-review gates not all satisfied: ") + ",".join(failed or ["valuation_incomplete"])
            resulting_caps_pass = "yes" if caps_pass else "no"
            gate_blockers = ",".join(failed)
            valuation_applicability = "applicable_company_specific_valuation" if valuation.get("company_model_admission") else "applicable_company_ev_to_revenue"
        new_rows.append(
            {
                "weekly_rank": score["weekly_rank"],
                "ticker": ticker,
                "asset_role": "core_allocation_candidate" if is_core else score["asset_role"],
                "theme": packet["theme"],
                "account_aware_conviction_score": score["account_aware_conviction_score"],
                "portfolio_fit_score": score["portfolio_fit_score"],
                "recommendation_confidence": score["recommendation_confidence"],
                "controlled_research_packet_exists": "yes",
                "valuation_applicability": valuation_applicability,
                "expected_upside_pct": f"{expected_upside:.2f}" if valuation.get("status") == "complete" else "",
                "reward_to_risk_estimate": f"{reward_to_risk:.2f}" if valuation.get("status") == "complete" and valuation.get("reward_to_risk") is not None else "",
                "weekly_score_pass": "yes" if weekly_pass else "no",
                "confidence_pass": "yes" if confidence_pass else "no",
                "expected_upside_pass": "yes" if expected_upside_pass else "no",
                "reward_to_risk_pass": "yes" if reward_to_risk_pass else "no",
                "entry_discipline_pass": "yes" if entry_pass else "no",
                "portfolio_fit_pass": "yes" if fit_pass else "no",
                "resulting_caps_pass": resulting_caps_pass,
                "eligibility_label": eligibility_label,
                "recommended_action": action,
                "reason": reason,
                "human_confirmation_required": (
                    "yes"
                    if eligibility_label in {"eligible_buy_review", "eligible_core_starter_review"}
                    else "no"
                ),
                "automatic_action_allowed": "no",
                "current_price": f"{current_price:.2f}" if current_price > 0 else "",
                "valuation_bear_price": str(prices.get("bear", "")),
                "valuation_base_price": str(prices.get("base", "")),
                "valuation_bull_price": str(prices.get("bull", "")),
                "maximum_review_price": f"{maximum_review_price:.2f}" if maximum_review_price > 0 else "",
                "suggested_whole_shares": str(suggested_whole_shares) if suggested_whole_shares else "0",
                "suggested_position_pct": f"{suggested_position_pct:.4f}",
                "sizing_tier": sizing_tier,
                "reviewed_allocation": json.dumps(allocation_review, sort_keys=True) if allocation_review else "",
                "reviewed_allocation_semantic_sha256": canonical_sha256(allocation_semantics) if allocation_semantics else "",
                "capital_budget_basis": json.dumps(budget, sort_keys=True),
                "small_account_exception_used": (
                    "yes" if sizing.get("small_account_exception_used") else "no"
                ),
                "gate_blockers": gate_blockers,
                "holding_horizon": packet["holding_horizon_candidate"],
                "invalidation_condition": packet["exit_or_trim_conditions"],
                "strongest_positive_evidence": valuation.get("strongest_positive_evidence", ""),
                "strongest_negative_evidence": valuation.get("strongest_negative_evidence", ""),
                "valuation_source": valuation.get("fundamental_source_url", ""),
                "company_valuation_admission": json.dumps(valuation.get("company_model_admission", {}), sort_keys=True),
                "valuation_method": valuation.get("metric_interpretation", {}).get("method_status", ""),
                "valuation_horizon": valuation.get("metric_interpretation", {}).get("horizon", ""),
            }
        )
    write_csv(C9_NEW_RECOMMENDATIONS, new_rows, NEW_FIELDS)

    eligible_individual = [
        row
        for row in new_rows
        if row["asset_role"] != "core_allocation_candidate" and row["eligibility_label"] == "eligible_buy_review"
    ]
    core_plan = shared_core_plan or next(iter(core_plans.values()), {})
    review_date = cash_plans[0]["planned_review_date"]
    core_recommendations = [row for row in new_rows if row["asset_role"] == "core_allocation_candidate"]
    core_recommendation = next((row for row in core_recommendations
        if row["ticker"] == shared_core_plan.get("ticker_or_category")), core_recommendations[0])
    post_action_rows = read_csv(POST_ACTION_PORTFOLIO)
    selected_post_action = next(
        row for row in post_action_rows
        if row["scenario"] == "after_position_and_core_reviews"
    )
    invested_pct = 100.0 - as_float(summary["current_cash_pct"], "current_cash_pct")
    underdeployment_threshold = as_float(
        construction_policy["underdeployment_review_invested_pct_below"],
        "underdeployment_review_invested_pct_below",
    )
    action_lines = [
        f"- {row['ticker']}: ${float(row['current_value']):.2f}, {float(row['current_weight_pct']):.4f}%, "
        f"{row['recommended_action']}; target {float(row['target_weight_pct']):.4f}% / ${float(row['target_value']):.2f}; "
        f"whole shares to change {row['whole_shares_to_change']}."
        for row in position_rows
    ]
    memo_lines = [
        report_heading("account_memo"),
        "",
        "Baseline diagnostic calculation only. Current maintained instructions and unresolved states are in 04_research/company_research/daily_decision.md and 08_reviews/current/maintained_plans.local.md. These quantities do not supersede those plans or renew expired orders.",
        "",
        f"Generated: `{timestamp()}`",
        "",
        "## Account State",
        "",
        f"- Allocation planning total: `${allocation_total:.2f}`.",
        f"- Reported cash: `${float(summary['cash_available']):.2f}` (`{float(summary['current_cash_pct']):.4f}%`).",
        f"- Active-stock sleeve: `${allocation_stocks:.2f}` (`{active_weight:.4f}%`), status `{summary['active_stock_status']}`.",
        f"- Core sleeve currently recorded: `${allocation_core:.2f}`.",
        f"- Invested capital: `${float(summary['current_holdings_value']):.2f}` (`{invested_pct:.4f}%`); underdeployment review threshold `{underdeployment_threshold:.2f}%`.",
        f"- Cash/holding reconciliation difference: `${float(summary['reconciliation_difference']):.2f}` (`{summary['reconciliation_status']}`).",
        "",
        "## Baseline Position Diagnostics",
        "",
        *action_lines,
        "",
        "Every held position was recalculated independently. A trim/exit scenario now flows into a complete post-action cash and allocation review.",
        "",
        "## Core and Cash",
        "",
        (
            f"Current core conclusion: `{core_recommendation['eligibility_label']}`; "
            f"whole-share example `{core_recommendation['suggested_whole_shares']}` {core_recommendation['ticker']} at the "
            f"quality-ok close `${core_recommendation['current_price']}` (about "
            f"`{core_recommendation['suggested_position_pct']}%`). Individual-company EV/revenue "
            "valuation is explicitly not applicable to approved index-core funds; the shared SPY + QQQM core policy "
            "uses allocation gap, market quality, entry discipline, range position, reserve, and whole-share feasibility."
        ),
        f"Cash rationale: {next(iter(core_plans.values()), {}).get('cash_rationale', '')}",
        *[f"- {t}: {p.get('status')}; {p.get('planned_shares', 0)} proposed shares. {p.get('reason', '')}" for t, p in core_plans.items()],
        "",
        "## New Individual Stocks",
        "",
        f"Eligible individual-stock purchase reviews: `{len(eligible_individual)}`. All candidates remain visible; qualified proposals compete by descending evidence score and ticker tie-break, without a held-name preference, for shared cash and aggregate stock room. Every scenario remains research-only and requires independent human confirmation.",
        "Evidence thresholds do not assign fixed position sizes. Current company-specific reviewed allocations determine desired sizes; shared capital and the core floor bound whole shares. Incomplete valuation, inadequate reward/risk, missing size rationale or exhausted capital can still produce zero allocation.",
        "",
        "## Hypothetical Baseline Portfolio",
        "",
        f"- Hypothetical active stocks: `${float(selected_post_action['resulting_active_value']):.2f}` (`{float(selected_post_action['active_weight_pct']):.4f}%`).",
        f"- Hypothetical core: `${float(selected_post_action['resulting_core_value']):.2f}` (`{float(selected_post_action['core_weight_pct']):.4f}%`).",
        f"- Hypothetical retained cash: `${float(selected_post_action['resulting_cash']):.2f}` (`{float(selected_post_action['cash_weight_pct']):.4f}%`).",
        f"- Why cash remains: {selected_post_action['retained_cash_reason']}",
        "",
        "## Next Review",
        "",
        f"Next planned daily review: `{review_date}`.",
        "",
        "HOLD and WATCH require no routine human confirmation. Any portfolio-action transition remains a research plan requiring independent human review. Automatic action is prohibited.",
    ]
    write_text(C9_MEMO, "\n".join(memo_lines) + "\n")

    allocation_rows = read_csv(TARGET_ALLOCATION_REPORT)
    allocation_lines = [
        report_heading("allocation_report"),
        "",
        "Baseline diagnostic calculation only. Current maintained instructions and unresolved states are in 04_research/company_research/daily_decision.md and 08_reviews/current/maintained_plans.local.md. These quantities do not supersede those plans or renew expired orders.",
        "",
        f"Generated: `{timestamp()}`",
        "",
        "| Role | Current Value | Current Weight | Target Weight | Target Value | Status |",
        "| --- | ---: | ---: | ---: | ---: | --- |",
    ]
    for row in allocation_rows:
        allocation_lines.append(
            f"| {row['asset_role']} | ${float(row['current_value']):.2f} | {float(row['current_weight_pct']):.4f}% | "
            f"{float(row['target_weight_pct']):.2f}% | ${float(row['target_value']):.2f} | {row['policy_status']} |"
        )
    allocation_lines.extend(
        [
            "",
            (
                "The broad-core minimum is a planning floor, not a ceiling or a forced purchase. "
                f"Current whole-share core status is `{core_plan.get('status', 'not_selected')}`; "
                "the zero-reserve policy, actual cash, freshness, entry, and human-confirmation gates remain binding."
            ),
        ]
    )
    write_text(C9_ALLOCATION_REPORT, "\n".join(allocation_lines) + "\n")

    weekly_lines = [
        report_heading("decision_summary"),
        "",
        "Baseline diagnostic calculation only. Current maintained instructions and unresolved states are in 04_research/company_research/daily_decision.md and 08_reviews/current/maintained_plans.local.md. These quantities do not supersede those plans or renew expired orders.",
        "",
        f"Generated: `{timestamp()}`",
        "",
        f"- Primary scenario: `c9_account_aware_manual_review`.",
        f"- Allocation planning total: `${allocation_total:.2f}`.",
        f"- Current cash: `${float(summary['cash_available']):.2f}` (`{float(summary['current_cash_pct']):.4f}%`).",
        f"- Current active-stock sleeve: `${allocation_stocks:.2f}` (`{active_weight:.4f}%`).",
        f"- Capital-deployment decision: `{core_recommendation['eligibility_label']}`; proposed whole shares `{core_recommendation['suggested_whole_shares']}`.",
        f"- Post-review retained cash: `${float(selected_post_action['resulting_cash']):.2f}` (`{float(selected_post_action['cash_weight_pct']):.4f}%`).",
        f"- New eligible individual-stock count: `{len(eligible_individual)}`.",
        f"- Next review date: `{review_date}`.",
        "",
        "## Baseline Current-Position Calculation",
        "",
        *action_lines,
        "",
        (
            "No transaction is automatic. "
            + (
                "Maintenance inhibit remains active. "
                if maintenance_active
                else "The active workflow is eligible only through the separate daily sender. "
            )
            + "This C9 refresh sent no email."
        ),
    ]
    write_text(WEEKLY_DECISION_SUMMARY, "\n".join(weekly_lines) + "\n")

    outputs = [
        C9_SCORES,
        C9_POSITION_RECOMMENDATIONS,
        C9_NEW_RECOMMENDATIONS,
        C9_MEMO,
        C9_ALLOCATION_REPORT,
        WEEKLY_DECISION_SUMMARY,
    ]
    append_run_log(
        Path(__file__).name,
        "regenerate_account_aware_portfolio_outputs",
        "complete",
        [ACCOUNT_STATE, CURRENT_POSITIONS, MARKET_SNAPSHOT, C5_PACKETS, DYNAMIC_WEIGHTS, EXACT_ACTION_PLAN],
        outputs,
        position_count=len(position_rows),
        notes=(
            f"eligible_individual_count={len(eligible_individual)}; core_separate=yes; "
            "stored_position_pct_current_truth=no; no_email=yes"
        ),
    )
    print(
        "Equity Research portfolio regeneration complete; "
        f"positions={len(position_rows)}; individual_eligible={len(eligible_individual)}"
    )


if __name__ == "__main__":
    main()
