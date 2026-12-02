"""Fund independent hypothetical controls from equal cash or incumbent sleeves only."""

from math import floor
from .ledger import clock, number


def terms(case, as_of):
    source = case.get("native_terms") or {}
    if (
        not source.get("starts_at")
        or not source.get("expires_at")
        or not (clock(source["starts_at"]) <= as_of < clock(source["expires_at"]))
    ):
        return None
    px = number(source.get("limit_price"))
    qty = number(source.get("max_quantity"))
    if (
        px is None
        or px <= 0
        or qty is None
        or qty < 1
        or not source.get("trigger_rule")
        or not source.get("cancel_conditions")
    ):
        return None
    return str(source.get("side", "")).upper(), px, floor(qty)


def funded_units(cash, price, charge):
    qty = max(0, floor(cash / price))
    if qty and qty * price + charge(qty * price) > cash:
        qty = max(0, floor(cash / (price * 1.0008)))
    if qty and qty * price + charge(qty * price) > cash:
        qty -= 1
    return qty


def proposal(case, cut, as_of, budget, incumbent, charge):
    native = terms(case, as_of)
    empty = {
        "conditional_units": 0,
        "paper_budget_usd": budget,
        "cash_reserved_usd": 0.0,
        "simulated_fills": 0,
        "actual_orders": 0,
    }

    def result(status, reason, **fields):
        return {**empty, **fields, "decision": status, "reason": reason}

    if not cut or cut > as_of:
        return result("defer", "The source has no eligible information cutoff.")
    if str(case.get("status", "")).lower().startswith("reject"):
        return result("reject", "The originating research rejected this thesis.")
    buy = case.get("eligible_for_simulated_entry") is True
    sell = case.get("eligible_for_simulated_reduction") is True
    if not (buy or sell):
        return result(
            "no_action",
            str(
                case.get("native_reason")
                or case.get("uncertainty")
                or "The native research has no eligible entry, reduction or protection trigger."
            ),
        )
    if not native:
        return result(
            "defer",
            "The source has no complete in-window, signed limit, size, trigger and cancellation terms.",
        )
    side, price, cap = native
    if buy and not sell and side in ("BUY", "ADD"):
        qty = min(cap, funded_units(budget, price, charge))
        if not qty:
            return result(
                "defer",
                "The equal paper sleeve cannot finance one whole share at the source limit and modeled costs.",
            )
        amount = qty * price
        hedge = (case.get("portfolio_exposures") or {}).get("role") == "hedge"
        return result(
            "paper_add_protection" if hedge else "paper_use_cash",
            "Native conditional terms fit the independent cash sleeve. The trigger and executable price still require observation.",
            conditional_units=qty,
            limit_price_usd=price,
            cash_reserved_usd=amount + charge(amount),
            one_way_cost_usd=charge(amount),
            retained_cash_usd=budget - amount - charge(amount),
            expires_at=case["native_terms"]["expires_at"],
        )
    if sell and not buy and side in ("SELL", "REDUCE", "EXIT"):
        if not any((p["dated_units"] or 0) > 0 for p in incumbent):
            return result(
                "defer",
                "A reduction requires a dated long incumbent in the paper holdings comparison.",
            )
        qty = min(
            cap,
            floor(budget / price),
            max(floor(p["dated_units"] or 0) for p in incumbent),
        )
        if not qty:
            return result(
                "defer",
                "The independent incumbent sleeve contains no whole source-eligible share.",
            )
        amount = qty * price
        return result(
            "paper_reduce_existing_position",
            "Apply the signed reduction to a dated incumbent sleeve. Sale proceeds enter simulated funding only after a fill and settlement.",
            conditional_units=qty,
            limit_price_usd=price,
            conditional_sale_proceeds_usd=amount - charge(amount),
            one_way_cost_usd=charge(amount),
            expires_at=case["native_terms"]["expires_at"],
        )
    return result("defer", "The native side disagrees with the eligibility flags.")


