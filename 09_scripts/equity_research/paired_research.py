"""Compare explicitly paired, reviewed company sensitivities before funding.

Only the valuation writer's secondary-market and cash-scenario receipts are
read. This projection cannot supply a canonical price, an order or a model
admission. A decision may have no admissible capital pair and still have a
useful relative research conclusion.
"""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal, InvalidOperation
import json

from daily_common import ET, last_completed_market_session, market_session_close, sha256_file
from investment_plans import stamp
from portfolio_comparison import (COST, REVIEW_OUTCOMES, SCENARIO_POLICY, SCENARIOS, amount,
                                  scenario_conclusion, scenario_differences, usd)
from thesis_evidence import _inside
from valuation_input_bundle import _verified_source, validate_and_materialize_bundle

SCHEMA = "equity_paired_cash_study_v1"


def _check(condition, reason):
    if not condition:
        raise ValueError(reason)


def _session_bar(market, day):
    """A one-day bar can be stamped at the open while the last trade is at the close."""
    meta = market["meta"]
    close = market_session_close(day)
    end = close.timestamp()
    start = close.replace(hour=9, minute=30).timestamp()
    trade = meta["regularMarketTime"]
    regular = meta["currentTradingPeriod"]["regular"]
    return (regular["end"] == end and abs(trade - end) <= 60
            and (market["timestamp"] == [trade] or
                 (market["timestamp"] == [start] and regular.get("start") == start)))


def _read(root, ticker, view, current):
    record = view.get("review_record") or {}
    model = record.get("valuation_model") or {}
    if not model or view.get("status") not in {"reviewed", "monitor"} or view.get("reopen_reasons"):
        return None
    reviewed = stamp(record["reviewed_at"])
    if not reviewed <= current < stamp(record["next_review_at"]):
        return None
    path = _inside(root, model["relative_path"])
    _check(sha256_file(path) == model["sha256"], "review_model_changed")
    bundle = json.loads(path.read_bytes())
    row, = [r for r in bundle["records"] if r["ticker"] == ticker]
    scenarios = [s for s in row["sources"] if s["source_type"] == "human_valuation_scenario"]
    if len(scenarios) != 1:
        return None

    def verified(source):
        proof, _ = _verified_source(source, ticker=ticker, packet_as_of=reviewed, project_root=root)
        return json.loads(proof["excerpt_text"])

    try:
        study = verified(scenarios[0])
    except json.JSONDecodeError:
        return None
    if not isinstance(study, dict) or study.get("schema") != SCHEMA:
        return None
    receipts, _ = validate_and_materialize_bundle(bundle, packet_as_of=record["reviewed_at"],
                                                  active_tickers={ticker}, project_root=root)
    _check(len(receipts) == 1 and receipts[0]["sufficiency"]["valuation_sufficient"]
           and not view.get("validation_errors") and record["ticker"] == study["ticker"] == ticker
           and study["role"] in ("incumbent", "challenger") and study["scope"] == "research_only",
           "study_identity_unverified")
    inputs = row["inputs"]
    source, = [s for s in row["sources"] if s["source_type"] == "public_market_valuation_observation"]
    _check(inputs["share_price"]["source_ids"] == [source["source_id"]]
           and source["content_sha256"] == study["quote_response_sha256"]
           and all(inputs[key]["source_ids"] == [scenarios[0]["source_id"]]
                   for key in ("downside_price_assumption", "target_price_assumption")),
           "study_source_identity_changed")
    # Check the actual secondary daily bar against the authored price and
    # session. A research quote must never satisfy the account's market gate.
    quote = verified(source)["chart"]
    market, = quote["result"]
    meta = market["meta"]
    observed = datetime.fromtimestamp(meta["regularMarketTime"], ET)
    session = last_completed_market_session(current).isoformat()
    price = amount(study["closing_price"])
    bar, = market["indicators"]["quote"]
    close, = bar["close"]
    _check(quote.get("error") is None and meta["symbol"] == ticker and meta["currency"] == "USD"
           and meta["instrumentType"] == "EQUITY" and meta["dataGranularity"] == "1d"
           and _session_bar(market, observed.date())
           and observed <= reviewed and str(observed.date()) == session == study["session"]
           and bar["volume"][0] > 0 and not (market.get("events") or {}).get("splits")
           and amount(bar["low"][0]) <= price <= amount(bar["high"][0])
           and abs(amount(close) - price) < Decimal(".005") and price > 0
           and price == amount(meta["regularMarketPrice"]) == amount(inputs["share_price"]["value"]),
           "study_quote_unverified")
    years, discount = study["years"], amount(study["discount_rate"])
    _check(study["basis"] == "discounted_owner_cash_per_share_usd" and type(years) is int
           and 0 < years <= 50 and 0 < discount <= 1
           and record["research_method"]["price_implied_conditions"]["horizon_years"] == years,
           "study_basis_unverified")
    shares = amount(study["diluted_shares_m"])
    cases = study["scenarios"]
    _check(shares > 0 and [s["case"] for s in cases] == list(SCENARIOS), "study_scenarios_missing")
    values = {}
    for case in cases:
        value = amount(case["research_value_per_share"])
        recomputed = amount(case["terminal_cash_m"]) * amount(case["terminal_multiple"]) / shares / (1+discount)**years
        _check(abs(recomputed - value) < Decimal(".00001"), "study_owner_cash_math_changed")
        values[case["case"]] = value
    _check(values["bear"] == amount(inputs["downside_price_assumption"]["value"])
           and values["base"] == amount(inputs["target_price_assumption"]["value"])
           and values["bear"] < values["base"] <= values["bull"], "study_scenarios_inconsistent")
    return dict(ticker=ticker, role=study["role"], peer=study["peer"], session=session,
                horizon_years=years, annual_hurdle=float(discount), basis=study["basis"],
                price=float(price), scenario_prices={k: float(v) for k,v in values.items()},
                review_sha256=record["record_sha256"], model_sha256=model["sha256"],
                quote_sha256=source["content_sha256"], scenario_sha256=scenarios[0]["content_sha256"],
                issuer_update=study["issuer_update"], countercase=study["countercase"], reverse_on=study["reversal"],
                issuer_news_complete=bool(view.get("news_review", {}).get("coverage_complete")),
                expires_at=record["next_review_at"])


