"""Research interpretation alongside the registered eligibility decisions."""

from collections import Counter

from .cases import numeric, public_filing


def assess(notes):
    rows = []
    for n in notes:
        family = n["case_family"]
        ranges = n.get("scenarios") or []
        prices = {
            s.get("label"): s.get("price_usd") for s in ranges if isinstance(s, dict)
        }
        quantified = all(
            numeric(prices.get(k)) and prices[k] > 0 for k in ("bear", "base", "bull")
        )
        filing = any(public_filing(s.get("url")) for s in n.get("sources", []))
        if family in {
            "strategic_beta",
            "portfolio_hedge",
            "market_swing",
            "tactical_directional_short",
        }:
            category = "control, mandate or market trigger"
        elif n["research_resolution"] in {
            "new_filing_requires_reassessment",
            "monitoring_review_required",
        }:
            category = "issuer evidence requires review"
        elif filing and quantified and n.get("confirmation") and n.get("invalidation"):
            category = "quantified, testable investment uncertainty"
        else:
            category = "payoff evidence incomplete"
        rows.append(
            dict(
                symbol=n["symbol"],
                case_family=family,
                horizon=n["horizon"],
                interpretation=category,
                missing=n.get("missing"),
                registered_status=n["status"],
                other_constraints=[
                    v for v in n.get("blockers", []) if v != "investment_evidence"
                ],
            )
        )
    return dict(
        counts=dict(Counter(r["interpretation"] for r in rows)),
        cases=rows,
        proposal="Show operating uncertainty, missing payoff evidence and independent execution or funding constraints separately. A scenario range can justify monitoring. It supplies neither outcome probabilities nor an investment instruction.",
    )
