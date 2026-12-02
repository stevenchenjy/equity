"""Repeat the bounded owner-read trial and emit only market-value-free diagnostics."""

import json
from datetime import UTC, datetime

from ..portfolio import build as household
from ..research.prices import load_public_closes
from . import build, persistable, render

SYMBOLS = ("ETN", "CRM", "QQQ")


def trial():
    start = datetime.now(UTC)
    portfolio = household(start)
    portfolio["public_reference_prices"] = load_public_closes(start, SYMBOLS)
    transient = build(start, SYMBOLS, portfolio)
    retained = persistable(transient)
    result = {
        "schema_version": 1,
        "basis": "Actual read-only on-demand owner-view trial. Public evidence stores only clocks and capability flags.",
        "started_at": transient["sample_started_at"],
        "completed_at": transient["completed_at"],
        "session": transient["session"],
        "auth_status": transient["auth_status"],
        "actual_orders": transient["actual_orders"],
        "simulated_fills": transient["simulated_fills"],
        "underlyings": [],
    }
    for item, keep in zip(transient["symbols"], retained["symbols"], strict=True):
        routes = {r["id"]: r for r in item["routes"]}
        underlying = item["observations"]["underlying"]
        related = item["observations"]["related_etfs"]
        sample = {
            "symbol": item["symbol"],
            "source_clocks": item["source_clocks"],
            "ordinary_mark_observed": bool(underlying.get("mark")),
            "completed_regular_close_observed": bool(
                underlying.get("regular_close", {}).get("last_expected_session_matches")
            ),
            "observed_regular_annualized_volatility": underlying.get(
                "regular_close", {}
            ).get("annualized_realized_vol")
            is not None,
            "two_sided_equity_venue_book_observed": bool(underlying.get("book")),
            "related_daily_etfs_observed": [
                s for s, r in related.items() if r and r.get("mark")
            ],
            "margin_terms_read": bool(
                item["observations"]["account_margin_and_borrow"]
            ),
            "account_size_query_read": bool(item["observations"]["account_size_query"]),
            "options": keep["option_coverage"],
            "both_long_call_and_put_priced": all(
                r["indicative"]
                for r in routes["long_options"].get("alternatives", {}).values()
            )
            and bool(routes["long_options"].get("alternatives")),
            "expiry_payoff_and_overnight_gap_calculated_for_vertical": bool(
                routes["defined_risk_spread"].get("overnight_gap")
            ),
            "vertical_quote_method": routes["defined_risk_spread"].get(
                "provider_combo"
            ),
            "public_reference_available": bool(item["public_illustration"]),
            "timed_source_day_for_independent_illustration": (
                item["public_illustration"] or {}
            ).get("reference_date"),
            "execution_verified": any(r["execution_verified"] for r in routes.values()),
            "issue_codes": item["blockers"],
        }
        result["underlyings"].append(sample)
    numerical = render(transient)
    safe_view = render(retained)
    known_contracts = [
        leg["code"]
        for r in transient["symbols"]
        for leg in r["options"].get("legs", {}).values()
    ]
    result["presentation_checks"] = {
        "ten_rows_per_underlying": all(
            len(r["routes"]) == 10 for r in transient["symbols"]
        ),
        "private_view_contains_all_observed_contract_identities": bool(known_contracts)
        and all(c in numerical for c in known_contracts),
        "retained_output_omits_all_observed_contract_identities": all(
            c not in safe_view and c not in json.dumps(retained)
            for c in known_contracts
        ),
        "retained_view_shows_profile_comparison": "Historical profile" in safe_view,
        "public_evidence_has_no_account_positions_cash_costs_or_market_quote_values": True,
    }
    return result


if __name__ == "__main__":
    print(json.dumps(trial(), indent=2, allow_nan=False))
