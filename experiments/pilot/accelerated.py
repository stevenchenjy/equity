"""Review current native decisions for the experimental cash execution pilot."""

from collections import Counter
from decimal import Decimal
from datetime import UTC, datetime

from experiments.phase_vi.execution.calendar_clock import regular, stamp
from . import execution, native_forward

RULE = execution.ACCELERATED
LIMIT = execution.ACCELERATED_LIMIT


# These codes describe the production Chase ledger or combined household allocation.
# Order-scoped, market, thesis and Moomoo account checks are evaluated separately.
HOUSEHOLD_ONLY = frozenset(
    {
        "shared_account_values_unverified",
        "household_chase_ledger_requires_reconciliation",
        "household_chase_marks_unverified",
        "household_chase_total_conflict",
        "household_chase_allocation_marks_conflict",
        "household_allocation_policy_unverified",
        "household_total_invalid",
    }
)


def household_only(code):
    return code in HOUSEHOLD_ONLY or code.startswith(
        "household_chase_close_unverified_"
    )


def confirm_experimental(case, packet, now, account):
    return native_forward.confirm_native(
        case, packet, now, account, filter_global_blockers=experimental_blockers
    )


def experimental_blockers(blockers):
    return [code for code in blockers if not household_only(code)]


def valuation_payoff(case, q, quantity, limit):
    scenarios = case.get("scenarios") or {}
    targets = [scenarios.get(name) or {} for name in ("base", "bear")]
    if (
        not all(
            v.get("capital_comparison_eligible") is True
            and v.get("horizon")
            and v.get("target_price") is not None
            for v in targets
        )
        or targets[0]["horizon"] != targets[1]["horizon"]
    ):
        raise execution.Blocked("adopted_base_and_downside_payoff_pending")
    base, bear = [execution.number(v["target_price"]) for v in targets]
    fee = execution.number(q["fee_cap_usd"])
    bid = execution.number(q["bid"])
    costs = 2 * fee + quantity * (limit - min(bid, limit) + limit * Decimal(".002"))
    net = (base - limit) * quantity - costs
    adverse = (bear - limit) * quantity - costs
    execution.require(bear <= base and net > 0, "base_payoff_does_not_cover_costs")
    return dict(
        base_net_usd=str(net),
        adverse_usd=str(adverse),
        horizon=targets[0]["horizon"],
        modeled_cost_usd=str(costs),
    )


def revoked(orders, packet, account, at, confirm, quote, clock):
    # Both sleeves consume the same original native decision records. Reuse
    # their identity and source-condition checks, keeping actual ownership.
    owned = [
        dict(o, strategy=native_forward.RULE)
        for o in orders
        if o["strategy"] == RULE
        and not o.get("signal")
        and o.get("status") in {"working", "acknowledged"}
        and o.get("broker_id")
    ]
    invalid = {
        (RULE, ident)
        for _, ident in native_forward.invalidated_orders(
            owned, packet, account, at, confirm=confirm
        )
    }
    for order in owned:
        key = (RULE, order["decision_id"])
        if key in invalid:
            continue
        try:
            symbol = order["symbol"]
            q = quote(symbol)
            execution.validate_quote(q, symbol, stamp(clock()), experimental=True)
            if order["side"] == "buy":
                case = next(
                    c
                    for c in packet["research"]["opportunities"]
                    if (c.get("native_terms") or {}).get("instruction_id")
                    == order["decision_id"]
                )
                valuation_payoff(
                    case, q, order["quantity"], execution.number(order["limit_price"])
                )
        except (
            ValueError,
            RuntimeError,
            KeyError,
            TypeError,
            OSError,
            ArithmeticError,
        ):
            invalid.add(key)
    return invalid


