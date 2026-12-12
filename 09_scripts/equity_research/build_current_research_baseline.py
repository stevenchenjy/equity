#!/usr/bin/env python3
"""Build current deterministic research packets from market and SEC evidence."""

from __future__ import annotations

import re
import math

from daily_common import (
    EVIDENCE_LEDGER_PATH,
    FUNDAMENTALS_PATH,
    MARKET_SNAPSHOT_PATH,
    POSITIONS_PATH,
    ROOT,
    atomic_write_csv,
    cycle_date,
    iso_now,
    latest_published_market_session,
    now_et,
    read_csv,
    read_json,
)

from account_common import approved_core_tickers, is_core_allocation_ticker
from long_horizon_research import fundamentals_candidate_queue
from instrument_metadata import is_fund
from run_full_universe_market_data import APPROVED_CANDIDATE_TICKERS


SIGNAL_SCORES_PATH = ROOT / "03_source_data" / "equity_research" / "signal_scores.csv"
UNIVERSE_PATH = ROOT / "03_source_data" / "equity_research" / "universe_seed.csv"
TACTICAL_POLICY_PATH = ROOT / "01_policies" / "tactical_trade_policy.json"
OUTPUT_PATH = (
    ROOT / "04_research" / "company_research"
    / "current_research_baseline.csv"
)
FIELDS = [
    "ticker", "research_role", "current_position_status", "market_score",
    "portfolio_concentration_status", "theme", "holding_horizon_candidate",
    "valuation_check", "filing_check", "earnings_check", "news_check",
    "technical_check", "risk_check", "entry_discipline",
    "exit_or_trim_conditions", "recommendation_label",
    "recommendation_confidence", "human_action_required", "notes",
    "business_quality_score", "earnings_revenue_trend_score",
    "valuation_reasonableness_score", "catalyst_news_quality_score",
    "technical_entry_discipline_score", "portfolio_fit_score",
    "primary_source_url", "filing_source_url", "market_data_source",
    "evidence_checked_at",
]
PRICE_UNVERIFIED_ROLE = "requested_research_price_unverified"


def number(value: object) -> float | None:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


def valid_completed_close(market_row: dict[str, str], expected_session: str) -> bool:
    price = number(market_row.get("last_price"))
    return (market_row.get("market_session_date") == expected_session
            and market_row.get("data_quality_label") in {"ok", "partial"}
            and price is not None and price > 0)


def requested_only_price_unverified(ticker, *, held, requested, market_row, expected_session) -> bool:
    return (ticker in requested and ticker not in held and ticker not in APPROVED_CANDIDATE_TICKERS
            and not valid_completed_close(market_row, expected_session))


def price_unverified_research_row(ticker, fundamental, expected_session):
    row = {field: "" for field in FIELDS}
    row.update({
        "ticker": ticker, "research_role": PRICE_UNVERIFIED_ROLE,
        "current_position_status": "not_held", "portfolio_concentration_status": "not_held",
        "theme": "Owner-requested research", "holding_horizon_candidate": "unverified",
        "valuation_check": "current_price_unverified; no_price_dependent_valuation",
        "filing_check": f"SEC companyfacts fetched {fundamental.get('fetched_at', 'unverified')}",
        "earnings_check": f"revenue_yoy_pct={fundamental.get('revenue_yoy_pct') or 'unavailable'}; net_margin_pct={fundamental.get('net_margin_pct') or 'unavailable'}",
        "news_check": "separate_official_evidence_review_required",
        "technical_check": f"current_price_unverified; required_completed_session={expected_session}; outside_current_approved_market_coverage",
        "risk_check": "research_only; missing_current_price; zero_eligible_shares",
        "entry_discipline": "no_entry_or_sizing_without_current_verified_price_and_all_existing_gates",
        "exit_or_trim_conditions": "not_held; no_exit_instruction",
        "recommendation_label": "watch_for_price_evidence", "recommendation_confidence": "unverified",
        "human_action_required": "no",
        "notes": "Owner-requested research retained. Current price and price-dependent scores are unverified; no historical-price substitution or market-scope admission.",
        "primary_source_url": fundamental.get("source_url", ""),
        "filing_source_url": fundamental.get("source_url", ""), "evidence_checked_at": iso_now(),
    })
    return row


def clamp(value: float) -> float:
    return max(0.0, min(10.0, value))


def requested_coverage_tickers() -> set[str]:
    """Keep owner-requested research visible without granting trade eligibility."""

    policy = read_json(TACTICAL_POLICY_PATH)
    tickers = policy.get("coverage_tickers") if isinstance(policy, dict) else None
    if (
        not isinstance(tickers, list)
        or not tickers
        or any(not isinstance(ticker, str) or re.fullmatch(r"[A-Z][A-Z0-9.-]{0,9}", ticker) is None for ticker in tickers)
        or len(set(tickers)) != len(tickers)
    ):
        raise ValueError("requested research coverage must contain unique uppercase ticker symbols")
    return set(tickers)


