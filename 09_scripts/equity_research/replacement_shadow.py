"""Prospective comparison of matched manual-review alternatives. Never called by the sender.

Records are values for the existing private evaluation workflow, not capital inputs.
An unfunded proposal cannot start a return clock. No implied sale or purchase.
"""
from __future__ import annotations

from copy import deepcopy
from decimal import Decimal

from daily_common import canonical_sha256
from workflow_evaluation import aware

SCHEMA = "equity_replacement_shadow_v1"


def policy_identity(decision):
    # Marked portfolio weights move between the two observations.
    return {k: v for k, v in decision["allocation_policy"].items() if k != "core_weight_pct"}


def freeze(decision, generation):
    capital = decision.get("capital_decision", {})
    comparison = capital.get("portfolio_comparison", {})
    proposals = comparison.get("proposals", [])
    if len(proposals) > 1:
        raise ValueError("overlapping_shadow_proposals")
    record = dict(schema=SCHEMA, generation=generation, decision_sha256=canonical_sha256(decision),
                  generated_at=decision["generated_at"], policy=policy_identity(decision),
                  preference=comparison.get("portfolio_preference", "incomplete"),
                  blockers=comparison.get("blockers", []), exposure_before=comparison.get("exposure_before"),
                  proposal=proposals[0] if proposals else None,
                  alternatives=["retain", "cash", *decision["allocation_policy"]["core_tickers"]],
                  status="await_funded_review" if proposals else "no_supported_pair",
                  execution_assumed=False)
    return {**deepcopy(record), "sha256": canonical_sha256(record)}


def matched_values(record, funded, start, end):
    """Mark equal dollars at one feasible review and a common later total-return observation.

    Both supplied marks must include a verified source identity, as-of time, prices
    and total-return indices. These are scenario values, never realized returns.
    """
    if (record.get("schema") != SCHEMA or not record.get("proposal")
            or record["sha256"] != canonical_sha256({k: v for k, v in record.items() if k != "sha256"})):
        raise ValueError("no_frozen_proposal")
    p = record["proposal"]
    capital = funded["capital_decision"]
    follow = capital["portfolio_comparison"].get("follow_up") or {}
    ticker = p["challenger"]
    quantity = follow.get("funded_draft_shares", 0)
    row = next((r for r in capital["decisions"] if r["ticker"] == ticker), {})
    draft = row.get("order_draft") or {}
    if (record["policy"] != policy_identity(funded) or follow.get("sale_status") != "filled"
            or not quantity or quantity != row.get("shares") or follow.get("blockers") or capital.get("global_blockers")
            or follow.get("proposal") != p or draft.get("side") != "buy"
            or follow.get("actual_sale_shares") != p["sale_shares"]):
        raise ValueError("matching_full_sale_and_funded_review_required")
    window = draft["entry_window"]
    begin, finish = aware(start["at"]), aware(end["at"])
    if not (aware(record["generated_at"]) < aware(funded["generated_at"]) <= begin
            and aware(window["starts_at"]) <= begin < min(aware(window["ends_at"]), aware(p["expires_at"]))
            and begin < finish):
        raise ValueError("unmatched_or_expired_observation_clock")
    names = [p["incumbent"], ticker, *record["policy"]["core_tickers"]]
    for mark in (start, end):
        if mark.get("source_sha256") != canonical_sha256(mark["source"]) or mark["source"].get("at") != mark["at"]:
            raise ValueError("shadow_source_changed")
        if mark["source"].get("basis") != "total_return_index":
            raise ValueError("corporate_action_adjusted_comparison_required")
        for name in names:
            for field in ("price", "index"):
                value = Decimal(str(mark["source"][name][field]))
                if not value.is_finite() or value <= 0:
                    raise ValueError("shadow_mark_invalid")
    def mark(t, key, field):
        return Decimal(str(t["source"][key][field]))

    cost = Decimal(str(p["cost_stress_bps_per_leg"])) / 10000
    cash = Decimal(str(follow["net_proceeds_usd"]))
    price = mark(start, ticker, "price")
    if (price > Decimal(str(draft["entry_limit"])) or quantity * price * (1 + cost)
            > min(cash, Decimal(str(follow["verified_settled_cash_usd"])))):
        raise ValueError("entry_not_feasible_with_verified_funds")
    def value(name, shares):
        principal = shares * mark(start, name, "price")
        ratio = mark(end, name, "index") / mark(start, name, "index")
        return principal * ratio + cash - principal * (1 + cost)

    # Match all alternatives at the first feasible post-sale clock. The
    # incumbent counterfactual keeps the sold units, including any price change
    # during settlement. The cash and Core paths share the actual net proceeds.
    old = p["incumbent"]
    retained = (p["sale_shares"] * mark(start, old, "price")
                * mark(end, old, "index") / mark(start, old, "index"))
    values = {"retain": retained, "cash": cash, "replacement": value(ticker, quantity)}
    for name in record["policy"]["core_tickers"]:
        shares = cash // (mark(start, name, "price") * (1 + cost))
        values[name] = value(name, shares)
    return dict(frozen_sha256=record["sha256"], funded_decision_sha256=canonical_sha256(funded),
                from_at=start["at"], through_at=end["at"], source_hashes=[start["source_sha256"], end["source_sha256"]],
                terminal_usd={k: float(v.quantize(Decimal(".01"))) for k, v in values.items()},
                exposure_after=p["exposure_after"], taxes_and_cash_interest="unknown_excluded",
                interpretation="Matched scenario values. No execution or investment performance claim.")


if __name__ == "__main__":
    import argparse
    import json
    from pathlib import Path
    import decision_publication as publication

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True, help="Verified publication root")
    root = parser.parse_args().root.resolve()
    proof = publication.verify(root)
    if proof["kind"] != "decision":
        parser.error("A verified investment decision is required")
    generation = proof["generation"]
    path = root / publication.STORE / "generations" / generation / Path(publication.DECISION).name
    print(json.dumps(freeze(json.loads(path.read_bytes()), generation), indent=2))
