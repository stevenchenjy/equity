"""Compare admitted company cases at one close without creating an order.

Dollar outcomes are matched conditional sensitivities, never probabilities or
calibrated returns. Only the capital adapter can size a conditional order.
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation, ROUND_CEILING

from daily_common import canonical_sha256, last_completed_market_session
from investment_plans import stamp
from reviewed_allocation import validate_allocation
from workflow_integrity import company_review_complete

SCHEMA = "equity_portfolio_comparison_v1"
SCENARIOS = ("bear", "base", "bull")
REVIEW_OUTCOMES = {"mixed_tradeoff", "review_required"}
SCENARIO_POLICY = ("The current policy requires a switch to improve all three scenarios after costs. "
                   "A split or tie requires review. Weigh downside tolerance and the evidence for each scenario. "
                   "Scenario probabilities are unknown.")
# Proposed review stress, not observed brokerage costs or a policy threshold.
COST = Decimal("0.005")
CENT = Decimal(".01")


def amount(value):
    result = Decimal(str(value))
    if not result.is_finite() or result < 0:
        raise ValueError("invalid_portfolio_amount")
    return result


def usd(value):
    return float(value.quantize(CENT)) or 0.0


def shares(value):
    return f"{value:g} share" + ("" if value == 1 else "s")


def investment_cases(decision, rows, current):
    """Read the existing validated thesis + model projection before any sizing."""
    horizon = decision.get("long_horizon_research", {})
    views = {**horizon.get("views", {}), **horizon.get("candidate_views", {})}
    gate = decision.get("market_gate", {})
    session = gate.get("expected_market_session")
    marked = (gate.get("passed") is True and session == gate.get("observed_market_session", session)
              and session == last_completed_market_session(current).isoformat())
    cases = {}
    for row in rows:
        ticker = row["ticker"]
        if ticker in {"SPY", "QQQM"}:
            continue
        view = views.get(ticker, {})
        review = view.get("review_record") or {}
        research = row.get("research_case") or {}
        missing = list(research.get("pending_requirements", []))
        if not marked:
            missing.append("current_completed_close_unverified")
        elif research.get("reference_close") != session:
            missing.append("company_model_reference_close_missing_or_mismatched")
        if not company_review_complete(view) or research.get("review_status") != "current":
            missing.extend(view.get("reopen_reasons", []))
            missing.append("company_review_incomplete_or_due")
        if (research.get("model_admission_status") != "admitted_current"
                or not research.get("model_sha256") or not review.get("record_sha256")
                or research.get("review_id") != review.get("review_id")
                or research.get("ticker") != ticker):
            missing.append("current_source_bound_model_required")
        if not research.get("countercase") or not review.get("invalidation_conditions"):
            missing.append("countercase_or_reversal_evidence_missing")
        if (not research.get("horizon") or research["horizon"] == "Reviewed source-bound scenario horizon"):
            missing.append("explicit_model_horizon_required")
        try:
            if not stamp(research["reviewed_at"]) <= current < stamp(research["next_review_at"]):
                missing.append("review_outside_validity")
            price = amount(research["reference_price"])
            minimum = amount(research["minimum_reward_to_risk"])
            bear, base, bull = (amount(research["scenario_prices"][key]) for key in SCENARIOS)
            if not (price > 0 and bear < base <= bull):
                raise ValueError
        except (KeyError, TypeError, ValueError, InvalidOperation):
            missing.append("current_price_and_three_ordered_scenarios_required")
        loss = ((review.get("research_method") or {}).get("loss_analysis") or {})
        case = dict(ticker=ticker, judgment="incomplete", blockers=sorted(set(missing)),
                    business_case_status=view.get("business_case_status"),
                    review_id=review.get("review_id"), review_sha256=review.get("record_sha256"),
                    model_sha256=research.get("model_sha256"), reviewed_at=research.get("reviewed_at"),
                    risk_tags=sorted({item["risk_tag"] for item in loss.get("shared_exposures", [])}))
        if not missing:
            supported = view["business_case_status"] == "provisionally_supported"
            meets_economics = base > price > bear and base - price >= minimum * (price - bear)
            case.update(judgment="supported" if supported and meets_economics else "economics_or_thesis_fail",
                        minimum_reward_to_risk=float(minimum),
                        price=float(price), session=session, horizon=research["horizon"], method=research["method"],
                        scenario_prices=research["scenario_prices"], probabilities=None,
                        thesis=research["conclusion"], counterevidence=research["countercase"],
                        reverse_on=review["invalidation_conditions"], expires_at=research["next_review_at"])
        cases[ticker] = case
    return cases


def scenario_conclusion(outcomes):
    """Classify the signed switch-minus-retain differences at displayed precision."""
    differences = [outcomes[k]["difference_usd"] for k in SCENARIOS]
    low, high = min(differences), max(differences)
    if low > 0:
        return "challenger_for_review"
    if high < 0:
        return "retain_over_switch"
    return "mixed_tradeoff" if low < 0 < high else "review_required"


def scenario_differences(outcomes):
    def signed(value):
        sign = "+" if value > 0 else "-" if value < 0 else ""
        return f"{sign}${abs(value):,.2f}"
    return ", ".join(f"{k} {signed(outcomes[k]['difference_usd'])}" for k in SCENARIOS)


def review_lines(comparison):
    """Keep each split comparison visible alongside other independent choices."""
    lines = []
    for pair in comparison.get("comparisons", []):
        if pair.get("status") not in REVIEW_OUTCOMES:
            continue
        label = "Mixed tradeoff" if pair["status"] == "mixed_tradeoff" else "Tied scenario"
        stress = pair["cost_stress_bps_per_leg"] / 10000
        lines.append(f"{label} · {pair['horizon']}. A hypothetical sale of {shares(pair['sale_shares'])} of "
                     f"{pair['incumbent']} for ${pair['capital_usd']:,.2f} would cover "
                     f"{shares(pair['conditional_shares'])} of {pair['challenger']} and leave "
                     f"${pair['residual_cash_usd']:,.2f} in cash after {stress:.1%} per leg. "
                     f"Compared with keeping {pair['incumbent']}, the switch changes value by "
                     f"{scenario_differences(pair['outcomes'])}.")
    if lines:
        lines.append("This comparison funds zero shares. A purchase requires a confirmed sale, verified settled cash "
                     "and a fresh review of price, evidence, taxes and exposure.")
    follow = comparison.get("follow_up") or {}
    terms = follow.get("current_comparison")
    if terms and scenario_conclusion(terms["outcomes"]) in REVIEW_OUTCOMES:
        lines.append("The updated switch has no consistent advantage. Switch minus retain using recorded net proceeds "
                     f"and purchase stress is {scenario_differences(terms['outcomes'])} before additional costs and tax.")
    if lines:
        lines.append(comparison.get("scenario_policy", SCENARIO_POLICY))
    return lines


def comparison_terms(incumbent, challenger, sale_shares, buy_shares, *, net_proceeds=None):
    """Compare equal initial dollars. Uninvested residual stays in cash at par."""
    total = amount(incumbent["price"]) * sale_shares
    spent = amount(challenger["price"]) * buy_shares
    received = total * (1 - COST) if net_proceeds is None else net_proceeds
    remainder = received - spent * (1 + COST)
    if remainder < 0 or min(sale_shares, buy_shares) < 1:
        raise ValueError("proceeds_below_one_share_after_costs")
    outcomes = {}
    for label in SCENARIOS:
        retain = amount(incumbent["scenario_prices"][label]) * sale_shares
        switch = amount(challenger["scenario_prices"][label]) * buy_shares + remainder
        outcomes[label] = dict(retain_usd=usd(retain), replace_usd=usd(switch),
                               difference_usd=usd(switch - retain))
    bps = COST * 10000
    return dict(capital_usd=usd(total), residual_cash_usd=usd(remainder),
                cost_stress_bps_per_leg=int(bps) if bps == int(bps) else float(bps),
                net_sale_usd=usd(received), purchase_usd=usd(spent),
                outcomes=outcomes, minimum_advantage_usd=min(v["difference_usd"] for v in outcomes.values()))


def _allocation(plan, current):
    if (plan.get("status") != "maintained" or not plan.get("record_hash")
            or not plan.get("reviewed_allocation") or plan.get("setup_status") in {"expired", "failed", "unverified"}):
        raise ValueError("current_reviewed_allocation_required")
    validate_allocation(plan)
    if not stamp(plan["recorded_at"]) <= current < min(stamp(plan["review_at"]), stamp(plan["valid_until"])):
        raise ValueError("allocation_expired_or_not_current")
    return plan["reviewed_allocation"]


def _exposure(values, cases):
    groups, unknown = {}, []
    for ticker, value in sorted(values.items()):
        if not value:
            continue
        tags = cases.get(ticker, {}).get("risk_tags", [])
        if not tags:
            unknown.append(ticker)
        for tag in tags:
            groups.setdefault(tag, {})[ticker] = usd(value)
    return dict(by_risk_tag=groups, unknown_look_through=unknown,
                shared_tags=sorted(k for k, names in groups.items() if len(names) > 1))


def _compare(decision, capital, current, cases, policy, secondary, follow_up, orders):
    held = {r["ticker"]: r for r in decision.get("held_positions", [])}
    plans = {p["ticker"]: p for p in decision.get("plan_continuity", {}).get("plans", [])}
    rows = {r["ticker"]: r for r in capital["decisions"]}
    household = capital.get("household_allocation") or {}
    total = amount(household.get("planning_total_usd", decision["account"]["account_total_value"]))
    if not total:
        raise ValueError("positive_portfolio_value_required")
    core_names = set(policy["core_tickers"])
    floor = amount(policy["core_minimum_pct"]) * total / 100
    cap = amount(policy["stock_maximum_pct"]) * total / 100
    values = {k: amount(v) for k, v in secondary.items()}
    for ticker, item in held.items():
        values[ticker] = values.get(ticker, 0) + amount(item["current_shares"]) * amount(item["current_price"])
    # Existing positive drafts get first use of shares, stock room and cash.
    committed = set(orders.get("active_tickers", []))
    for order in orders.get("orders", []):
        ticker = order.get("ticker")
        if ticker in committed and order.get("side") == "buy" and order.get("cash_reservation_usd"):
            # Include the full outstanding buy exposure. Never deduct an
            # outstanding sale or count its expected proceeds.
            values[ticker] = values.get(ticker, 0) + amount(order["cash_reservation_usd"])
    for ticker, row in rows.items():
        if row.get("order_draft"):
            committed.add(ticker)
            if row["order_draft"]["side"] == "buy":
                values[ticker] = values.get(ticker, 0) + amount(row["estimated_notional"])
    core = sum((v for k, v in values.items() if k in core_names), Decimal(0))
    stocks = sum(values.values(), Decimal(0)) - core
    cash = amount(capital["estimated_uncommitted_cash_after"])
    blocks = list(capital.get("global_blockers", []))
    blocks.extend(f"{k}:open_order_or_current_draft_reserved" for k in sorted(committed))
    if household and household.get("status") != "marked":
        blocks.append("combined_account_marks_unverified")
    if core < floor:
        blocks.append("core_restoration_precedes_stock_additions")
    active = set(held) - core_names
    complete = {k: c for k, c in cases.items() if not c["blockers"]}
    alternatives, pairs, proposals = [], [], []
    for name in sorted(complete):
        case = complete[name]
        if case["judgment"] != "supported":
            continue
        plan = plans.get(name, {})
        try:
            allocation = _allocation(plan, current)
            price = amount(case["price"])
            if price > amount(allocation["maximum_entry_price"]):
                raise ValueError("price_above_reviewed_ceiling")
            target = amount(allocation["target_position_pct"])
            if policy.get("single_stock_hard_cap_pct") is not None:
                target = min(target, amount(policy["single_stock_hard_cap_pct"]))
            room = max(Decimal(0), total * target / 100 - values.get(name, 0))
            if room < price:
                raise ValueError("reviewed_target_gap_below_one_share")
        except (KeyError, ValueError, TypeError, InvalidOperation) as error:
            blocks.append(f"{name}:{error}")
            continue
        if name in committed or follow_up:
            continue
        # A cash alternative is a comparison, never an additional commitment.
        n = int(max(Decimal(0), min(room, cap - stocks, cash / (1 + COST))) // price) if core >= floor else 0
        alternatives.append(dict(ticker=name, kind="add_holding" if name in active else "add_candidate",
                                 review_shares=n, capital_usd=usd(price*n), horizon=case["horizon"],
                                 case_sha256=case["model_sha256"], scenario_change_vs_cash_usd={
                                     k: usd(n*(amount(case["scenario_prices"][k]) - price*(1+COST))) for k in SCENARIOS},
                                 blocker=None if n else "current_funds_or_allocation_below_one_share",
                                 funded_draft_shares=0))
        for old in sorted((active & complete.keys()) - {name} - committed):
            previous = complete[old]
            previous_plan = plans.get(old, {})
            if previous["horizon"] != case["horizon"]:
                blocks.append(f"{old}/{name}:different_horizons")
                continue
            if (previous_plan.get("role") != "long_term_growth" or previous_plan.get("status") != "maintained"
                    or previous_plan.get("action") not in {"hold", "watch"}
                    or previous_plan.get("blockers") or plan.get("blockers")):
                blocks.append(f"{old}:current_growth_purpose_required")
                continue
            try:
                expires = min(stamp(t) for t in (case["expires_at"], previous["expires_at"],
                              plan["review_at"], plan["valid_until"], previous_plan["review_at"],
                              previous_plan.get("valid_until") or previous_plan["review_at"]))
                if (current >= expires or not previous_plan.get("record_hash")
                        or amount(held[old]["current_price"]) != amount(previous["price"])):
                    raise ValueError
            except (ValueError, KeyError, InvalidOperation):
                blocks.append(f"{old}:holding_plan_or_mark_unverified")
                continue
            cost = price * (1 + COST)
            net = amount(previous["price"]) * (1 - COST)
            # Use the smallest whole-share trim that funds one or more shares.
            count = int((cost/net).to_integral_value(rounding=ROUND_CEILING))
            if count > amount(held[old]["current_shares"]):
                blocks.append(f"{old}/{name}:sale_below_one_share_after_costs")
                continue
            quantity = int(min(room // price, (count * net) // cost))
            terms = comparison_terms(previous, case, count, quantity)
            sold = amount(previous["price"]) * count
            bought = price * quantity
            after = {**values, old: values[old] - sold, name: values.get(name, 0) + bought}
            after_total = total - (sold + bought)*COST
            conclusion = scenario_conclusion(terms["outcomes"])
            reason = None
            if conclusion in REVIEW_OUTCOMES:
                reason = "scenario_tradeoff_requires_review"
            elif conclusion == "retain_over_switch":
                reason = "incumbent_ahead_in_all_matched_scenarios_after_costs"
            elif core < floor or stocks - sold + bought > after_total * amount(policy["stock_maximum_pct"]) / 100:
                reason = "combined_core_or_aggregate_stock_constraint"
            elif after[name] > after_total * target / 100:
                reason = "combined_target_exceeded_after_costs"
            elif capital.get("global_blockers") or "combined_account_marks_unverified" in blocks:
                reason = "portfolio_or_account_integrity_unverified"
            status = conclusion
            if conclusion == "retain_over_switch":
                status = "retain"
            elif conclusion == "challenger_for_review":
                status = "blocked" if reason else "candidate"
            pair = dict(incumbent=old, challenger=name, sale_shares=count, conditional_shares=quantity,
                        horizon=case["horizon"], session=case["session"], **terms,
                        status=status, blocker=reason)
            pairs.append(pair)
            if reason:
                continue
            exposure = _exposure(after, cases)
            proposals.append(dict(pair, incumbent_shares_before=str(held[old]["current_shares"]),
                challenger_shares_before=str(held.get(name, {}).get("current_shares", 0)),
                funded_buy_shares=0, expires_at=expires.isoformat(),
                case_refs={k: {"review": cases[k]["review_sha256"], "model": cases[k]["model_sha256"],
                               "plan": plans[k]["record_hash"]} for k in (old, name)},
                before_usd={k: usd(values.get(k, Decimal(0))) for k in (old, name)},
                after_usd={k: usd(after[k]) for k in (old, name)},
                stocks_after_usd=usd(stocks - sold + bought), core_usd=usd(core),
                total_after_costs_usd=usd(after_total), exposure_after=exposure,
                exposure_review_required=sorted(exposure["shared_tags"] + exposure["unknown_look_through"]),
                overlap_review=allocation["portfolio_overlap"], price_ceiling=allocation["maximum_entry_price"],
                tax="Tax lots and tax impact unknown. Reconsider if actual tax and excess costs consume the smallest advantage.",
                reverse_on={k: cases[k]["reverse_on"] for k in (old, name)},
                funding="Confirmed sale first. Record the fill and settled available cash, then reassess both cases and all entry gates.",
                failure_plan="Keep any remaining incumbent exposure under review and unspent proceeds in cash. Recheck Core before redeployment.",
                automatic_action_allowed=False))
    # Mutually exclusive trials. Only one pair may consume inventory or change
    # shared exposure in a generation. Never combine independent alternatives.
    proposals.sort(key=lambda p: (-p["minimum_advantage_usd"], p["incumbent"], p["challenger"]))
    chosen = proposals[:1]
    for pair in pairs:
        if pair["status"] == "candidate":
            selected = chosen and all(pair[k] == chosen[0][k] for k in ("incumbent", "challenger"))
            pair["status"] = "selected" if selected else "mutually_exclusive"
    for proposal in chosen:
        proposal["status"] = "conditional_replacement"
        proposal["proposal_id"] = canonical_sha256(proposal)
    if follow_up:
        preference, text = ("add_review" if follow_up["funded_draft_shares"] else "cash_or_core"), follow_up["summary"]
        blocks += follow_up["blockers"]
    elif chosen:
        p = chosen[0]
        preference = "conditional_replacement"
        text = (f"Review a possible ${p['capital_usd']:,.2f} switch from {p['incumbent']} "
                f"({shares(p['sale_shares'])}) to {p['challenger']} ({shares(p['conditional_shares'])}). "
                f"Across the three matched {p['horizon']} cases, the smallest advantage is ${p['minimum_advantage_usd']:,.2f} "
                "after a 0.5% cost assumption on each leg. Tax and overlap need review. "
                "Zero shares are funded by an assumed sale.")
    elif any(r.get("decision") in {"ACTIONABLE_ADD", "ACTIONABLE_BUY"} for r in rows.values()):
        preference, text = "add_review", "A separately funded addition has a conditional draft. No assumed sale proceeds are included."
    elif core < floor and not capital.get("global_blockers"):
        preference, text = "cash_or_core", "Core is below its floor. Check whole-share restoration before increasing stock exposure."
    elif any(p["status"] in REVIEW_OUTCOMES for p in pairs):
        mixed = any(p["status"] == "mixed_tradeoff" for p in pairs)
        preference = "mixed_tradeoff" if mixed else "review_required"
        text = ("The scenarios favor different choices." if mixed else "At least one scenario is tied.") + (
            " Review the tradeoff before considering a switch. No replacement is proposed.")
    elif pairs and active <= complete.keys() and all(p["status"] == "retain" for p in pairs):
        preference, text = "retain", "Retaining the current exposure leads in all three scenarios after costs."
    else:
        preference, text = "incomplete", "The available evidence does not establish a supported replacement. Keep unused cash uncommitted pending review."
        if not complete:
            blocks.append("no_current_comparable_investment_cases")
        elif not pairs:
            blocks.append("no_comparable_funded_pair")
    return dict(portfolio_preference=preference, summary=text, blockers=sorted(set(blocks)),
                completed_comparisons=len(pairs), comparisons=pairs, proposals=chosen,
                exposure_before=_exposure(values, cases), cash_alternatives=alternatives,
                uncommitted_cash_usd=usd(cash), core_gap_usd=usd(max(Decimal(0), floor-core)),
                core_alternative="Recheck whole-share Core restoration. No index performance forecast supplied.",
                cash_alternative="Uninvested residual at par. Interest excluded.")


def compare(decision, capital, *, current, cases, policy, secondary, follow_up=None, order_review=None):
    try:
        result = _compare(decision, capital, current, cases, policy, secondary, follow_up,
                          order_review or decision.get("tactical_review", {}).get("open_orders", {}))
    except (ValueError, InvalidOperation, KeyError, TypeError, ZeroDivisionError) as error:
        result = dict(portfolio_preference="incomplete", blockers=[f"comparison_inputs_unverified:{error}"],
                      summary="Comparable portfolio marks, policy or reviewed assumptions are missing.",
                      completed_comparisons=0, comparisons=[], proposals=[], cash_alternatives=[])
    result.update(schema_version=SCHEMA, investment_cases=cases, follow_up=follow_up, scenario_policy=SCENARIO_POLICY,
                  execution_readiness="independent_conditional_draft" if any(r.get("order_draft") for r in capital.get("decisions", [])) else "no_funded_draft",
                  interpretation="Matched bear, base and bull sensitivities at one completed close. Probabilities unknown. No expected return inferred.",
                  automatic_action_allowed=False)
    return result


def replay(decision):
    """Use only retained evidence. No read of today's account, holdings or models."""
    capital = decision.get("capital_decision", {})
    when = stamp(capital.get("generated_at", decision["generated_at"]))
    cases = investment_cases(decision, capital.get("decisions", []), when)
    scope = decision.get("household_planning") or {}
    shadow = dict(capital)
    if any(amount(r.get("moomoo_shares", 0)) for r in scope.get("positions", [])):
        shadow["global_blockers"] = [*capital.get("global_blockers", []), "historical_secondary_marks_unverified"]
    result = compare(decision, shadow, current=when, cases=cases,
                     policy=decision.get("allocation_policy", {}), secondary={})
    result["historical_replay"] = True
    return result
