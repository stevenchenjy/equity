"""Source-bound requests for market coverage only, owned by the opportunity journal.

A reviewed handoff can add an independently validated common-stock quote to
one normal market publication. It cannot add a financial fact, plan or order.
"""
from __future__ import annotations

import re

from daily_common import canonical_sha256, latest_published_market_session, read_json, sha256_file
from instrument_metadata import asset_class
import market_backup
import market_splits
from workflow_evaluation import aware

MAX_REQUESTS = 2
ERRORS = (OSError, ValueError, KeyError, IndexError, TypeError, AttributeError)


def _metadata(root, row):
    from score_candidates import LEGACY_TICKERS

    ticker, name = row["ticker"], row["company_name"]
    if (not re.fullmatch(r"[A-Z][A-Z0-9.-]{0,9}", ticker) or ticker in LEGACY_TICKERS
            or row["instrument_kind"] != "stock" or not name.strip() or not name.isprintable()
            or name.lstrip().startswith(("=", "+", "-", "@"))):
        raise ValueError("unsupported_candidate_instrument")
    # The discovery screen supplies common-stock identity. Leave unobserved
    # classifications blank, just as the scoring contract allows.
    seed = dict(ticker=ticker, company_name=name, sector="", industry="", theme="",
                liquidity_tier="", volatility_tier="", is_benchmark="no", max_position_pct="")
    if asset_class(ticker, root=root, universe=[seed]) != "stocks":
        raise ValueError("candidate_classification_conflict")
    return seed


def _request(root, item, current):
    from opportunity_contract import POLICY_REL, inside, require
    from opportunity_evidence import validate_dossier
    from update_research_assessment import validate_assessment

    supported, handoff = item["transitions"][-2:]
    source = handoff["sources"][0]
    assessment = read_json(inside(root, source["path"]))
    require(supported["to_state"] == "research_supported" and supported["sources"] == [source]
            and supported["reason_code"] == "recorded_assessment:" + canonical_sha256(assessment)
            and assessment["request_eligibility_review"] is True, "analyst_handoff_unverified")
    validate_assessment(assessment, root=root, current=current, item={**item, "state": supported["from_state"]})
    require(current < aware(assessment["next_review_at"]), "analyst_reassessment_due")
    attachment = next((t for t in reversed(item["transitions"]) if t["to_state"] == "evidence_attached"), None)
    require(attachment, "analyst_handoff_dossier_missing")
    dossier = read_json(inside(root, attachment["sources"][0]["path"]))
    validate_dossier(dossier, root, current, read_json(root / POLICY_REL)["research_source_max_age_hours"])
    require(dossier["ticker"] == item["ticker"], "research_dossier_identity_invalid")
    discovery = next((o for o in reversed(item["observations"])
                      if o["trigger"] == "independent_broad_discovery"), None)
    require(discovery and discovery["instrument_kind"] == "stock"
            and discovery["evidence"]["metrics"]["ticker"] == item["ticker"],
            "independent_common_stock_identity_required")
    return dict(company_name=discovery["evidence"]["metrics"]["name"],
                observation_id=discovery["observation_id"], assessment_source=source,
                dossier_hash=dossier["dossier_hash"], cik=dossier["financial_row"]["cik"],
                next_review_at=assessment["next_review_at"])


def requests(root, current, covered):
    from opportunity_contract import BASE_REL, read_validated_store

    # These immutable writer files are only a cheap negative hint. An orphan,
    # proposal or edit cannot qualify without the full validated journal.
    directory = root / BASE_REL / "assessments"
    try:
        if not any(read_json(p).get("request_eligibility_review") is True
                   for p in directory.glob("*.json")):
            return []
        _, items, _ = read_validated_store(root, current=current, borrow_history=True)
    except ERRORS:
        return [dict(ticker=None, status="pending", reason="opportunity_journal_unverified")]
    result = []
    slots = MAX_REQUESTS
    for item in sorted(items.values(), key=lambda i: (i["assessment_at"], i["ticker"])):
        ticker = item["ticker"]
        if ticker in covered or item["state"] != "eligibility_review":
            continue
        row = dict(ticker=ticker, opportunity_id=item["opportunity_id"], requested_at=item["assessment_at"],
                   instrument_kind=item["instrument_kind"], status="pending", reason="request_capacity_deferred")
        result.append(row)
        try:
            row.update(_request(root, item, current))
            _metadata(root, row)
            if slots:
                row.update(status="queued", reason="canonical_primary_history_required")
                slots -= 1
        except ERRORS as exc:
            reason = str(exc) if isinstance(exc, ValueError) and re.fullmatch(r"[a-z_]+", str(exc)) else "research_source_unverified"
            row.update(status="rejected", reason=reason)
    return result


