"""Review current native decisions for the independent $20 cash execution pilot."""

from collections import Counter
from datetime import UTC, datetime
from decimal import Decimal

from experiments.phase_vi.execution.calendar_clock import regular, stamp
from . import execution, native_forward

RULE = execution.ACCELERATED
LIMIT = execution.ACCELERATED_LIMIT


def revoked(orders, packet, account, at, confirm, quote, clock):
    # Both sleeves consume the same original native decision records. Reuse
    # their identity and source-condition checks, keeping actual ownership.
    owned = [
        dict(o, strategy=native_forward.RULE)
        for o in orders
        if o["strategy"] == RULE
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
            execution.validate_quote(quote(symbol), symbol, stamp(clock()))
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
    confirm = confirm or native_forward.confirm_native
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
                bid, ask = execution.validate_quote(q, symbol, observed)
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
            qty = min(
                execution.shares(terms["max_quantity"]),
                int(execution.number(q["ask_size" if side == "buy" else "bid_size"])),
            )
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
                qty = min(qty, int((bound - fee) / px))
            else:
                qty = min(qty, int(units), int((Decimal(100) - fee) / max(ask, px)))
            if qty < 1:
                reasons["insufficient_cash_depth_or_owned_quantity_after_fees"] += 1
                continue
            result["intents"].append(
                dict(
                    strategy=RULE,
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