def selected_tickers() -> tuple[list[str], set[str]]:
    held = {
        row.get("ticker", "").strip().upper()
        for row in read_csv(POSITIONS_PATH)
        if row.get("ticker", "").strip()
    }
    ranked = [
        row for row in read_csv(SIGNAL_SCORES_PATH)
        if row.get("ticker", "").strip().upper() not in held
        and number(row.get("total_score")) not in {None, 0.0}
        and row.get("data_quality_label") in {"ok", "partial"}
    ]
    ranked.sort(key=lambda row: (-float(row["total_score"]), row["ticker"]))
    candidates = [
        row["ticker"].strip().upper() for row in ranked
        if row["ticker"].strip().upper() not in approved_core_tickers()
    ][:3]
    policy = read_json(ROOT / "01_policies/long_horizon_research_policy.json")
    fundamental_queue = fundamentals_candidate_queue(read_csv(FUNDAMENTALS_PATH), held, policy)
    fundamental_candidates = [row["ticker"] for row in fundamental_queue[:policy["candidate_limit"]]]
    requested = requested_coverage_tickers()
    # A maintained company judgment is not a daily rank. Keep its ticker in
    # the existing data scope so the next close can revalidate it, including
    # expired/failed judgments that must retain their reassessment history.
    # This does not admit a new market-data universe or grant any shares.
    retained = retained_company_tickers(held | requested | set(APPROVED_CANDIDATE_TICKERS))
    # A validated handoff gets the same price-dependent packet even if it
    # falls outside the three heuristic leaders. Never infer a financial row.
    from candidate_pricing import priced_tickers
    priced = priced_tickers(ROOT, MARKET_SNAPSHOT_PATH, APPROVED_CANDIDATE_TICKERS)
    return sorted(held | requested | retained | priced | {*approved_core_tickers(), *candidates, *fundamental_candidates}), held


def retained_company_tickers(allowed: set[str]) -> set[str]:
    from thesis_evidence import STORE_REL as THESIS_REL, validate_store as validate_theses
    from company_valuation import STORE_REL as MODEL_REL, validate_store as validate_models
    retained: set[str] = set()
    for relative, validate in ((THESIS_REL, validate_theses), (MODEL_REL, validate_models)):
        path = ROOT / relative
        if not path.is_file():
            continue
        try:
            retained.update(set(validate(read_json(path))) & allowed)
        except (OSError, ValueError, TypeError, KeyError):
            # Invalid shared history cannot supply trustworthy identities.
            # Its downstream source/model validators retain the real failure;
            # unrelated configured research must still be able to proceed.
            continue
    return retained