def assess(home, packet, account, prior, at, quote, *, clock=None, confirm=None):
    """Return authorizable proposals. The executor rechecks cash, ownership, exposure and data at dispatch."""
    clock = clock or (lambda: datetime.now(UTC))
    confirm = confirm or confirm_experimental
    at = stamp(at)
    owned = prior.get("accelerated", {})
    orders = prior["orders"]
    reasons = Counter()
    result = dict(
        observed_at=at.isoformat(),
        limit_usd=str(LIMIT),
        status="no_eligible_investment_decision",
        controls_valid=False,
        candidates=0,
        intents=[],
        invalidated_orders=revoked(orders, packet, account, at, confirm, quote, clock),
        reasons=[],
    )
    try:
        try:
            _, closing = regular(at)
        except ValueError:
            closing = True
        if closing:
            raise execution.Blocked("outside_regular_market")
        if not account:
            raise execution.Blocked("verified_account_pending")
        execution.account_check(account, at, None)
        if account.get("write_authorized") is not True:
            raise execution.Blocked("broker_trade_permission_unverified")
        if prior.get("accounting_suspension") or prior.get("emergency_stop"):
            raise execution.Blocked("account_or_owner_suspension")
        if (
            not packet
            or not 0 <= (at - stamp(packet["sealed_at"])).total_seconds() <= 35 * 60
        ):
            raise execution.Blocked("current_research_packet_pending")
        cases = native_forward.candidate_rows(packet, at)
        result.update(controls_valid=True, candidates=len(cases))
        if not cases:
            reasons["no current sealed native DAY instruction"] += 1
        for case in cases:
            terms = case["native_terms"]
            ident, symbol, side = (
                terms[k] for k in ("instruction_id", "symbol", "side")
            )
            if any(o["decision_id"] == ident for o in orders):
                reasons["previously_routed_native_decision"] += 1
                continue
            if not confirm(case, packet, stamp(clock()), account):
                reasons["current_native_decision_or_source_conditions_unverified"] += 1
                continue
            if side == "buy" and owned.get("purchase_suspension"):
                reasons["accelerated_drawdown_suspension"] += 1
                continue
            units = sum(
                execution.number(p["quantity"])
                for p in owned.get("positions", [])
                if p["symbol"] == symbol
            )
            if units:
                fill_orders = {f["order_id"] for f in owned.get("fills", [])}
                last_buy = next(
                    (
                        o
                        for o in reversed(owned.get("orders", []))
                        if o["symbol"] == symbol
                        and o["side"] == "buy"
                        and o.get("broker_id") in fill_orders
                    ),
                    {},
                )
                if last_buy.get("signal"):
                    reasons["position_managed_by_registered_scanner"] += 1
                    continue
            if execution.number(account["positions"].get(symbol, 0)) != units:
                reasons["existing_broker_position_outside_accelerated_sleeve"] += 1
                continue
            if side == "sell" and not units:
                reasons["no_reconciled_accelerated_position"] += 1
                continue
            px = execution.number(terms["limit_price"])
            if px <= 0:
                raise execution.Blocked("invalid_native_limit")
            if side == "buy" and px >= LIMIT:
                reasons["whole_share_plus_fees_exceeds_accelerated_cap"] += 1
                continue
            try:
                q = quote(symbol)
                observed = stamp(clock())
                bid, ask = execution.validate_quote(
                    q, symbol, observed, experimental=True
                )
                execution.account_check(account, observed, None)
                fee = execution.number(q["fee_cap_usd"])
            except (
                ValueError,
                RuntimeError,
                OSError,
                KeyError,
                TypeError,
                ArithmeticError,
            ) as exc:
                reasons[
                    str(exc)
                    if isinstance(exc, (execution.Blocked, execution.Unavailable))
                    else "executable_market_or_account_evidence_unavailable"
                ] += 1
                continue
            if (
                not stamp(packet["sealed_at"])
                < stamp(q["as_of"])
                <= observed
                < stamp(terms["expires_at"])
            ):
                reasons["source_or_execution_window_expired"] += 1
                continue
            if side == "buy" and ask > px or side == "sell" and bid < px:
                reasons["native_limit_not_executable"] += 1
                continue
            displayed = int(
                execution.number(q["ask_size" if side == "buy" else "bid_size"])
            )
            qty = min(execution.shares(terms["max_quantity"]), displayed)
            if side == "buy":
                cash = (
                    execution.number(owned["cash_usd"])
                    if owned.get("capital_usd") is not None
                    else LIMIT
                )
                bound = min(
                    cash,
                    LIMIT,
                    execution.number(account["settled_cash"]),
                    execution.number(account["cash_buying_power"]),
                )
                cash_units = int((bound - fee) / px)
                qty = min(qty, cash_units)
            else:
                qty = min(qty, int(units))
            if qty < 1:
                if displayed < 1:
                    reasons["native_quote_depth_below_one_whole_share"] += 1
                if side == "buy" and cash_units < 1:
                    reasons[
                        "verified_pilot_cash_cannot_cover_one_share_plus_fee_reserve"
                    ] += 1
                if side == "sell" and units < 1:
                    reasons["reconciled_inventory_below_one_whole_share"] += 1
                continue
            payoff = None
            if side == "buy":
                try:
                    payoff = valuation_payoff(case, q, qty, px)
                except execution.Blocked as exc:
                    reasons[str(exc)] += 1
                    continue
            result["intents"].append(
                dict(
                    strategy=RULE,
                    native_payoff=payoff,
                    decision_id=ident,
                    symbol=symbol,
                    side=side,
                    quantity=qty,
                    limit_price=str(px),
                    rationale=case["thesis"],
                    decided_at=max(
                        stamp(r["available_at"])
                        for r in case["citations"]
                        if r.get("title") == "Sealed native capital decision"
                    ).isoformat(),
                    expires_at=terms["expires_at"],
                    source_slot=packet["slot"],
                )
            )
            result["status"] = "current_authorizable_native_decision"
            # Re-read the account and source on the next minute after any dispatch.
            break
    except (
        ValueError,
        RuntimeError,
        OSError,
        KeyError,
        TypeError,
        ArithmeticError,
    ) as exc:
        result["status"] = (
            str(exc)
            if isinstance(exc, execution.Blocked)
            else "native_decision_evaluation_unavailable"
        )
        result["controls_valid"] = False
        result["intents"] = []
    result["reasons"] = [f"{key} ({count})" for key, count in sorted(reasons.items())]
    return result