def collect(root, current, covered, ledger, fetch):
    """Isolate each option before extending the successful base batch.

    The regular collector has already retained the provider-wide split feed.
    Reuse its exact bytes, without a second calendar request or mixed bases.
    """
    from run_full_universe_market_data import full_universe_rows_are_committable, history_window

    results = requests(root, current, covered)
    additions = []
    start, end = history_window(current)
    for request in results:
        if request["status"] != "queued":
            continue
        ticker = request["ticker"]
        request["status"] = "pending"
        if not ledger or ledger.get("source") != market_splits.SOURCE or not fetch:
            continue
        try:
            digest = ledger["source_response_sha256"]
            payload = read_json(root / market_backup.REL / "splits" / (digest + ".json"))
            if canonical_sha256(payload) != digest:
                raise ValueError("split_ledger_source_changed")
            # load() checks issuer notices and retains unsupported actions.
            actions = market_splits.load(root, None, start, end, [ticker])
            if actions["source_response_sha256"] != digest:
                raise ValueError("split_ledger_source_changed")
            events = actions["events"][ticker]
            rows, history, full, reason = fetch(ticker, events)
            if reason:
                request["reason"] = reason
                continue
            valid, reason = full_universe_rows_are_committable(
                market_rows=rows, tickers=[ticker], held_tickers=[], current=current)
            if not valid or ticker not in full or ticker not in history:
                request["reason"] = reason if not valid else "full_history_incomplete"
                continue
            market_backup.checked_bars(full[ticker]["bars"], end)
            seed = _metadata(root, request)
            request.update(status="priced", reason="canonical_close_verified", market_session=str(end),
                           price=rows[0]["last_price"], source_url=full[ticker]["source_url"],
                           price_basis=rows[0]["price_basis"], split_source_sha256=digest,
                           last_share_change_session=rows[0]["last_share_change_session"])
            additions.append((seed, rows[0], history[ticker], full[ticker], events))
        except ERRORS as exc:
            request["reason"] = (str(exc) if isinstance(exc, ValueError) and re.fullmatch(r"[a-z_]+", str(exc))
                                 else "candidate_history_or_actions_unverified")
    return results, additions


def retained(root, snapshot):
    """Reconstruct only the scope bound to this committed snapshot and history."""
    bundle = market_backup._load_retained_baseline(root)
    if sha256_file(snapshot) != bundle["snapshot_sha256"]:
        raise ValueError("candidate_snapshot_binding_invalid")
    attempts = bundle.get("candidate_pricing", [])
    rows = [a for a in attempts if a["status"] == "priced"]
    if len(rows) > MAX_REQUESTS:
        raise ValueError("candidate_scope_exceeded")
    if rows:
        market_splits.verify(root, bundle)
    for row in rows:
        series = bundle["tickers"][row["ticker"]]
        from opportunity_contract import inside
        source = row["assessment_source"]
        if (sha256_file(inside(root, source["path"])) != source["sha256"]
                or row["market_session"] != bundle["market_session"]
                or row["source_url"] != series["source_url"]
                or row["split_source_sha256"] != bundle["split_ledger"]["source_response_sha256"]
                or row["price"] != f'{series["bars"][-1]["close"]:.4f}'):
            raise ValueError("candidate_pricing_receipt_changed")
    return attempts


def prior_scope(root, snapshot, candidates, universe):
    """The seed stays fixed. Only verified prior admissions extend offline reuse."""
    from daily_common import read_csv
    if len(read_csv(candidates)) <= len(universe):
        return universe
    extra = [_metadata(root, row) for row in retained(root, snapshot) if row["status"] == "priced"]
    return [*universe, *extra]


def priced_tickers(root, snapshot, seed):
    from daily_common import read_csv
    symbols = {r["ticker"] for r in read_csv(root / "03_source_data/equity_research/candidates_with_market_data.csv")}
    extras = symbols - seed
    if extras and extras != {r["ticker"] for r in retained(root, snapshot) if r["status"] == "priced"}:
        raise ValueError("candidate_history_scope_changed")
    return extras


def view(decision, root, current):
    from run_full_universe_market_data import APPROVED_CANDIDATE_TICKERS
    data = root / "03_source_data/equity_research"
    held = {r["ticker"] for r in decision.get("held_position_risk", {}).get("holdings", [])}
    outside = [r for r in decision.get("research_opportunities", {}).get("decision_candidates", [])
               if r["ticker"] not in APPROVED_CANDIDATE_TICKERS and r["ticker"] not in held]
    attempts = {}
    if any(r["state"] == "eligibility_review" or r.get("assessment_at") for r in outside):
        try:
            attempts = {r["ticker"]: r for r in retained(root, data / "market_data_snapshot.csv")}
        except ERRORS:
            attempts = {None: {"status": "pending", "reason": "market_history_binding_unverified"}}
    result = []
    for candidate in outside:
        ticker = candidate["ticker"]
        row = dict(ticker=ticker, instrument_kind=candidate.get("instrument_kind"),
                   first_seen_at=candidate.get("first_seen_at"),
                   observation_id=candidate.get("identity_source_observation"), status="pending",
                   reason="reviewed_analyst_handoff_required", research_blockers=candidate["blockers"],
                   eligible_quantity=0, capital_authority=False)
        if candidate.get("instrument_kind") != "stock":
            row.update(status="rejected", reason="independent_common_stock_identity_required")
        elif candidate["state"] == "eligibility_review" or candidate.get("assessment_at"):
            active = candidate["state"] == "eligibility_review"
            if active:
                row.update(reason="awaiting_next_primary_market_refresh")
            receipt = attempts.get(ticker, attempts.get(None) if active else None)
            if receipt and (not receipt.get("ticker") or receipt.get("opportunity_id") == candidate.get("opportunity_id")
                            and receipt.get("requested_at") == candidate.get("assessment_at")):
                row.update({k: v for k, v in receipt.items() if k != "ticker"})
                # Objective work runs after pricing. A changed dossier reopens
                # research without erasing this close or renewing the request.
                if not active:
                    row.update(status="pending", reason="issuer_reassessment_required")
                if receipt["status"] == "priced" and (row["market_session"] != str(latest_published_market_session(current))
                        or current >= aware(row["next_review_at"])):
                    row.update(status="pending", reason="price_or_assessment_expired")
        result.append(row)
    return result