def main() -> int:
    expected_session = latest_published_market_session(now_et()).isoformat()
    tickers, held = selected_tickers()
    requested = requested_coverage_tickers()
    market = {row.get("ticker", "").strip().upper(): row for row in read_csv(MARKET_SNAPSHOT_PATH)}
    scores = {row.get("ticker", "").strip().upper(): row for row in read_csv(SIGNAL_SCORES_PATH)}
    fundamentals = {row.get("ticker", "").strip().upper(): row for row in read_csv(FUNDAMENTALS_PATH)}
    universe = {row.get("ticker", "").strip().upper(): row for row in read_csv(UNIVERSE_PATH)}
    position_rows = {row.get("ticker", "").strip().upper(): row for row in read_csv(POSITIONS_PATH)}
    material_today = {
        row.get("ticker", "").strip().upper()
        for row in read_csv(EVIDENCE_LEDGER_PATH)
        if row.get("cycle_date") == cycle_date()
        and row.get("material_event") == "yes"
        and row.get("is_new") == "yes"
    }
    rows: list[dict[str, str]] = []
    for ticker in tickers:
        market_row = market.get(ticker, {})
        if not valid_completed_close(market_row, expected_session):
            if requested_only_price_unverified(ticker, held=held, requested=requested,
                                              market_row=market_row, expected_session=expected_session):
                rows.append(price_unverified_research_row(ticker, fundamentals.get(ticker, {}), expected_session))
                continue
            raise ValueError(f"current research baseline lacks a valid completed close for {ticker}")
        score_row = scores.get(ticker, {})
        fundamental = fundamentals.get(ticker, {})
        is_benchmark = is_fund(ticker, root=ROOT, universe=universe)
        if (
            ticker in held
            and not is_benchmark
            and fundamental.get("data_quality") not in {"ok", "partial"}
        ):
            raise ValueError(f"current research baseline lacks SEC fundamentals for held ticker {ticker}")
        yoy = number(fundamental.get("revenue_yoy_pct"))
        margin = number(fundamental.get("net_margin_pct"))
        market_score = number(score_row.get("total_score"))
        if ticker in held and market_score is None:
            market_score = clamp(5.0 + (number(market_row.get("intraday_change_pct")) or 0.0) * 0.5)
        if market_score is None:
            market_score = 5.0
        earnings_score = (
            8.5 if yoy is not None and yoy >= 25
            else 7.5 if yoy is not None and yoy >= 15
            else 6.0 if yoy is not None and yoy >= 5
            else 5.0 if yoy is not None and yoy >= 0
            else 3.5 if yoy is not None else 4.0
        )
        business_score = clamp(
            6.0 + (1.0 if margin is not None and margin >= 0 else 0.0)
            + (0.5 if yoy is not None and yoy >= 15 else 0.0)
        )
        # A filing's existence/materiality says nothing about its direction.
        # Until source-bound interpretation exists, both good and adverse news
        # remain neutral in conviction and trigger the separate event review.
        catalyst_score = 5.0
        theme = universe.get(ticker, {}).get("theme") or ("Current holding" if ticker in held else "Unclassified")
        filing = ("SEC companyfacts not applicable to this fund" if is_benchmark else
                  f"SEC companyfacts refreshed {fundamental['fetched_at']}" if fundamental.get("fetched_at") else
                  "SEC companyfacts unavailable for this issuer")
        position = position_rows.get(ticker, {})
        role = (
            "current_position" if ticker in held and (not is_benchmark or is_core_allocation_ticker(ticker)) else
            "core_allocation_candidate" if is_core_allocation_ticker(ticker) else
            "etf_research_candidate" if is_benchmark else
            "individual_stock_candidate"
        )
        recommendation = (
            "hold_existing" if ticker in held else
            "core_allocation_candidate" if is_core_allocation_ticker(ticker) else
            "watch_for_allocation_review" if is_benchmark else
            "watch_for_valuation"
        )
        primary_url = fundamental.get("source_url", "")
        rows.append({
            "ticker": ticker,
            "research_role": role,
            "current_position_status": position.get("current_action", "not_held"),
            "market_score": f"{market_score:.2f}",
            "portfolio_concentration_status": "calculated_downstream_from_current_shares_and_close",
            "theme": theme,
            "holding_horizon_candidate": position.get("horizon_class", "long_term_research"),
            "valuation_check": (
                "company_valuation_not_applicable_to_etf; allocation_policy_and_portfolio_checks_required"
                if is_benchmark else "deterministic_source_bound_valuation_follows_this_step"
            ),
            "filing_check": filing,
            "earnings_check": f"revenue_yoy_pct={fundamental.get('revenue_yoy_pct') or 'unavailable'}; net_margin_pct={fundamental.get('net_margin_pct') or 'unavailable'}",
            "news_check": "new_material_official_filing" if ticker in material_today else "no_new_material_official_filing_detected",
            "technical_check": f"completed_session={expected_session}; deterministic_market_score={market_score:.2f}",
            "risk_check": "position sizing and caps calculated from current whole shares downstream",
            "entry_discipline": "no purchase without valuation, evidence, portfolio-fit, and whole-share cap checks",
            "exit_or_trim_conditions": position.get("invalidation_rule", "reassess on evidence break or valuation/risk conflict"),
            "recommendation_label": recommendation,
            "recommendation_confidence": "medium_high" if fundamental.get("data_quality") == "ok" or is_benchmark else "medium",
            "human_action_required": "no",
            "notes": ("Current completed close and local positions only. Company financial evidence is missing."
                      if not is_benchmark and not fundamental.get("fetched_at") else
                      "Generated from the current completed close, current SEC evidence, and current local position truth; no stale C5 narrative used."),
            "business_quality_score": f"{business_score:.1f}",
            "earnings_revenue_trend_score": f"{earnings_score:.1f}",
            "valuation_reasonableness_score": "4.0",
            "catalyst_news_quality_score": f"{catalyst_score:.1f}",
            "technical_entry_discipline_score": f"{clamp(market_score):.1f}",
            "portfolio_fit_score": "5.0",
            "primary_source_url": primary_url,
            "filing_source_url": primary_url,
            "market_data_source": market_row.get("data_source", ""),
            "evidence_checked_at": iso_now(),
        })
    atomic_write_csv(OUTPUT_PATH, FIELDS, rows)
    print(
        f"current_research_baseline_rows={len(rows)} held={len(held)} "
        f"market_session={expected_session} stale_c5_used=false"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