def matched(old, new, shares):
    _check(old["role"] == "incumbent" and new["role"] == "challenger"
           and old["peer"] == new["ticker"] and new["peer"] == old["ticker"]
           and old["ticker"] != new["ticker"]
           and all(old[k] == new[k] for k in ("session", "horizon_years", "annual_hurdle", "basis")),
           "study_pair_not_comparable")
    qty = amount(shares)
    capital = qty * amount(old["price"])
    _check(capital > 0, "study_inventory_missing")
    # Fractions here normalize exposure only. They never become proposed legs.
    units = capital * (1-COST) / (amount(new["price"]) * (1+COST))
    outcomes = {}
    for name in SCENARIOS:
        keep = qty * amount(old["scenario_prices"][name])
        switch = units * amount(new["scenario_prices"][name])
        outcomes[name] = dict(retain_usd=usd(keep), switch_usd=usd(switch), difference_usd=usd(switch-keep))
    outcome = scenario_conclusion(outcomes)
    return dict(incumbent=old, challenger=new, capital_usd=usd(capital), recorded_shares=float(qty),
                cost_stress_bps_per_leg=int(COST*10000), outcomes=outcomes, conclusion=outcome,
                **({"scenario_policy": SCENARIO_POLICY} if outcome in REVIEW_OUTCOMES else {}),
                both_below_price=all(c["scenario_prices"]["bull"] < c["price"] for c in (old,new)),
                whole_share_switch_possible=bool(int(qty)*amount(old["price"])*(1-COST) >= amount(new["price"])*(1+COST)),
                probabilities=None, tax_effect="unknown_excluded", funded_shares=0, capital_authority=False,
                scope="Equal-dollar discounted research sensitivities. No execution, sale proceeds or returns assumed.")


def attach(comparison, decision, root, current):
    horizon = decision.get("long_horizon_research", {})
    views = {**horizon.get("candidate_views", {}), **horizon.get("views", {})}
    held = {r["ticker"]:r for r in decision.get("held_positions", [])}
    supported = {}
    issues = []
    for ticker, view in views.items():
        if not isinstance(view, dict):
            continue
        try:
            case = _read(root, ticker, view, current)
            if case:
                supported[ticker] = case
        except (ValueError, KeyError, TypeError, IndexError, ArithmeticError, OSError, AttributeError) as exc:
            if isinstance(view.get("review_record"), dict) and view["review_record"].get("valuation_model"):
                issues.append(f"{ticker}:{exc}" if str(exc).startswith("study_") else f"{ticker}:model_unverified")
    results = []
    for ticker, case in sorted(supported.items()):
        if ticker not in held or case["role"] != "incumbent":
            continue
        try:
            results.append(matched(case, supported[case["peer"]], held[ticker]["current_shares"]))
        except (KeyError, ValueError, TypeError, InvalidOperation):
            issues.append(f"{ticker}:study_pair_not_comparable")
    if results:
        comparison["research_comparisons"] = results
    if issues:
        comparison["research_comparison_issues"] = sorted(issues)


def validate_published_pairs(decision, root, current):
    comparison = decision["capital_decision"].get("portfolio_comparison") or {}
    if comparison.get("research_comparisons"):
        verified = {}
        attach(verified, decision, root, current)
        _check(verified.get("research_comparisons") == comparison["research_comparisons"],
               "study_changed_or_expired_recompose_required")


def lines(pair):
    a,b = pair["incumbent"],pair["challenger"]
    label = {"retain_over_switch":"Retain in this comparison", "challenger_for_review":"Review the challenger",
             "no_consistent_advantage":"No consistent advantage", "mixed_tradeoff":"Mixed tradeoff",
             "review_required":"Tied scenario, review required"}[pair["conclusion"]]
    text = (f"{a['ticker']} vs {b['ticker']} · {label}. {a['session']} research closes "
            f"${a['price']:.2f} and ${b['price']:.2f}. For ${pair['capital_usd']:.2f} at a "
            f"{a['horizon_years']}-year, {a['annual_hurdle']:.0%} hurdle, discounted bear, base and bull values are ")
    def values(k):
        return " / ".join(f"${pair['outcomes'][name][k]:.2f}" for name in SCENARIOS)
    text += f"{values('retain_usd')} vs {values('switch_usd')} after {COST:.1%} per switch leg."
    if pair["conclusion"] in REVIEW_OUTCOMES:
        text += (f" Compared with keeping {a['ticker']}, the switch changes value by "
                 f"{scenario_differences(pair['outcomes'])}. {pair['scenario_policy']}")
    if pair["both_below_price"]:
        text += " Even the bull cases fall short of both prices."
    if not pair["whole_share_switch_possible"]:
        text += " The holding cannot fund a whole-share switch."
    if not (a["issuer_news_complete"] and b["issuer_news_complete"]):
        text += " News review incomplete."
    text += (" Research only. Tax impact unknown." if pair["conclusion"] in REVIEW_OUTCOMES
             else " Research only. Probabilities and taxes unknown.")
    return text