def implementation(public, at, budget, incumbent, proposal):
    """Accept only the independent public-price model, never numeric fields of broker routes."""
    if (
        not isinstance(public, dict)
        or not public.get("reference_available_at")
        or clock(public["reference_available_at"]) > at
        or not public.get("source")
    ):
        return {"status": "independent_model_unavailable"}
    px = number(public.get("reference_price"))
    put = number(public.get("long_put_premium_usd"))
    v = public.get("illustrative_bull_call_spread") or {}
    debit = number(v.get("modeled_max_lot_loss_usd"))
    gain = number(v.get("modeled_max_lot_gain_usd"))
    if px is None or px <= 0:
        return {"status": "independent_model_unavailable"}
    status = proposal["decision"]
    incumbent_units = max([max(0, p["dated_units"] or 0) for p in incumbent], default=0)
    lot = floor(min(incumbent_units, budget / px) / 100)
    # USD 1 per contract traded; include modeled entry + exit contract charges.
    call = {
        "applicable": debit is not None and debit > 0 and gain is not None and gain > 0,
        "rationale": "One hypothetical vertical consumes a model debit, caps upside and depends on two executable legs.",
    }
    if call["applicable"]:
        call.update(
            one_lot_debit_usd=debit,
            entry_contract_cost_usd=2.0,
            all_in_loss_at_expiry_usd=debit + 2.0,
            max_gain_after_entry_cost_usd=gain - 2.0,
            fits_sleeve=debit + 2.0 <= budget,
            choice="paper_compare_change_instrument"
            if status == "paper_use_cash" and debit + 2.0 <= budget
            else "ineligible_or_outside_budget",
        )
    hedge = {"max_full_lots_in_scaled_incumbent": lot, "coverage_units_per_lot": 100}
    if put is not None and put >= 0:
        hedge.update(
            one_lot_premium_usd=put,
            entry_contract_cost_usd=1.0,
            combined_share_and_put_cost_usd=100 * px + put + 1.0,
            choice="paper_compare_protective_put"
            if lot and 100 * px + put + 1.0 <= budget
            else "insufficient_scaled_units_or_cash",
        )
    return dict(
        status="public_close_hypothetical_model",
        reference_available_at=public["reference_available_at"],
        financing_basis="Each alternative starts with its own identical sleeve. Modeled strikes and premiums do not name or price an executable contract.",
        vertical=call,
        protective_put=hedge,
    )


def selection(rows, charge):
    chosen = {}
    buys = []
    sells = []
    for r in rows:
        p = r["paper"]
        if not p["conditional_units"] or r["symbol"] in chosen:
            continue
        chosen[r["symbol"]] = p
        if p["decision"] == "paper_reduce_existing_position":
            sells.append(r)
        else:
            buys.append(r)
    switches = []
    for sell, buy in zip(sells, buys):
        proceeds = sell["paper"]["conditional_sale_proceeds_usd"]
        target = buy["paper"]
        px = target["limit_price_usd"]
        qty = min(target["conditional_units"], funded_units(proceeds, px, charge))
        if qty:
            switches.append(
                dict(
                    from_symbol=sell["symbol"],
                    to_symbol=buy["symbol"],
                    source_decision_key=sell["decision_key"],
                    destination_decision_key=buy["decision_key"],
                    conditional_reinvestment_units=qty,
                    sale_cash_after_cost_usd=proceeds,
                    buy_cash_with_cost_usd=qty * px + charge(qty * px),
                    status="paper_compare_reallocation_after_settlement",
                    timing="Recheck the unexpired buy limit and trigger after sale confirmation and settlement.",
                )
            )
    return dict(
        decision="conditional_paper_proposals" if chosen else "no_action",
        proposed_actions={sym: v["decision"] for sym, v in chosen.items()},
        proposed_conditional_positions=len(chosen),
        conditional_paper_cash_reserved_usd=sum(
            r["cash_reserved_usd"] for r in chosen.values()
        ),
        reallocation_comparisons=switches,
        funded_orders=0,
        simulated_fills=0,
        reasons=(
            [
                "Source-conditioned paper alternatives fit independently funded sleeves. Future fills and settlement remain unobserved."
            ]
            if chosen
            else list(dict.fromkeys(r["reason"] for r in rows))[:3]
            or ["No source opportunity was available at the cutoff."]
        ),
    )
