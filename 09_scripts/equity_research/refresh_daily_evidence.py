#!/usr/bin/env python3
"""Refresh official SEC filing evidence for held and researched tickers.

This module is read-only with respect to public sources. It never reads email
configuration, connects to a broker, or creates orders.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import os
import re
import time
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from daily_common import (
    EVIDENCE_LEDGER_PATH,
    EVIDENCE_STATE_PATH,
    EVIDENCE_STATUS_PATH,
    FUNDAMENTALS_PATH,
    NEW_CANDIDATE_PATH,
    POSITION_RECOMMENDATION_PATH,
    POSITIONS_PATH,
    ROOT,
    SEC_TICKER_MAP_PATH,
    atomic_write_json,
    atomic_write_csv,
    canonical_sha256,
    cycle_date,
    iso_now,
    read_csv,
    read_json,
    log_daily_run,
    append_csv_durable,
    ExclusiveFileLock,
)
from sec_acceptance import (
    AcceptanceIndexError,
    AcceptanceReconciliationError,
    SEC_ACCEPTANCE_RECONCILIATION_LOG_PATH,
    SEC_ACCEPTANCE_INDEX_PATH,
    load_acceptance_reconciliation_log,
    load_immutable_acceptance_index,
    make_acceptance_record,
    normalize_acceptance_timestamp,
    reconcile_current_acceptance_records,
    write_acceptance_reconciliation_log,
)
from sec_acceptance_extensions import (
    SEC_ACCEPTANCE_EXTENSION_AUDIT_PATH,
    SEC_ACCEPTANCE_EXTENSION_DIR,
    SEC_ACCEPTANCE_EXTENSION_LOCK_PATH,
    ExtensionValidationError,
    extension_acceptance_records,
    load_extension_artifacts,
    plan_unindexed_current_records,
    raw_file_sha256,
    validate_extension_admission_audit,
    write_extension_admission_audit,
    write_extension_artifact,
)
from sec_supplemental_facts import NVDA_PRINCIPAL_TAG, supplement_companyfacts
from earnings_incorporation import SecPayload, retain_sec_response, write_selection_receipt
from latest_report_facts import supplement_cached_latest_report
from evidence_scope import NONCOMPANY_BENCHMARKS
from account_common import approved_core_tickers
from sec_acceptance_corrections import (correction_for, corrected_record, fetch_correction,
    load_corrections, reconcile_with_corrections, write_corrections)


SEC_TICKER_URL = "https://www.sec.gov/files/company_tickers.json"
SEC_SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik:010d}.json"
SEC_COMPANYFACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json"
SEC_USER_AGENT_ENV = "PHASE5R_SEC_USER_AGENT"
_SEC_USER_AGENT_MAX_CHARS = 512
# The SEC submissions `recent` arrays can contain issuer-specific legacy rows
# dating back decades. Daily evidence needs a bounded current window; ancient
# malformed legacy metadata must not block current held-company coverage.
SEC_DAILY_SUBMISSION_LOOKBACK_DAYS = 730
RELEVANT_FORMS = {
    "10-K",
    "10-Q",
    "10-Q/A",
    "10-K/A",
    "8-K/A",
    "20-F/A",
    "40-F/A",
    "20-F",
    "40-F",
    "8-K",
    "6-K",
    "DEF 14A",
    "S-3",
    "S-3ASR",
    "424B2",
    "424B3",
    "424B4",
    "424B5",
}
HIGH_MATERIALITY_FORMS = {
    "10-K",
    "10-Q",
    "20-F",
    "40-F",
    "S-3",
    "S-3ASR",
    "424B2",
    "424B3",
    "424B4",
    "424B5",
}
EIGHT_K_MATERIAL_ITEMS = {
    "1.01",
    "1.02",
    "2.01",
    "2.02",
    "2.05",
    "2.06",
    "3.01",
    "3.02",
    "4.01",
    "4.02",
    "5.01",
    "5.02",
    "7.01",
    "8.01",
}
LEDGER_FIELDS = [
    "detected_at",
    "cycle_date",
    "ticker",
    "cik",
    "form",
    "filing_date",
    "accession_number",
    "items",
    "primary_document",
    "source_url",
    "metadata_sha256",
    "is_new",
    "baseline_record",
    "materiality",
    "material_event",
    "review_required",
]
FUNDAMENTAL_FIELDS = [
    "ticker",
    "cik",
    "fetched_at",
    "latest_period_end",
    "latest_frame",
    "revenue_latest",
    "revenue_prior_year",
    "revenue_yoy_pct",
    "revenue_yoy_prior_quarter_pct",
    "net_margin_prior_quarter_pct",
    "prior_quarter_period_end",
    "net_income_latest",
    "net_margin_pct",
    "cash_latest",
    "assets_latest",
    "liabilities_latest",
    "ttm_revenue",
    "ttm_revenue_prior_year",
    "ttm_revenue_yoy_pct",
    "ttm_operating_cash_flow",
    "ttm_capex",
    "ttm_free_cash_flow",
    "ttm_free_cash_flow_margin_pct",
    "diluted_shares_latest",
    "diluted_shares_prior_year",
    "share_dilution_pct",
    "debt_latest",
    "trend_label",
    "data_quality",
    "source_url",
    "financial_period_type",
    "ttm_period_end",
    "selection_version",
    "data_quality_reasons",
    "valuation_input_quality",
    "valuation_input_limitations",
    "field_provenance_json",
]
REVENUE_TAGS = (
    "RevenueFromContractWithCustomerExcludingAssessedTax",
    "RevenueFromContractWithCustomerIncludingAssessedTax",
    "Revenues",
    "SalesRevenueNet",
)
NET_INCOME_TAGS = ("NetIncomeLoss", "ProfitLoss")
CASH_TAGS = (
    "CashAndCashEquivalentsAtCarryingValue",
    "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents",
)
ASSET_TAGS = ("Assets",)
LIABILITY_TAGS = ("Liabilities",)
OPERATING_CASH_FLOW_TAGS = ("NetCashProvidedByUsedInOperatingActivities",)
CAPEX_TAGS = (
    "PaymentsToAcquirePropertyPlantAndEquipment",
    "PaymentsForProceedsFromOtherPropertyPlantAndEquipment",
)
DILUTED_SHARES_TAGS = (
    "WeightedAverageNumberOfDilutedSharesOutstanding",
    "WeightedAverageNumberOfSharesOutstandingBasic",
)
SHARES_OUTSTANDING_TAGS = (
    "EntityCommonStockSharesOutstanding",
    "CommonStockSharesOutstanding",
)
DEBT_CURRENT_TAGS = (
    "LongTermDebtAndFinanceLeaseObligationsCurrent",
    "LongTermDebtCurrent",
)
DEBT_NONCURRENT_TAGS = (
    "LongTermDebtAndFinanceLeaseObligationsNoncurrent",
    "LongTermDebtNoncurrent",
)
SHORT_TERM_DEBT_TAGS = ("ShortTermBorrowings",)
TOTAL_DEBT_TAGS = ("DebtAndCapitalLeaseObligations",)
# DebtCurrent already includes short-term borrowings and the current portion
# of long-term debt. Adding either again would double count that obligation.
COMBINED_CURRENT_DEBT_TAGS = ("DebtCurrent",)
# These are useful disclosures, not synonyms for ALL noncurrent debt. Keep
# them visible when the complete debt scope cannot be established.
PARTIAL_DEBT_TAGS = (
    "ConvertibleLongTermNotesPayable", "ConvertibleDebtNoncurrent",
    "OtherLongTermDebtNoncurrent", "LongTermDebt",
)
REPORT_FORMS = {"10-Q", "10-K", "20-F", "40-F", "10-Q/A", "10-K/A", "20-F/A", "40-F/A"}
FINANCIAL_SELECTION_VERSION = "period_bound_companyfacts_v2"
# Rubrik's official FCF reconciliation separately deducts internal-use
# software, tagged PaymentsForSoftware (Q2 FY2027 10-Q, pp. 9 and 27-28).
# This is an issuer-specific reported definition, not a generic assumption
# that every software payment is outside every issuer's PP&E subtotal.
SEPARATE_SOFTWARE_CAPEX_ISSUERS = {"RBRK"}
# NVIDIA's cash-flow statement labels this broader productive-asset line
# "purchases related to property and equipment and intangible assets". Its
# reported FCF also deducts financed-asset principal; absence is not zero.
# Official definition: SEC 0001045810-25-000207/q2fy26cfocommentary.htm.
PRODUCTIVE_ASSET_CAPEX_ISSUERS = {"NVDA"}



def approved_inline_tags() -> set[str]:
    return set().union(REVENUE_TAGS, NET_INCOME_TAGS, CASH_TAGS,
        ASSET_TAGS, LIABILITY_TAGS, OPERATING_CASH_FLOW_TAGS, CAPEX_TAGS,
        DILUTED_SHARES_TAGS, SHARES_OUTSTANDING_TAGS, DEBT_CURRENT_TAGS,
        DEBT_NONCURRENT_TAGS, SHORT_TERM_DEBT_TAGS, TOTAL_DEBT_TAGS,
        COMBINED_CURRENT_DEBT_TAGS, PARTIAL_DEBT_TAGS,
        {"PaymentsForSoftware", "PaymentsToAcquireProductiveAssets"})


def request_json(url: str, user_agent: str) -> Any:
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": user_agent,
            "Accept": "application/json",
            "Accept-Encoding": "identity",
        },
    )
    # One transient retry handles a short public-endpoint outage without a
    # request storm. The enclosing scheduler still bounds the complete run.
    maximum_bytes = 30 * 1024 * 1024
    for attempt in range(2):
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                payload = response.read(maximum_bytes + 1)
                if len(payload) > maximum_bytes:
                    raise ValueError("SEC JSON response exceeds size cap")
                value = json.loads(payload.decode("utf-8"))
                receipt = retain_sec_response(payload, url=url, retrieved_at=iso_now(), root=ROOT)
                if receipt:
                    value = SecPayload(value)
                    value.receipt = receipt
                return value
        except urllib.error.HTTPError as exc:
            if attempt or (exc.code != 429 and not 500 <= exc.code <= 599):
                raise
        except (urllib.error.URLError, TimeoutError):
            if attempt:
                raise
        time.sleep(1.0)
    raise RuntimeError("SEC JSON retry budget exhausted")


def researched_tickers() -> tuple[list[str], list[str]]:
    held = {
        row.get("ticker", "").strip().upper()
        for row in read_csv(POSITIONS_PATH)
        if row.get("ticker", "").strip()
    }
    watched: set[str] = set()
    # Every active company receives fundamental coverage before ranking.
    # Yesterday's price/volume winners cannot define today's research queue.
    universe_path = ROOT / "03_source_data" / "equity_research" / "universe_seed.csv"
    watched.update(
        row["ticker"].strip().upper()
        for row in read_csv(universe_path)
        if row.get("ticker", "").strip()
        and row.get("is_benchmark", "").strip().lower() != "yes"
    )
    # An admitted price puts the issuer through normal SEC selection even
    # when the watchlist heuristic ranks it below the first eight.
    from candidate_pricing import priced_tickers
    from run_full_universe_market_data import APPROVED_CANDIDATE_TICKERS
    watched.update(priced_tickers(ROOT, universe_path.with_name("market_data_snapshot.csv"),
                                  APPROVED_CANDIDATE_TICKERS))
    for source in (POSITION_RECOMMENDATION_PATH, NEW_CANDIDATE_PATH):
        for row in read_csv(source):
            ticker = row.get("ticker", "").strip().upper()
            if ticker:
                watched.add(ticker)
    score_path = ROOT / "03_source_data" / "equity_research" / "signal_scores.csv"
    current_scores = [
        row for row in read_csv(score_path)
        if row.get("ticker", "").strip()
        and row.get("data_quality_label") in {"ok", "partial"}
        and row.get("total_score", "").strip()
    ]
    current_scores.sort(key=lambda row: (-float(row["total_score"]), row["ticker"]))
    watched.update(approved_core_tickers())
    watched.update(
        row["ticker"].strip().upper()
        for row in current_scores[:8]
        if row["ticker"].strip().upper() not in approved_core_tickers()
    )
    return sorted(held), sorted(watched | held)


def company_fundamentals_required(ticker: str) -> bool:
    """ETF research does not use company XBRL; this grants no core allocation."""

    return ticker.strip().upper() not in NONCOMPANY_BENCHMARKS


def load_ticker_map(user_agent: str, force: bool) -> dict[str, int]:
    cache_fresh = (
        SEC_TICKER_MAP_PATH.exists()
        and (time.time() - SEC_TICKER_MAP_PATH.stat().st_mtime) < 24 * 60 * 60
    )
    if cache_fresh and not force:
        cached = read_json(SEC_TICKER_MAP_PATH, {})
        return {str(key).upper(): int(value) for key, value in cached.items()}
    raw = request_json(SEC_TICKER_URL, user_agent)
    ticker_map = {
        str(record["ticker"]).upper(): int(record["cik_str"])
        for record in raw.values()
        if record.get("ticker") and record.get("cik_str")
    }
    atomic_write_json(SEC_TICKER_MAP_PATH, ticker_map)
    return ticker_map


def recent_filings(
    payload: dict[str, Any],
    *,
    as_of: date | None = None,
) -> list[dict[str, str]]:
    recent = payload.get("filings", {}).get("recent", {})
    accessions = recent.get("accessionNumber", [])
    rows: list[dict[str, str]] = []
    oldest_in_scope = (
        as_of - timedelta(days=SEC_DAILY_SUBMISSION_LOOKBACK_DAYS)
        if as_of is not None
        else None
    )
    for index, accession in enumerate(accessions):
        def value(field: str) -> str:
            values = recent.get(field, [])
            return str(values[index]).strip() if index < len(values) else ""

        form = value("form")
        if form not in RELEVANT_FORMS:
            continue
        filing_date = value("filingDate")
        if oldest_in_scope is not None:
            try:
                filing_day = date.fromisoformat(filing_date)
            except ValueError:
                # Keep malformed in-scope-looking metadata so the acceptance
                # validator fails closed instead of silently discarding it.
                filing_day = None
            if filing_day is not None and filing_day < oldest_in_scope:
                continue
        rows.append(
            {
                "accession_number": str(accession).strip(),
                "form": form,
                "filing_date": filing_date,
                "report_date": value("reportDate"),
                "accepted_at": normalize_acceptance_timestamp(
                    value("acceptanceDateTime")
                ),
                "items": value("items"),
                "primary_document": value("primaryDocument"),
            }
        )
    return rows


def current_submission_entity_name(
    payload: dict[str, Any],
    *,
    ticker: str,
    cik: int,
) -> str:
    """Prove that the current SEC submission endpoint identifies this issuer.

    The extension policy relies only on the approved SEC submissions endpoint.
    Its top-level CIK and ticker list must independently agree with the ticker
    map used to construct that endpoint; the bounded official issuer name is
    then retained in a separate extension artifact for auditability.
    """

    if not isinstance(payload, dict):
        raise ExtensionValidationError("SEC acceptance extension submission payload is invalid")
    response_cik = str(payload.get("cik", "")).strip()
    if not response_cik.isdigit() or int(response_cik) != cik:
        raise ExtensionValidationError("SEC acceptance extension CIK identity conflict")
    tickers = payload.get("tickers")
    if not isinstance(tickers, list) or ticker not in {
        str(value).strip().upper() for value in tickers
    }:
        raise ExtensionValidationError("SEC acceptance extension ticker identity conflict")
    entity_name = str(payload.get("name", "")).strip()
    if (
        not entity_name
        or len(entity_name) > 256
        or any(ord(character) < 32 for character in entity_name)
    ):
        raise ExtensionValidationError("SEC acceptance extension entity identity conflict")
    return entity_name


def fact_units(
    payload: dict[str, Any], tags: tuple[str, ...], unit: str = "USD",
    *, as_of: datetime | None = None,
    acceptance_by_accession: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    """Collect all approved aliases, retaining exact units and availability.

    Tag preference breaks ties for the *same* economic period; it must never
    hide a later period under a successor tag. SEC ``filed`` has date precision,
    not an acceptance time. Without an indexed acceptance timestamp, use the
    following New York midnight as conservative availability, never fetched_at.
    """
    facts = payload.get("facts", {})
    values_out = []
    if as_of is not None and as_of.tzinfo is None:
        raise ValueError("companyfacts as_of must be timezone aware")
    for taxonomy in ("us-gaap", "ifrs-full", "dei", "nvda"):
        taxonomy_facts = facts.get(taxonomy, {})
        for priority, tag in enumerate(tags):
            record = taxonomy_facts.get(tag, {})
            units = record.get("units", {})
            values = units.get(unit, [])
            for item in values:
                value = item.get("val")
                verified_earnings_shares = (
                    item.get('form') == '8-K' and taxonomy == 'us-gaap'
                    and tag == 'WeightedAverageNumberOfDilutedSharesOutstanding' and unit == 'shares'
                    and item.get('_source_kind') == 'sec_earnings_exhibit'
                    and bool(re.fullmatch(r'[0-9a-f]{64}', str(item.get('_raw_sha256', ''))))
                    and (item.get('_source_ticker'), item.get('_source_cik')) in {('MSFT', 789019), ('MU', 723125)}
                    and payload.get('cik') == item.get('_source_cik')
                    and bool(re.fullmatch(r'\d{10}-\d{2}-\d{6}', str(item.get('accn', ''))))
                    and str(item.get('_source_url', '')).startswith(
                        f'https://www.sec.gov/Archives/edgar/data/{item.get("_source_cik")}/{str(item.get("accn", "")).replace("-", "")}/')
                    and bool(re.fullmatch(r'[0-9a-f]{64}', str(item.get('_parent_raw_sha256', ''))))
                    and bool(item.get('_source_accepted_at')) and bool(item.get('_raw_path'))
                    and (item.get('_source_ticker') != 'MU' or bool(item.get('_period_support'))))
                if (not isinstance(value, (int, float)) or isinstance(value, bool)
                        or not math.isfinite(value) or (item.get("form") not in REPORT_FORMS and not verified_earnings_shares)):
                    continue
                try:
                    end = date.fromisoformat(str(item.get("end", "")))
                    filed = date.fromisoformat(str(item.get("filed", "")))
                    accepted = (acceptance_by_accession or {}).get(str(item.get("accn", "")))
                    if verified_earnings_shares and not accepted:
                        continue  # Furnished facts require the exact admitted parent time.
                    if accepted:
                        available = datetime.fromisoformat(accepted.replace("Z", "+00:00"))
                        if available.tzinfo is None:
                            continue
                        availability_basis = "official_acceptance_timestamp"
                        if verified_earnings_shares and datetime.fromisoformat(item['_source_accepted_at'].replace('Z', '+00:00')) != available:
                            continue
                    else:
                        available = datetime.combine(
                            filed + timedelta(days=1), datetime.min.time(),
                            tzinfo=ZoneInfo("America/New_York"),
                        )
                        availability_basis = "conservative_end_of_filed_day"
                    if verified_earnings_shares and item.get('_period_support'):
                        period_available = datetime.fromisoformat(item['_period_support']['_available_at_utc'])
                        if period_available.tzinfo is None:
                            continue
                        if period_available > available:
                            available = period_available
                            availability_basis = 'official_filing_and_fiscal_period_support'
                except (ValueError, TypeError, KeyError):
                    continue
                if end > filed or (as_of is not None and available > as_of):
                    continue
                values_out.append({
                    **item, "_taxonomy": taxonomy, "_tag": tag, "_unit": unit,
                    "_priority": priority,
                    "_available_at_utc": available.astimezone(timezone.utc).isoformat(),
                    "_availability_basis": availability_basis,
                })
    return values_out


def _selection_key(item: dict[str, Any]) -> tuple[str, int, str]:
    return (str(item.get("filed", "")), -int(item.get("_priority", 0)), str(item.get("accn", "")))


def _same_basis(*items: dict[str, Any]) -> bool:
    return len({(item.get("_taxonomy"), item.get("_tag"), item.get("_unit")) for item in items}) == 1


def _has_accession_provenance(item: dict[str, Any]) -> bool:
    components = item.get("_components")
    return (all(_has_accession_provenance(component) for component in components)
            if components else bool(re.fullmatch(r"\d{10}-\d{2}-\d{6}", str(item.get("accn", "")))))


def _derived_fact(
    components: list[dict[str, Any]], *, start: str, end: str,
    value: float, derivation: str,
) -> dict[str, Any]:
    latest_available = max(components, key=lambda item: str(item.get("_available_at_utc", "")))
    return {
        **latest_available, "start": start, "end": end, "val": value,
        "frame": "", "_derivation": derivation, "_components": components,
    }


def quarterly_values(
    payload: dict[str, Any], tags: tuple[str, ...], unit: str = "USD", **selection: Any,
) -> list[dict[str, Any]]:
    """Use actual dates, including unframed facts and derivable fiscal Q4.

    Weighted-average shares are not additive: annual shares minus nine-month
    shares is invalid and is deliberately never used to manufacture a quarter.
    """
    values = duration_values(payload, tags, unit, **selection)
    selected = {(item["start"], item["end"]): item for item in values if 60 <= _duration_days(item) <= 130}
    if unit == "USD":
        for current in values:
            if not 140 <= _duration_days(current) <= 400:
                continue
            earlier = [item for item in values if item["start"] == current["start"]
                       and 60 <= (date.fromisoformat(current["end"]) - date.fromisoformat(item["end"])).days <= 130
                       and _same_basis(current, item)]
            if not earlier:
                continue
            previous = max(earlier, key=lambda item: (item["end"], _selection_key(item)))
            start = (date.fromisoformat(previous["end"]) + timedelta(days=1)).isoformat()
            key = (start, current["end"])
            if key not in selected:
                selected[key] = _derived_fact(
                    [current, previous], start=start, end=current["end"],
                    value=float(current["val"]) - float(previous["val"]),
                    derivation="same_fiscal_start_duration_less_prior_ytd",
                )
    return sorted(selected.values(), key=lambda item: (item["end"], item["start"], _selection_key(item)))


def duration_values(
    payload: dict[str, Any], tags: tuple[str, ...], unit: str = "USD", **selection: Any,
) -> list[dict[str, Any]]:
    """Return one latest-filed consolidated fact for each duration period."""

    selected: dict[tuple[str, str], dict[str, Any]] = {}
    for item in fact_units(payload, tags, unit, **selection):
        try:
            start = datetime.fromisoformat(str(item.get("start", ""))).date()
            end = datetime.fromisoformat(str(item.get("end", ""))).date()
        except ValueError:
            continue
        if start >= end:
            continue
        key = (start.isoformat(), end.isoformat())
        current = selected.get(key)
        if current is None or _selection_key(item) > _selection_key(current):
            selected[key] = item
    return sorted(
        selected.values(),
        key=lambda item: (
            str(item.get("end", "")),
            str(item.get("start", "")),
            str(item.get("filed", "")),
        ),
    )


def latest_instant(
    payload: dict[str, Any], tags: tuple[str, ...], unit: str = "USD", **selection: Any,
) -> float | None:
    latest = instant_fact(payload, tags, unit, **selection)
    return None if latest is None else float(latest["val"])


def instant_fact(
    payload: dict[str, Any], tags: tuple[str, ...], unit: str = "USD",
    *, target_end: str | None = None, **selection: Any,
) -> dict[str, Any] | None:
    values = [item for item in fact_units(payload, tags, unit, **selection)
              if not item.get("start") and (target_end is None or item["end"] == target_end)]
    if not values:
        return None
    return max(values, key=lambda item: (str(item["end"]), _selection_key(item)))


def _duration_days(item: dict[str, Any]) -> int:
    start = date.fromisoformat(str(item["start"]))
    end = date.fromisoformat(str(item["end"]))
    return (end - start).days


def _ttm_at(
    values: list[dict[str, Any]], target_end: date
) -> float | None:
    fact = _ttm_fact_at(values, target_end)
    return None if fact is None else float(fact["val"])


def _ttm_fact_at(
    values: list[dict[str, Any]], target_end: date,
) -> dict[str, Any] | None:
    """Derive TTM from an annual fact or annual + YTD - prior YTD."""

    annual = [
        item for item in values
        if date.fromisoformat(str(item["end"])) == target_end
        and 350 <= _duration_days(item) <= 380
    ]
    if annual:
        return max(annual, key=_selection_key)

    current_ytd = [
        item for item in values
        if date.fromisoformat(str(item["end"])) == target_end
        and 60 <= _duration_days(item) <= 300
    ]
    if not current_ytd:
        return None
    current = max(current_ytd, key=_duration_days)
    current_start = date.fromisoformat(str(current["start"]))
    prior_annual = [
        item for item in values
        if 350 <= _duration_days(item) <= 380
        and (current_start - date.fromisoformat(str(item["end"]))).days == 1
        and _same_basis(current, item)
    ]
    if not prior_annual:
        return None
    annual_item = max(
        prior_annual,
        key=lambda item: (
            str(item.get("end", "")),
            str(item.get("filed", "")),
        ),
    )
    comparable = [
        item for item in values
        if item["start"] == annual_item["start"]
        and 350 <= (
            target_end - date.fromisoformat(str(item["end"]))
        ).days <= 380
        and abs(_duration_days(item) - _duration_days(current)) <= 14
        and _same_basis(current, annual_item, item)
    ]
    if not comparable:
        return None
    prior_ytd = min(
        comparable,
        key=lambda item: (
            abs((target_end - date.fromisoformat(str(item["end"]))).days - 365),
            abs(_duration_days(item) - _duration_days(current)),
            -int(str(item.get("filed", "0000-00-00")).replace("-", "") or 0),
        ),
    )
    return _derived_fact(
        [annual_item, current, prior_ytd],
        start=(date.fromisoformat(str(prior_ytd["end"])) + timedelta(days=1)).isoformat(),
        end=target_end.isoformat(),
        value=float(annual_item["val"]) + float(current["val"]) - float(prior_ytd["val"]),
        derivation="prior_annual_plus_current_ytd_less_comparable_prior_ytd",
    )


def trailing_twelve_values(
    payload: dict[str, Any], tags: tuple[str, ...], unit: str = "USD",
    *, target_end: date | None = None, **selection: Any,
) -> tuple[float | None, float | None]:
    """Return current and prior TTM values without summing gapped quarters."""

    values = duration_values(payload, tags, unit, **selection)
    if not values:
        return None, None
    target_end = target_end or max(date.fromisoformat(str(item["end"])) for item in values)
    prior_ends = sorted(
        {
            date.fromisoformat(str(item["end"]))
            for item in values
            if 350 <= (
                target_end - date.fromisoformat(str(item["end"]))
            ).days <= 380
        },
        key=lambda candidate: abs((target_end - candidate).days - 365),
    )
    prior_end = prior_ends[0] if prior_ends else None
    return (
        _ttm_at(values, target_end),
        _ttm_at(values, prior_end) if prior_end is not None else None,
    )


def money(value: float | None) -> str:
    return "" if value is None else f"{value:.2f}"


def fact_provenance(item: dict[str, Any] | None) -> dict[str, Any]:
    if item is None:
        return {"status": "not_reported_for_required_period"}
    result = {key: item.get(key, "") for key in ("start", "end", "filed", "accn", "form", "frame", "val")}
    result.update({
        "taxonomy": item.get("_taxonomy", ""), "tag": item.get("_tag", ""),
        "unit": item.get("_unit", ""),
        "available_at_utc": item.get("_available_at_utc", ""),
        "availability_basis": item.get("_availability_basis", ""),
        "derivation": item.get("_derivation", "reported_fact"),
        "status": "available",
    })
    for key in ("source_url", "raw_sha256", "raw_path", "context_id", "fact_id", "source_kind", "reported_label",
                "source_ticker", "source_cik", "source_accepted_at", "parent_raw_sha256", "parent_source_url", "fiscal_quarter_label"):
        if item.get("_" + key):
            result[key] = item["_" + key]
    if item.get("_components"):
        result["components"] = [fact_provenance(component) for component in item["_components"]]
    if item.get('_period_support'):
        result['period_support'] = fact_provenance(item['_period_support'])
    return result


def _derived_provenance(
    components: list[dict[str, Any] | None], value: float | None,
    *, derivation: str, unit: str,
) -> dict[str, Any]:
    if value is None or any(item is None for item in components):
        return fact_provenance(None)
    derived = _derived_fact(
        components, start=components[0].get("start", ""), end=components[0]["end"],
        value=value, derivation=derivation,
    )
    derived["_unit"] = unit
    return fact_provenance(derived)


def _period_match(values: list[dict[str, Any]], anchor: dict[str, Any] | None) -> dict[str, Any] | None:
    if anchor is None:
        return None
    matches = [item for item in values if item["start"] == anchor["start"] and item["end"] == anchor["end"]]
    return max(matches, key=_selection_key) if matches else None


def _prior_period(values: list[dict[str, Any]], anchor: dict[str, Any] | None) -> dict[str, Any] | None:
    if anchor is None:
        return None
    end = date.fromisoformat(anchor["end"])
    matches = [item for item in values
               if 350 <= (end - date.fromisoformat(item["end"])).days <= 380
               and abs(_duration_days(item) - _duration_days(anchor)) <= 14
               and _same_basis(item, anchor)]
    return min(matches, key=lambda item: (abs((end - date.fromisoformat(item["end"])).days - 365),
                                          abs(_duration_days(item) - _duration_days(anchor)))) if matches else None


def _debt_fact(payload: dict[str, Any], target_end: str, **selection: Any) -> tuple[dict[str, Any] | None, list[dict[str, Any] | None]]:
    total = instant_fact(payload, TOTAL_DEBT_TAGS, target_end=target_end, **selection)
    if total is not None:
        return total, [total]
    reported = instant_fact(payload, ('LongTermDebt',), target_end=target_end, **selection)
    current_part = instant_fact(payload, ('LongTermDebtCurrent',), target_end=target_end, **selection)
    noncurrent_part = instant_fact(payload, ('LongTermDebtNoncurrent',), target_end=target_end, **selection)
    separate_short_term = instant_fact(payload, SHORT_TERM_DEBT_TAGS, target_end=target_end, **selection)
    known_current_total = instant_fact(payload, COMBINED_CURRENT_DEBT_TAGS, target_end=target_end, **selection)
    if (reported and reported.get('_reported_label') == 'Total debt'
            and bool(re.fullmatch(r'[0-9a-f]{64}', str(reported.get('_raw_sha256', ''))))
            and bool(reported.get('_raw_path'))
            and current_part is not None and noncurrent_part is not None
            and (separate_short_term is None or float(separate_short_term['val']) == 0)
            and (known_current_total is None or float(known_current_total['val']) == float(current_part['val']))
            and len({p['accn'] for p in (reported, current_part, noncurrent_part)}) == 1
            and all(p.get('_raw_sha256') == reported['_raw_sha256'] for p in (current_part, noncurrent_part))
            and all(float(p['val']) >= 0 for p in (reported, current_part, noncurrent_part))
            and abs(float(reported['val']) - float(current_part['val']) - float(noncurrent_part['val'])) <= .01):
        # Admit the explicitly labelled reported total; no absent short-term
        # borrowing fact is created or treated as zero.
        reported = {**reported, '_derivation': 'explicit_reported_total_debt_reconciled_to_current_and_noncurrent',
                    '_components': [current_part, noncurrent_part]}
        return reported, [reported, current_part, noncurrent_part]
    combined_current = instant_fact(payload, COMBINED_CURRENT_DEBT_TAGS, target_end=target_end, **selection)
    # Match the scope of DebtCurrent: interest-bearing debt excluding leases.
    noncurrent_debt = instant_fact(payload, ("LongTermDebtNoncurrent",), target_end=target_end, **selection)
    if combined_current is not None and noncurrent_debt is not None:
        parts = [combined_current, noncurrent_debt]
        # Do not combine separately restated presentations of one balance.
        if len({part["accn"] for part in parts}) == 1 and all(float(part["val"]) >= 0 for part in parts):
            return _derived_fact(
                parts, start="", end=target_end,
                value=sum(float(part["val"]) for part in parts),
                derivation="reported_combined_current_debt_plus_noncurrent_debt",
            ), parts
    parts = [instant_fact(payload, tags, target_end=target_end, **selection)
             for tags in (DEBT_CURRENT_TAGS, DEBT_NONCURRENT_TAGS, SHORT_TERM_DEBT_TAGS)]
    # An absent current portion or short-term borrowing line is not evidence
    # of zero. Do not call a partially disclosed long-term balance total debt.
    if any(item is None for item in parts):
        partial = [instant_fact(payload, (tag,), target_end=target_end, **selection)
                   for tag in PARTIAL_DEBT_TAGS]
        return None, parts + [item for item in [combined_current, *partial] if item is not None]
    current, noncurrent, short_term = parts
    current_has_leases = "FinanceLease" in current["_tag"]
    noncurrent_has_leases = "FinanceLease" in noncurrent["_tag"]
    if (current_has_leases != noncurrent_has_leases
            or len({part["accn"] for part in parts}) != 1
            or any(float(part["val"]) < 0 for part in parts)):
        return None, parts
    return _derived_fact(
        parts, start="", end=target_end,
        value=sum(float(item["val"]) for item in parts),
        derivation="reported_current_and_noncurrent_long_term_debt_plus_reported_short_term_borrowings",
    ), parts


def fundamental_row(
    ticker: str, cik: int, payload: dict[str, Any], fetched_at: str,
    *, acceptance_by_accession: dict[str, str] | None = None,
) -> dict[str, str]:
    as_of = datetime.fromisoformat(fetched_at.replace("Z", "+00:00"))
    if as_of.tzinfo is None:
        raise ValueError("fundamentals fetched_at must be timezone aware")
    response_cik = payload.get("cik")
    if response_cik is not None and int(response_cik) != cik:
        raise ValueError("SEC companyfacts CIK identity conflict")
    selection = {"as_of": as_of, "acceptance_by_accession": acceptance_by_accession}
    revenue = quarterly_values(payload, REVENUE_TAGS, **selection)
    revenue_durations = duration_values(payload, REVENUE_TAGS, **selection)
    newest_end = max((item["end"] for item in revenue_durations), default="")
    current_quarters = [item for item in revenue if item["end"] == newest_end]
    annuals = [item for item in revenue_durations if item["end"] == newest_end and 350 <= _duration_days(item) <= 380]
    latest = max(current_quarters, key=_selection_key) if current_quarters else (
        max(annuals, key=_selection_key) if annuals else None
    )
    # Do not silently retain a stale quarter when the latest annual cannot be
    # disaggregated. An annual-only issuer remains annual, explicitly labelled.
    period_type = "quarter" if current_quarters else "annual" if latest else "unavailable"
    comparable_revenues = revenue if period_type == "quarter" else revenue_durations
    latest_frame = str(latest.get("frame") or f"{latest['start']}/{latest['end']}") if latest else ""
    prior = _prior_period(comparable_revenues, latest)
    revenue_latest = float(latest["val"]) if latest else None
    revenue_prior = float(prior["val"]) if prior else None
    revenue_yoy = (
        (revenue_latest / revenue_prior - 1.0) * 100.0
        if revenue_latest is not None and revenue_prior not in {None, 0.0}
        else None
    )
    net_income_values = (quarterly_values if period_type == "quarter" else duration_values)(payload, NET_INCOME_TAGS, **selection)
    net_income_match = _period_match(net_income_values, latest)
    net_income = float(net_income_match["val"]) if net_income_match else None
    net_margin = (
        net_income / revenue_latest * 100.0
        if net_income is not None and revenue_latest not in {None, 0.0}
        else None
    )
    preceding = [item for item in revenue
                 if latest and period_type == "quarter"
                 and (date.fromisoformat(latest["start"]) - date.fromisoformat(item["end"])).days == 1]
    prior_quarter = max(preceding, key=_selection_key) if preceding else None
    prior_quarter_year = _prior_period(revenue, prior_quarter)
    prior_quarter_yoy = (
        (float(prior_quarter["val"]) / float(prior_quarter_year["val"]) - 1.0) * 100.0
        if prior_quarter and prior_quarter_year and float(prior_quarter_year["val"]) != 0 else None
    )
    prior_quarter_income = _period_match(net_income_values, prior_quarter)
    prior_quarter_margin = (
        float(prior_quarter_income["val"]) / float(prior_quarter["val"]) * 100.0
        if prior_quarter_income and prior_quarter and float(prior_quarter["val"]) != 0 else None
    )
    anchor_end = latest["end"] if latest else ""
    cash_fact = instant_fact(payload, CASH_TAGS, target_end=anchor_end, **selection)
    assets_fact = instant_fact(payload, ASSET_TAGS, target_end=anchor_end, **selection)
    liabilities_fact = instant_fact(payload, LIABILITY_TAGS, target_end=anchor_end, **selection)
    cash = float(cash_fact["val"]) if cash_fact else None
    assets = float(assets_fact["val"]) if assets_fact else None
    liabilities = float(liabilities_fact["val"]) if liabilities_fact else None
    target_end = date.fromisoformat(anchor_end) if anchor_end else None
    ttm_revenue_fact = _ttm_fact_at(revenue_durations, target_end) if target_end else None
    ttm_prior_fact = _ttm_fact_at(revenue_durations, date.fromisoformat(prior["end"])) if prior else None
    ttm_revenue = float(ttm_revenue_fact["val"]) if ttm_revenue_fact else None
    ttm_revenue_prior = float(ttm_prior_fact["val"]) if ttm_prior_fact else None
    ttm_revenue_yoy = (
        (ttm_revenue / ttm_revenue_prior - 1.0) * 100.0
        if ttm_revenue is not None and ttm_revenue_prior not in {None, 0.0}
        else None
    )
    ocf_fact = _ttm_fact_at(duration_values(payload, OPERATING_CASH_FLOW_TAGS, **selection), target_end) if target_end else None
    capex_fact = _ttm_fact_at(duration_values(payload, CAPEX_TAGS, **selection), target_end) if target_end else None
    # Amazon's verified Q2 2026 statement tags the gross cash PPE row with
    # PaymentsToAcquireProductiveAssets. Admit only that exact consolidated
    # row from the hash-verified periodic report; the generic tag alone does
    # not establish scope. Do not net sales/incentives or apply NVIDIA's
    # separately disclosed financed-asset-principal definition to Amazon.
    amzn_gross_ppe = False
    if ticker == 'AMZN' and cik == 1018724 and capex_fact is None and target_end:
        values = [item for item in duration_values(payload, ('PaymentsToAcquireProductiveAssets',), **selection)
                  if item.get('_reported_label') == 'Purchases of property and equipment'
                  and re.fullmatch(r'[0-9a-f]{64}', str(item.get('_raw_sha256', '')))
                  and str(item.get('_source_url', '')).startswith(
                      f'https://www.sec.gov/Archives/edgar/data/1018724/{str(item.get("accn", "")).replace("-", "")}/')]
        capex_fact = _ttm_fact_at(values, target_end)
        amzn_gross_ppe = capex_fact is not None
    if ticker in PRODUCTIVE_ASSET_CAPEX_ISSUERS:
        capex_fact = _ttm_fact_at(
            duration_values(payload, ("PaymentsToAcquireProductiveAssets",), **selection), target_end
        ) if target_end else None
    capex_components = [capex_fact]
    if ticker in PRODUCTIVE_ASSET_CAPEX_ISSUERS:
        principal_fact = _ttm_fact_at(
            duration_values(payload, (NVDA_PRINCIPAL_TAG,), **selection), target_end
        ) if target_end else None
        capex_components.append(principal_fact)
        if (capex_fact is not None and principal_fact is not None
                and capex_fact["start"] == principal_fact["start"]
                and capex_fact["end"] == principal_fact["end"]):
            capex_fact = _derived_fact(
                capex_components, start=capex_fact["start"], end=capex_fact["end"],
                value=sum(float(part["val"]) for part in capex_components),
                derivation="reported_productive_asset_purchases_plus_financed_asset_principal",
            )
            capex_fact["_taxonomy"] = "derived"
            capex_fact["_tag"] = "CapitalExpenditureIncludingFinancedAssetPrincipal"
        else:
            capex_fact = None
    if ticker in SEPARATE_SOFTWARE_CAPEX_ISSUERS:
        software_fact = _ttm_fact_at(duration_values(payload, ("PaymentsForSoftware",), **selection), target_end) if target_end else None
        capex_components.append(software_fact)
        if (capex_fact is not None and software_fact is not None
                and capex_fact["_tag"] == "PaymentsToAcquirePropertyPlantAndEquipment"
                and capex_fact["start"] == software_fact["start"]
                and capex_fact["end"] == software_fact["end"]):
            capex_fact = _derived_fact(
                capex_components, start=capex_fact["start"], end=capex_fact["end"],
                value=sum(float(part["val"]) for part in capex_components),
                derivation="reported_ppe_plus_separately_disclosed_internal_use_software",
            )
            capex_fact["_taxonomy"] = "derived"
            capex_fact["_tag"] = "CapitalExpenditureIncludingSeparatelyReportedSoftware"
        else:
            # A known required expenditure may not be silently treated as 0.
            capex_fact = None
    operating_cash_flow = float(ocf_fact["val"]) if ocf_fact else None
    capex = float(capex_fact["val"]) if capex_fact else None
    free_cash_flow = (
        operating_cash_flow - capex
        if operating_cash_flow is not None and capex is not None
        and ocf_fact["start"] == capex_fact["start"]
        and (ttm_revenue_fact is None or ocf_fact["start"] == ttm_revenue_fact["start"])
        else None
    )
    free_cash_flow_margin = (
        free_cash_flow / ttm_revenue * 100.0
        if free_cash_flow is not None and ttm_revenue not in {None, 0.0}
        else None
    )
    share_values = duration_values(payload, DILUTED_SHARES_TAGS, "shares", **selection)
    diluted_fact = _period_match(share_values, latest)
    diluted_shares = float(diluted_fact["val"]) if diluted_fact else None
    diluted_prior_match = _prior_period(share_values, diluted_fact)
    diluted_prior = (
        float(diluted_prior_match["val"])
        if diluted_prior_match is not None
        else None
    )
    share_dilution = (
        (diluted_shares / diluted_prior - 1.0) * 100.0
        if diluted_shares is not None and diluted_prior not in {None, 0.0}
        else None
    )
    debt_fact, debt_parts = _debt_fact(payload, anchor_end, **selection)
    debt = float(debt_fact["val"]) if debt_fact else None
    if revenue_yoy is None:
        trend = "insufficient_trend"
    elif revenue_yoy >= 15.0:
        trend = "strong_growth"
    elif revenue_yoy >= 5.0:
        trend = "growth"
    elif revenue_yoy >= 0.0:
        trend = "stable"
    else:
        trend = "contracting"
    quality_reasons = []
    if latest:
        max_age = 550 if period_type == "annual" else 200
        if (as_of.date() - date.fromisoformat(anchor_end)).days > max_age:
            quality_reasons.append("selected_revenue_period_stale")
        # Other current statements reveal a stale or unreported revenue period
        # even when an old revenue tag happens to contain plausible values.
        other_ends = [item["end"] for tags in (ASSET_TAGS, LIABILITY_TAGS, CASH_TAGS, NET_INCOME_TAGS)
                      for item in fact_units(payload, tags, **selection)]
        if other_ends and max(other_ends) > anchor_end:
            quality_reasons.append("newer_financial_period_without_comparable_revenue")
    if cash is None:
        quality_reasons.append("cash_missing_for_revenue_period")
    if revenue_prior is None:
        quality_reasons.append("comparable_prior_revenue_missing")
    if revenue_latest is not None and not quality_reasons:
        quality = "ok"
    elif revenue_latest is not None:
        quality = "partial"
    else:
        quality = "unavailable"
    valuation_limitations = list(quality_reasons)
    for name, value in (("ttm_revenue", ttm_revenue), ("ttm_growth", ttm_revenue_yoy),
                        ("diluted_shares", diluted_shares), ("total_debt", debt)):
        if value is None:
            valuation_limitations.append(f"{name}_missing_for_required_period")
    if diluted_fact and diluted_fact["_tag"] != "WeightedAverageNumberOfDilutedSharesOutstanding":
        valuation_limitations.append("basic_shares_not_diluted_shares")
    if cash_fact and cash_fact["_tag"] != "CashAndCashEquivalentsAtCarryingValue":
        valuation_limitations.append("cash_includes_restricted_balances")
    required_facts = [latest, prior, ttm_revenue_fact, ttm_prior_fact, cash_fact, debt_fact,
                      diluted_fact, diluted_prior_match, ocf_fact, capex_fact]
    if any(item is not None and not _has_accession_provenance(item) for item in required_facts):
        valuation_limitations.append("required_financial_fact_accession_missing")
    if free_cash_flow_margin is None:
        valuation_limitations.append("free_cash_flow_margin_missing_for_required_period")
    if ticker in PRODUCTIVE_ASSET_CAPEX_ISSUERS and capex_fact is None:
        valuation_limitations.append("issuer_fcf_financed_asset_principal_not_available")
    if share_dilution is None:
        valuation_limitations.append("share_dilution_missing_for_required_period")
    if (capex_fact and not amzn_gross_ppe and capex_fact["_tag"] != "PaymentsToAcquirePropertyPlantAndEquipment"
            and capex_fact.get("_derivation") not in {
                "reported_ppe_plus_separately_disclosed_internal_use_software",
                "reported_productive_asset_purchases_plus_financed_asset_principal"}):
        valuation_limitations.append("capex_alternative_scope_requires_validation")
    provenance = {
        "revenue_latest": fact_provenance(latest), "revenue_prior_year": fact_provenance(prior),
        "net_income_latest": fact_provenance(net_income_match), "cash_latest": fact_provenance(cash_fact),
        "assets_latest": fact_provenance(assets_fact), "liabilities_latest": fact_provenance(liabilities_fact),
        "ttm_revenue": fact_provenance(ttm_revenue_fact), "ttm_revenue_prior_year": fact_provenance(ttm_prior_fact),
        "ttm_operating_cash_flow": fact_provenance(ocf_fact), "ttm_capex": fact_provenance(capex_fact),
        "capex_component_disclosures": [fact_provenance(part) for part in capex_components],
        "diluted_shares_latest": fact_provenance(diluted_fact), "diluted_shares_prior_year": fact_provenance(diluted_prior_match),
        "debt_latest": fact_provenance(debt_fact), "debt_component_disclosures": [fact_provenance(part) for part in debt_parts],
        "net_margin_pct": _derived_provenance([net_income_match, latest], net_margin,
                                               derivation="same_period_net_income_divided_by_revenue_times_100", unit="percent"),
        "revenue_yoy_prior_quarter_pct": _derived_provenance(
            [prior_quarter, prior_quarter_year], prior_quarter_yoy,
            derivation="preceding_quarter_comparable_prior_year_revenue_ratio_less_one_times_100", unit="percent"),
        "net_margin_prior_quarter_pct": _derived_provenance(
            [prior_quarter_income, prior_quarter], prior_quarter_margin,
            derivation="preceding_quarter_net_income_divided_by_revenue_times_100", unit="percent"),
        "revenue_yoy_pct": _derived_provenance([latest, prior], revenue_yoy,
                                              derivation="comparable_period_revenue_ratio_less_one_times_100", unit="percent"),
        "ttm_revenue_yoy_pct": _derived_provenance([ttm_revenue_fact, ttm_prior_fact], ttm_revenue_yoy,
                                                  derivation="comparable_ttm_revenue_ratio_less_one_times_100", unit="percent"),
        "ttm_free_cash_flow": _derived_provenance([ocf_fact, capex_fact], free_cash_flow,
                                                 derivation="same_ttm_operating_cash_flow_less_capex", unit="USD"),
        "ttm_free_cash_flow_margin_pct": _derived_provenance([ocf_fact, capex_fact, ttm_revenue_fact], free_cash_flow_margin,
                                                            derivation="same_ttm_operating_cash_flow_less_capex_divided_by_revenue_times_100", unit="percent"),
        "share_dilution_pct": _derived_provenance([diluted_fact, diluted_prior_match], share_dilution,
                                                 derivation="comparable_period_diluted_shares_ratio_less_one_times_100", unit="percent"),
    }
    return {
        "ticker": ticker,
        "cik": str(cik),
        "fetched_at": fetched_at,
        "latest_period_end": str(latest.get("end", "")) if latest else "",
        "latest_frame": latest_frame,
        "revenue_latest": money(revenue_latest),
        "revenue_prior_year": money(revenue_prior),
        "revenue_yoy_pct": "" if revenue_yoy is None else f"{revenue_yoy:.2f}",
        "revenue_yoy_prior_quarter_pct": "" if prior_quarter_yoy is None else f"{prior_quarter_yoy:.2f}",
        "net_margin_prior_quarter_pct": "" if prior_quarter_margin is None else f"{prior_quarter_margin:.2f}",
        "prior_quarter_period_end": prior_quarter["end"] if prior_quarter else "",
        "net_income_latest": money(net_income),
        "net_margin_pct": "" if net_margin is None else f"{net_margin:.2f}",
        "cash_latest": money(cash),
        "assets_latest": money(assets),
        "liabilities_latest": money(liabilities),
        "ttm_revenue": money(ttm_revenue),
        "ttm_revenue_prior_year": money(ttm_revenue_prior),
        "ttm_revenue_yoy_pct": "" if ttm_revenue_yoy is None else f"{ttm_revenue_yoy:.2f}",
        "ttm_operating_cash_flow": money(operating_cash_flow),
        "ttm_capex": money(capex),
        "ttm_free_cash_flow": money(free_cash_flow),
        "ttm_free_cash_flow_margin_pct": "" if free_cash_flow_margin is None else f"{free_cash_flow_margin:.2f}",
        "diluted_shares_latest": money(diluted_shares),
        "diluted_shares_prior_year": money(diluted_prior),
        "share_dilution_pct": "" if share_dilution is None else f"{share_dilution:.2f}",
        "debt_latest": money(debt),
        "trend_label": trend,
        "data_quality": quality,
        "source_url": SEC_COMPANYFACTS_URL.format(cik=cik),
        "financial_period_type": period_type,
        "ttm_period_end": anchor_end if ttm_revenue is not None else "",
        "selection_version": FINANCIAL_SELECTION_VERSION,
        "data_quality_reasons": ";".join(quality_reasons),
        "valuation_input_quality": "complete" if quality == "ok" and not valuation_limitations else "insufficient",
        "valuation_input_limitations": ";".join(valuation_limitations),
        "field_provenance_json": json.dumps(provenance, sort_keys=True, separators=(",", ":")),
    }


def classify_materiality(form: str, items: str) -> tuple[str, str, str]:
    form = form.removesuffix("/A")
    if form in HIGH_MATERIALITY_FORMS:
        return "high", "yes", "yes"
    if form == "8-K":
        item_set = {part.strip() for part in items.split(",") if part.strip()}
        if item_set & EIGHT_K_MATERIAL_ITEMS:
            return "high", "yes", "yes"
        return "medium", "no", "no"
    if form in {"6-K", "DEF 14A"}:
        return "medium", "yes", "yes"
    return "low", "no", "no"


def merge_seen_accessions(
    state_seen: dict[str, Any],
    ledger_rows: list[dict[str, str]],
) -> dict[str, set[str]]:
    """Reconcile the mutable state cache with the durable evidence ledger.

    The ledger is the authoritative once-per-accession guard. This prevents a
    missing, stale, or concurrently replaced local state file from appending
    the same SEC filing again on a later scan.
    """

    merged = {
        str(ticker).strip().upper(): {
            str(accession).strip()
            for accession in values
            if str(accession).strip()
        }
        for ticker, values in state_seen.items()
        if isinstance(values, (list, tuple, set))
        and str(ticker).strip()
    }
    for row in ledger_rows:
        ticker = str(row.get("ticker", "")).strip().upper()
        accession = str(row.get("accession_number", "")).strip()
        if ticker and accession:
            merged.setdefault(ticker, set()).add(accession)
    return merged


def sec_user_agent_failure_reason(value: Any) -> str | None:
    """Return a finite configuration result without retaining the value."""

    if not isinstance(value, str) or not value.strip():
        return "sec_user_agent_missing"
    normalized = value.strip()
    if (
        len(normalized) > _SEC_USER_AGENT_MAX_CHARS
        or "\r" in normalized
        or "\n" in normalized
        or "@localhost" in normalized.lower()
        or "@" not in normalized
    ):
        return "sec_user_agent_invalid"
    return None


def write_early_evidence_failure_status(
    *,
    attempt_at: str,
    state: dict[str, Any],
    held_tickers: list[str],
    reason: str,
    network_used: bool,
) -> None:
    """Close the SEC gate before any current evidence artifact can advance."""

    status = {
        "schema_version": "phase5r_daily_evidence_status_v1",
        "last_attempt_at": attempt_at,
        "last_success_at": state.get("last_success_at", ""),
        "scan_status": "failed",
        "reason": reason,
        "global_integrity_passed": False,
        "failure_scope": "global",
        "global_blockers": [reason],
        "failed_tickers": [],
        "ticker_blockers": {},
        "admitted_tickers": [],
        "held_tickers": held_tickers,
        "held_coverage_complete": False,
        "new_material_event_count": 0,
        "network_used": network_used,
    }
    atomic_write_json(EVIDENCE_STATUS_PATH, status)
    log_daily_run(
        component="evidence_refresh",
        run_mode="live_public_read",
        outcome="failed",
        reason=reason,
    )


def acceptance_index_failure_reason(exc: AcceptanceIndexError) -> str:
    """Map acceptance validation failures to closed, non-sensitive status codes."""

    if isinstance(exc, ExtensionValidationError):
        message = str(exc)
        if "duplicate accession" in message:
            return "sec_acceptance_extension_duplicate_accession"
        if "identity" in message or "ticker" in message or "CIK" in message:
            return "sec_acceptance_extension_identity_conflict"
        if "source" in message or "provenance" in message:
            return "sec_acceptance_extension_provenance_invalid"
        if "future" in message:
            return "sec_acceptance_extension_future_timestamp"
        return "sec_acceptance_extension_validation_failed"
    if isinstance(exc, AcceptanceReconciliationError):
        message = str(exc)
        if "accession is absent from immutable index" in message:
            return "sec_acceptance_unindexed_accession"
        if "identity fields differ" in message:
            return "sec_acceptance_identity_mismatch"
        if "timestamp is not a permitted representation difference" in message:
            return "sec_acceptance_timestamp_unreconciled"
        if "timestamp is later than reconciliation time" in message:
            return "sec_acceptance_current_future_timestamp"
        if "current SEC response contains a duplicate accession" in message:
            return "sec_acceptance_current_duplicate_accession"
        if "immutable SEC index contains a duplicate accession" in message:
            return "sec_acceptance_historical_duplicate_accession"
        return "sec_acceptance_reconciliation_rejected"
    message = str(exc)
    if "conflicting SEC acceptance records" in message:
        return "sec_acceptance_conflict"
    if "later than index generation time" in message:
        return "sec_acceptance_future_timestamp"
    return "sec_acceptance_index_invalid"


def count_unindexed_acceptance_accessions(
    *,
    historical_records: list[dict[str, str]],
    current_records: list[dict[str, str]],
) -> int:
    """Return a safe aggregate only; never retain or emit accession values."""

    historical_accessions = {
        str(row.get("accession_number", "")).strip()
        for row in historical_records
    }
    current_accessions = {
        str(row.get("accession_number", "")).strip()
        for row in current_records
    }
    current_accessions.discard("")
    return len(current_accessions - historical_accessions)


def write_acceptance_index_failure_status(
    *,
    attempt_at: str,
    state: dict[str, Any],
    held_tickers: list[str],
    reason: str,
    unindexed_accession_count: int = 0,
    diagnostic: str | None = None,
) -> None:
    """Durably close the evidence gate without persisting uncommitted SEC data."""

    status = {
        "schema_version": "phase5r_daily_evidence_status_v1",
        "last_attempt_at": attempt_at,
        "last_success_at": state.get("last_success_at", ""),
        "scan_status": "failed",
        "reason": reason,
        "global_integrity_passed": False,
        "failure_scope": "global",
        "global_blockers": [reason],
        "failed_tickers": [],
        "ticker_blockers": {},
        "admitted_tickers": [],
        "held_tickers": held_tickers,
        "scanned_tickers": [],
        "held_coverage_complete": False,
        "held_failures": held_tickers,
        "held_fundamental_coverage_complete": False,
        "held_fundamental_failures": [ticker for ticker in held_tickers if company_fundamentals_required(ticker)],
        "optional_missing_tickers": [],
        "request_errors": [reason],
        "fundamental_request_errors": [],
        "fundamental_rows": 0,
        "filings_recorded": 0,
        "baseline_mode": not bool(state.get("initialized")),
        "new_material_event_count": 0,
        "new_material_accessions": [],
        "unindexed_accession_count": unindexed_accession_count,
        "unindexed_count_basis": "relative_to_immutable_index_before_extension_admission_not_remaining_unresolved_count",
        "failure_diagnostic": diagnostic,
        "network_used": True,
    }
    atomic_write_json(EVIDENCE_STATUS_PATH, status)
    log_daily_run(
        component="evidence_refresh",
        run_mode="live_public_read",
        outcome="failed",
        reason=reason,
    )


def plan_issuer_admissions(
    *,
    historical_records: list[dict[str, str]],
    retained_extensions: list[dict[str, Any]],
    records_by_ticker: dict[str, list[dict[str, str]]],
    forms_by_accession: dict[str, str],
    ticker_map: dict[str, int],
    entity_by_ticker: dict[str, str],
    historical_index_sha256: str,
    admitted_at: str,
    corrections: list[dict[str, Any]] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, str]], list[str], dict[str, list[str]], int, dict[str, list[str]]]:
    """Stage independent issuers against one validated immutable history.

    A current issuer response can be rejected without discarding unrelated
    issuers. Shared historical corruption is checked outside the issuer catch;
    no timestamp tolerance or acceptance-history rewrite is introduced here.
    This function performs no writes. A rejected issuer's proposed extension
    is discarded along with its reconciliation rows.
    """
    reconcile_current_acceptance_records(
        historical_records=[*historical_records, *extension_acceptance_records(retained_extensions)],
        current_records=[], reconciled_at=admitted_at,
    )
    planned = list(retained_extensions)
    reconciliations: list[dict[str, str]] = []
    admitted: list[str] = []
    rejected: dict[str, list[str]] = {}
    diagnostics: dict[str, list[str]] = {}
    admitted_count = 0
    for ticker, current in sorted(records_by_ticker.items()):
        try:
            candidate, count = plan_unindexed_current_records(
                historical_records=historical_records,
                extension_artifacts=planned,
                current_records=current,
                forms_by_accession=forms_by_accession,
                expected_cik_by_ticker={name: str(cik) for name, cik in ticker_map.items()},
                expected_entity_by_ticker=entity_by_ticker,
                permitted_forms=RELEVANT_FORMS,
                historical_index_sha256=historical_index_sha256,
                admitted_at=admitted_at,
            )
            issuer_reconciliations = reconcile_with_corrections(
                historical_records=[*historical_records, *extension_acceptance_records(candidate)],
                current_records=current, reconciled_at=admitted_at,
                corrections=corrections or [],
            )
        except AcceptanceIndexError as exc:
            rejected[ticker] = [acceptance_index_failure_reason(exc)]
            diagnostics[ticker] = [str(exc)]
            continue
        planned = candidate
        admitted_count += count
        reconciliations.extend(issuer_reconciliations)
        admitted.append(ticker)
    return planned, reconciliations, admitted, rejected, admitted_count, diagnostics


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true", help="static no-network check")
    parser.add_argument("--force-ticker-map", action="store_true")
    args = parser.parse_args()

    held_tickers, all_tickers = researched_tickers()
    if not held_tickers and (not POSITIONS_PATH.is_file() or read_csv(POSITIONS_PATH)):
        raise RuntimeError("no held tickers found")
    if args.check:
        print(
            f"safe_check_passed=true held={','.join(held_tickers)} "
            f"universe_count={len(all_tickers)} network_used=no"
        )
        return 0

    attempt_at = iso_now()
    state = read_json(
        EVIDENCE_STATE_PATH,
        {
            "schema_version": "phase5r_daily_evidence_v1",
            "initialized": False,
            "seen_accessions": {},
        },
    )
    user_agent = os.environ.get(SEC_USER_AGENT_ENV, "")
    user_agent_reason = sec_user_agent_failure_reason(user_agent)
    if user_agent_reason is not None:
        write_early_evidence_failure_status(
            attempt_at=attempt_at,
            state=state,
            held_tickers=held_tickers,
            reason=user_agent_reason,
            network_used=False,
        )
        print(f"scan_status=failed reason={user_agent_reason}")
        return 1
    initialized = bool(state.get("initialized"))
    seen_by_ticker = merge_seen_accessions(
        state.get("seen_accessions", {}),
        read_csv(EVIDENCE_LEDGER_PATH),
    )
    prior_seen_by_ticker = {ticker: set(values) for ticker, values in seen_by_ticker.items()}
    ticker_blockers: dict[str, list[str]] = {}
    ticker_failure_diagnostics: dict[str, list[str]] = {}
    errors: list[str] = []
    fundamental_errors: list[str] = []
    fundamental_rows: list[dict[str, str]] = []
    pending_selection_receipts: list[dict[str, Any]] = []
    missing_tickers: list[str] = []
    new_material_events: list[dict[str, str]] = []
    # Bind the separate extension layer to the exact historical index bytes.
    # The historical index itself remains read-only throughout this refresh.
    try:
        prior_immutable_index_sha256 = raw_file_sha256(SEC_ACCEPTANCE_INDEX_PATH)
        prior_acceptance_index = load_immutable_acceptance_index(
            SEC_ACCEPTANCE_INDEX_PATH
        )
    except AcceptanceIndexError as exc:
        reason = acceptance_index_failure_reason(exc)
        write_acceptance_index_failure_status(
            attempt_at=attempt_at,
            state=state,
            held_tickers=held_tickers,
            reason=reason,
            diagnostic=str(exc),
        )
        print(f"scan_status=failed reason={reason}")
        return 1
    except OSError:
        reason = "sec_acceptance_index_unavailable"
        write_acceptance_index_failure_status(
            attempt_at=attempt_at,
            state=state,
            held_tickers=held_tickers,
            reason=reason,
        )
        print(f"scan_status=failed reason={reason}")
        return 1
    new_acceptance_records: list[dict[str, str]] = []
    records_by_ticker: dict[str, list[dict[str, str]]] = {}
    forms_by_accession: dict[str, str] = {}
    entity_by_ticker: dict[str, str] = {}
    pending_ledger_rows: list[dict[str, str]] = []
    # Validate the correction layer before any issuer can use it. It is a
    # separate current-reader input; historical index/extension bytes remain.
    try:
        prior_extensions = load_extension_artifacts(
            historical_index_sha256=prior_immutable_index_sha256,
            directory=SEC_ACCEPTANCE_EXTENSION_DIR,
        )
        correction_history = [*prior_acceptance_index['records'], *extension_acceptance_records(prior_extensions)]
        corrections = load_corrections(ROOT, correction_history)
    except (AcceptanceIndexError, OSError, ValueError, KeyError) as exc:
        write_acceptance_index_failure_status(attempt_at=attempt_at, state=state,
            held_tickers=held_tickers, reason='sec_acceptance_header_correction_invalid', diagnostic=str(exc))
        print('scan_status=failed reason=sec_acceptance_header_correction_invalid')
        return 1
    corrections_to_admit: list[dict[str, Any]] = []
    correction_staging_roots: dict[str, Any] = {}
    historical_by_accession = {r['accession_number']: r for r in correction_history}

    try:
        ticker_map = load_ticker_map(user_agent, args.force_ticker_map)
    except (OSError, ValueError, urllib.error.URLError) as exc:
        write_early_evidence_failure_status(
            attempt_at=attempt_at,
            state=state,
            held_tickers=held_tickers,
            reason="sec_ticker_map_unavailable",
            network_used=True,
        )
        print(f"scan_status=failed reason=sec_ticker_map_unavailable type={type(exc).__name__}")
        return 1

    not_applicable_tickers = sorted(ticker for ticker in all_tickers if not company_fundamentals_required(ticker))
    for ticker in all_tickers:
        if ticker in not_applicable_tickers:
            # Benchmark ETF coverage comes from its separate market/core
            # evidence; the absence of company SEC submissions is not a gap.
            continue
        cik = ticker_map.get(ticker)
        if not cik:
            missing_tickers.append(ticker)
            ticker_blockers[ticker] = ["sec_ticker_mapping_missing"]
            continue
        try:
            payload = request_json(SEC_SUBMISSIONS_URL.format(cik=cik), user_agent)
            time.sleep(0.20)
        except (OSError, ValueError, urllib.error.URLError) as exc:
            errors.append(f"{ticker}:{type(exc).__name__}")
            ticker_blockers[ticker] = ["sec_submissions_request_failed"]
            continue

        try:
            filings = recent_filings(
                payload,
                as_of=date.fromisoformat(cycle_date()),
            )
            submission_url = SEC_SUBMISSIONS_URL.format(cik=cik)
            entity_by_ticker[ticker] = current_submission_entity_name(
                payload,
                ticker=ticker,
                cik=cik,
            )
            issuer_records: list[dict[str, str]] = []
            issuer_forms: dict[str, str] = {}
            for filing in filings:
                acceptance_record = make_acceptance_record(
                    accession_number=filing["accession_number"],
                    ticker=ticker,
                    cik=cik,
                    filing_date=filing["filing_date"],
                    accepted_at=filing["accepted_at"],
                    source_url=submission_url,
                )
                historical = historical_by_accession.get(filing['accession_number'])
                proof = correction_for(acceptance_record, corrections)
                if proof is None and historical is not None:
                    try:
                        reconcile_current_acceptance_records(historical_records=[historical],
                            current_records=[acceptance_record], reconciled_at=iso_now())
                    except AcceptanceReconciliationError as exc:
                        # A timezone guess cannot clear a clock disagreement.
                        # Require two exact independent archive representations
                        # and the retained current raw submissions response.
                        if 'not a permitted representation difference' not in str(exc):
                            raise
                        try:
                            proof, proof_stage = fetch_correction(historical=historical, observed=acceptance_record,
                                form=filing['form'], entity_name=entity_by_ticker[ticker],
                                submissions_receipt=getattr(payload, 'receipt', {}), user_agent=user_agent,
                                root=ROOT, observed_at=iso_now())
                            correction_staging_roots[proof['correction_sha256']] = proof_stage
                        except (OSError, ValueError, KeyError, urllib.error.URLError) as proof_exc:
                            raise AcceptanceReconciliationError(str(exc) +
                                '; independent header correction unavailable: ' + str(proof_exc)) from proof_exc
                        corrections.append(proof)
                        corrections_to_admit.append(proof)
                if proof is not None:
                    acceptance_record = corrected_record(acceptance_record, corrections)
                    # Derived metadata uses authoritative EDGAR time; the raw
                    # response, original index and correction record retain all
                    # conflicting clocks and when this proof became known.
                    filing['accepted_at'] = acceptance_record['accepted_at']
                issuer_records.append(acceptance_record)
                accession = acceptance_record["accession_number"]
                prior_form = forms_by_accession.get(accession)
                if prior_form is not None and prior_form != filing["form"]:
                    raise ExtensionValidationError(
                        "SEC acceptance extension filing form identity conflict"
                    )
                issuer_forms[accession] = filing["form"]
        except (AcceptanceIndexError, TypeError, AttributeError, ValueError, KeyError, OSError) as exc:
            reason = (acceptance_index_failure_reason(exc) if isinstance(exc, AcceptanceIndexError)
                      else "sec_submissions_metadata_invalid")
            ticker_blockers[ticker] = [reason]
            ticker_failure_diagnostics[ticker] = [str(exc)]
            errors.append(f"{ticker}:{reason}")
            continue
        records_by_ticker[ticker] = issuer_records
        new_acceptance_records.extend(issuer_records)
        forms_by_accession.update(issuer_forms)

        existing = seen_by_ticker.setdefault(ticker, set())
        for filing in filings:
            accession = filing["accession_number"]
            if not accession or accession in existing:
                continue
            is_new = initialized
            baseline = not initialized
            materiality, material_event, review_required = classify_materiality(
                filing["form"], filing["items"]
            )
            accession_compact = accession.replace("-", "")
            document = filing["primary_document"]
            source_url = (
                f"https://www.sec.gov/Archives/edgar/data/{cik}/"
                f"{accession_compact}/{document}"
                if document
                else f"https://www.sec.gov/Archives/edgar/data/{cik}/{accession_compact}/"
            )
            metadata = {
                "ticker": ticker,
                "cik": cik,
                **filing,
                "source_url": source_url,
            }
            row = {
                "detected_at": attempt_at,
                "cycle_date": cycle_date(),
                "ticker": ticker,
                "cik": str(cik),
                **filing,
                "source_url": source_url,
                "metadata_sha256": canonical_sha256(metadata),
                "is_new": "yes" if is_new else "no",
                "baseline_record": "yes" if baseline else "no",
                "materiality": materiality,
                "material_event": material_event if is_new else "no",
                "review_required": review_required if is_new else "no",
            }
            # Stage until this issuer passes against the shared immutable
            # acceptance history. Rejected issuers never advance their ledger.
            pending_ledger_rows.append(row)
            existing.add(accession)
            if is_new and row["material_event"] == "yes":
                new_material_events.append(row)

        if company_fundamentals_required(ticker):
            try:
                companyfacts = request_json(
                    SEC_COMPANYFACTS_URL.format(cik=cik), user_agent
                )
                time.sleep(0.20)
                raw_facts_receipt = getattr(companyfacts, "receipt", {})
                approved_tags = approved_inline_tags()
                companyfacts, selection_diagnostics = supplement_cached_latest_report(
                    companyfacts, ticker=ticker, cik=cik, filings=filings, root=ROOT,
                    as_of=datetime.fromisoformat(attempt_at.replace("Z", "+00:00")),
                    allowed_tags=approved_tags,
                )
                try:
                    companyfacts = supplement_companyfacts(
                        ticker, cik, companyfacts, filings, user_agent,
                        as_of=datetime.fromisoformat(attempt_at.replace("Z", "+00:00")),
                    )
                except (OSError, ValueError, urllib.error.URLError):
                    # Keep valid standard facts; unresolved custom scope stays
                    # explicitly insufficient and cannot authorize valuation.
                    code = 'supplemental_reported_financial_fact_unavailable' if ticker in {'MSFT', 'MU'} else 'supplemental_cash_flow_unavailable'
                    fundamental_errors.append(f"{ticker}:{code}")
                selected_row = fundamental_row(
                    ticker, cik, companyfacts, attempt_at,
                    acceptance_by_accession={
                        filing["accession_number"]: filing["accepted_at"]
                        for filing in filings
                    },
                )
                fundamental_rows.append(selected_row)
                pending_selection_receipts.append(dict(
                    ticker=ticker, cik=cik, fundamental=selected_row, filings=filings,
                    submissions_receipt=getattr(payload, "receipt", {}),
                    companyfacts_receipt=raw_facts_receipt, diagnostic=selection_diagnostics,
                ))
            except (OSError, ValueError, urllib.error.URLError) as exc:
                fundamental_errors.append(f"{ticker}:{type(exc).__name__}")

    # Validate current official records against the effective acceptance set
    # before mutating current fundamentals or the filing ledger. The effective
    # set is the immutable historical index plus fully validated, separately
    # versioned extensions. The historical index is never overwritten.
    historical_unindexed_accession_count = count_unindexed_acceptance_accessions(
        historical_records=prior_acceptance_index["records"],
        current_records=new_acceptance_records,
    )
    extension_artifacts: list[dict[str, Any]] = []
    extension_admission_count = 0
    unindexed_accession_count = historical_unindexed_accession_count
    try:
        with ExclusiveFileLock(SEC_ACCEPTANCE_EXTENSION_LOCK_PATH):
            if raw_file_sha256(SEC_ACCEPTANCE_INDEX_PATH) != prior_immutable_index_sha256:
                raise ExtensionValidationError(
                    "immutable SEC acceptance index changed during refresh"
                )
            locked_acceptance_index = load_immutable_acceptance_index(
                SEC_ACCEPTANCE_INDEX_PATH
            )
            if locked_acceptance_index != prior_acceptance_index:
                raise ExtensionValidationError(
                    "immutable SEC acceptance index content changed during refresh"
                )
            retained_extensions = load_extension_artifacts(
                historical_index_sha256=prior_immutable_index_sha256,
                directory=SEC_ACCEPTANCE_EXTENSION_DIR,
            )
            # Corrupt shared journals are global failures, even when every
            # current issuer would otherwise validate independently.
            load_acceptance_reconciliation_log(SEC_ACCEPTANCE_RECONCILIATION_LOG_PATH)
            validate_extension_admission_audit(
                retained_extensions, path=SEC_ACCEPTANCE_EXTENSION_AUDIT_PATH,
                directory=SEC_ACCEPTANCE_EXTENSION_DIR,
            )
            (planned_extensions, reconciliations, admitted_tickers,
             rejected_tickers, extension_admission_count, rejected_diagnostics) = plan_issuer_admissions(
                historical_records=prior_acceptance_index["records"],
                retained_extensions=retained_extensions,
                records_by_ticker=records_by_ticker,
                forms_by_accession=forms_by_accession,
                ticker_map=ticker_map,
                entity_by_ticker=entity_by_ticker,
                historical_index_sha256=prior_immutable_index_sha256,
                admitted_at=iso_now(),
                corrections=corrections,
            )
            ticker_blockers.update(rejected_tickers)
            ticker_failure_diagnostics.update(rejected_diagnostics)
            errors.extend(f"{ticker}:{reason}" for ticker, reasons in rejected_tickers.items() for reason in reasons)
            effective_acceptance_records = [
                *prior_acceptance_index["records"],
                *extension_acceptance_records(planned_extensions),
            ]
            unindexed_accession_count = count_unindexed_acceptance_accessions(
                historical_records=effective_acceptance_records,
                current_records=[record for ticker in admitted_tickers for record in records_by_ticker[ticker]],
            )
            if unindexed_accession_count:
                raise ExtensionValidationError(
                    "SEC acceptance extension left an unindexed accession"
                )
            # Shared history validated before issuer isolation. All admitted
            # issuers validate before any persistence; quarantine is never an
            # excuse to overlook shared audit corruption or failed writes.
            write_acceptance_reconciliation_log(
                reconciliations,
                path=SEC_ACCEPTANCE_RECONCILIATION_LOG_PATH,
            )
            write_corrections(ROOT,
                [c for c in corrections_to_admit if c['original']['ticker'] in admitted_tickers],
                correction_history, staged_roots=correction_staging_roots)
            for artifact in planned_extensions[len(retained_extensions):]:
                write_extension_artifact(
                    artifact,
                    directory=SEC_ACCEPTANCE_EXTENSION_DIR,
                )
            write_extension_admission_audit(
                planned_extensions,
                path=SEC_ACCEPTANCE_EXTENSION_AUDIT_PATH,
                directory=SEC_ACCEPTANCE_EXTENSION_DIR,
            )
            extension_artifacts = planned_extensions
    except AcceptanceIndexError as exc:
        reason = acceptance_index_failure_reason(exc)
        write_acceptance_index_failure_status(
            attempt_at=attempt_at,
            state=state,
            held_tickers=held_tickers,
            reason=reason,
            diagnostic=str(exc),
            unindexed_accession_count=historical_unindexed_accession_count,
        )
        print(f"scan_status=failed reason={reason}")
        return 1
    except RuntimeError:
        reason = "sec_acceptance_extension_lock_unavailable"
        write_acceptance_index_failure_status(
            attempt_at=attempt_at,
            state=state,
            held_tickers=held_tickers,
            reason=reason,
            unindexed_accession_count=historical_unindexed_accession_count,
        )
        print(f"scan_status=failed reason={reason}")
        return 1
    except (OSError, UnicodeError, csv.Error):
        reason = "sec_acceptance_extension_persistence_unavailable"
        write_acceptance_index_failure_status(
            attempt_at=attempt_at,
            state=state,
            held_tickers=held_tickers,
            reason=reason,
            unindexed_accession_count=historical_unindexed_accession_count,
        )
        print(f"scan_status=failed reason={reason}")
        return 1

    admitted_set = set(admitted_tickers)
    submission_failed_tickers = sorted(set(all_tickers) - admitted_set - set(not_applicable_tickers))
    pending_ledger_rows = [row for row in pending_ledger_rows if row["ticker"] in admitted_set]
    new_material_events = [row for row in new_material_events if row["ticker"] in admitted_set]
    fundamental_rows = [row for row in fundamental_rows if row["ticker"] in admitted_set]
    pending_selection_receipts = [row for row in pending_selection_receipts if row["ticker"] in admitted_set]
    fundamental_by_ticker = {row["ticker"]: row for row in fundamental_rows}
    for ticker in all_tickers:
        if company_fundamentals_required(ticker) and fundamental_by_ticker.get(ticker, {}).get("data_quality") != "ok":
            ticker_blockers.setdefault(ticker, []).append("company_fundamentals_incomplete")
    for error in fundamental_errors:
        ticker = error.split(":", 1)[0]
        if fundamental_by_ticker.get(ticker, {}).get("data_quality") != "ok":
            ticker_blockers.setdefault(ticker, []).append("company_fundamentals_request_failed")
    ticker_blockers = {ticker: sorted(set(reasons)) for ticker, reasons in sorted(ticker_blockers.items())}
    held_failures = sorted(set(held_tickers) & set(submission_failed_tickers))
    held_fundamental_failures = sorted(
        ticker for ticker in held_tickers if company_fundamentals_required(ticker)
        and fundamental_by_ticker.get(ticker, {}).get("data_quality") != "ok"
    )
    try:
        # Reconciliation-log persistence occurs before current ledger/fundamentals.
        # Never relabel rejected issuer rows or their selection receipts as fresh.
        for row in pending_ledger_rows:
            append_csv_durable(EVIDENCE_LEDGER_PATH, LEDGER_FIELDS, row)
        if fundamental_rows:
            retained_rows = [row for row in read_csv(FUNDAMENTALS_PATH)
                             if row.get("ticker") not in fundamental_by_ticker]
            atomic_write_csv(FUNDAMENTALS_PATH, FUNDAMENTAL_FIELDS, [*retained_rows, *fundamental_rows])
        for receipt in pending_selection_receipts:
            write_selection_receipt(**receipt, root=ROOT)
        success_at = iso_now()
        scan_status = "partial" if ticker_blockers else "ok"
        next_state = {
            **state,
            "schema_version": "phase5r_daily_evidence_v1",
            "initialized": True,
            "last_attempt_at": attempt_at,
            "last_success_at": success_at if scan_status == "ok" else state.get("last_success_at", ""),
            "seen_accessions": {
                ticker: sorted(accessions)[-500:]
                for ticker, accessions in sorted({
                    **prior_seen_by_ticker,
                    **{ticker: seen_by_ticker[ticker] for ticker in admitted_tickers},
                }.items())
            },
        }
        if admitted_tickers:
            atomic_write_json(EVIDENCE_STATE_PATH, next_state)
        status = {
            "schema_version": "phase5r_daily_evidence_status_v1",
            "last_attempt_at": attempt_at,
            "last_completed_at": success_at,
            "last_success_at": success_at if scan_status == "ok" else state.get("last_success_at", ""),
            "scan_status": scan_status,
            "reason": "complete" if scan_status == "ok" else "issuer_evidence_quarantined",
            "global_integrity_passed": True,
            "failure_scope": "none" if scan_status == "ok" else "ticker",
            "global_blockers": [],
            "failed_tickers": sorted(ticker_blockers),
            "ticker_blockers": ticker_blockers,
            "ticker_failure_diagnostics": ticker_failure_diagnostics,
            "admitted_tickers": admitted_tickers,
            "not_applicable_tickers": not_applicable_tickers,
            "submission_failed_tickers": submission_failed_tickers,
            "held_tickers": held_tickers,
            "scanned_tickers": admitted_tickers,
            "held_coverage_complete": not held_failures,
            "held_failures": held_failures,
            "held_fundamental_coverage_complete": not held_fundamental_failures,
            "held_fundamental_failures": held_fundamental_failures,
            "optional_missing_tickers": sorted(set(missing_tickers) - set(held_tickers)),
            "request_errors": errors,
            "fundamental_request_errors": fundamental_errors,
            "fundamental_rows": len(fundamental_rows),
            "filings_recorded": len(pending_ledger_rows),
            "baseline_mode": not initialized,
            "new_material_event_count": len(new_material_events),
            "new_material_accessions": [
                row["accession_number"] for row in new_material_events
            ],
            "sec_acceptance_historical_record_count": prior_acceptance_index["record_count"],
            "sec_acceptance_record_count": (
                prior_acceptance_index["record_count"]
                + len(extension_acceptance_records(extension_artifacts))
            ),
            "sec_acceptance_source": prior_acceptance_index["source_authority"],
            "sec_acceptance_reconciliation_count": len(reconciliations),
            "sec_acceptance_header_correction_count": len(load_corrections(ROOT, correction_history)),
            "sec_acceptance_extension_version_count": len(extension_artifacts),
            "sec_acceptance_extension_admission_count": extension_admission_count,
            "unindexed_accession_count": unindexed_accession_count,
            "unindexed_count_basis": "remaining_for_admitted_issuers_after_extension_admission",
            "network_used": True,
        }
        atomic_write_json(EVIDENCE_STATUS_PATH, status)
    except (OSError, ValueError, UnicodeError, csv.Error):
        # A partly published admitted prefix is retained for the next refresh.
        # It never inherits a previous passing envelope or authorizes capital.
        reason = "sec_evidence_publication_failed"
        try:
            write_acceptance_index_failure_status(
                attempt_at=attempt_at, state=state, held_tickers=held_tickers,
                reason=reason,
            )
        except (OSError, ValueError, UnicodeError, csv.Error):
            # The enclosing pipeline still sees a failed stage if even the
            # failure receipt cannot be persisted (for example a full disk).
            print("failure_status_persisted=false reason=sec_evidence_publication_failed")
        print(f"scan_status=failed reason={reason}")
        return 1
    log_daily_run(
        component="evidence_refresh",
        run_mode="live_public_read",
        outcome="passed" if scan_status == "ok" else "partial",
        reason=status["reason"],
    )
    print(
        f"scan_status={scan_status} held_coverage_complete="
        f"{str(not held_failures).lower()} new_material_events={len(new_material_events)} "
        f"baseline_mode={str(not initialized).lower()}"
    )
    # The pipeline completed with explicit issuer quarantines; downstream
    # gates must consume the scoped status rather than treating it as all clear.
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
