"""Read-only case follow-up and discovery from the existing research publication."""

from datetime import date, timedelta
from math import isfinite
from urllib.parse import urlsplit

from experiments.phase_vi.shadow.common import NY, digest, stamp
from ..research.prices import (
    CACHE,
    archived_closes,
    close,
    completed,
    market_url,
    valid,
)
from .case_notes import NOTES, REVIEWED_AT
from .breadth import apply_trigger
from .issuers import issuer_case


def numeric(value):
    return type(value) in (int, float) and isfinite(value)


def timely(value, cutoff):
    try:
        return stamp(value) <= cutoff
    except (TypeError, ValueError, AttributeError):
        return False


def public_filing(url):
    u = urlsplit(url or "")
    return (
        u.scheme == "https"
        and u.hostname == "www.sec.gov"
        and u.path.startswith("/Archives/edgar/data/")
    )


def source_inputs(daily, capital, cutoff, published):
    """Only a verified, dated canonical generation may contribute discovery inputs."""
    if not published or not timely(published, cutoff):
        return {}
    expected = str(completed(cutoff))
    official = daily.get("independent_market_discovery") or {}
    current = (
        official.get("complete") is True
        and official.get("status") == "complete"
        and official.get("as_of_session") == expected
        and timely(official.get("fetched_at"), cutoff)
    )
    leads = []
    for field, title in (("top_stocks", "ranked_stock"), ("top_etfs", "ranked_etf")):
        for r in (official.get(field) or [])[:1] if current else []:
            if valid(r.get("ticker")) and r.get("rank") == 1:
                leads.append(
                    {
                        "symbol": r["ticker"],
                        "kind": title,
                        "session": expected,
                        "rank": 1,
                    }
                )
    filings = []
    bound = cutoff.astimezone(NY).date()
    for event in daily.get("material_events", []):
        try:
            day = date.fromisoformat(event["filing_date"])
        except (ValueError, TypeError, KeyError):
            continue
        sym, url, accession = (
            event.get("ticker"),
            event.get("source_url"),
            event.get("accession_number"),
        )
        if (
            valid(sym)
            and public_filing(url)
            and accession
            and bound - timedelta(days=7) <= day <= bound
        ):
            filings.append(
                {
                    "symbol": sym,
                    "kind": "material_filing",
                    "accession": accession,
                    "session": str(day),
                    "source": url,
                    "form": event.get("form") or "SEC filing",
                }
            )
    dossiers = []
    for entry in (daily.get("research_opportunities") or {}).get(
        "decision_candidates", []
    ):
        sym = entry.get("ticker")
        if (
            valid(sym)
            and entry.get("state") == "evidence_attached"
            and entry.get("instrument_kind") == "stock"
        ):
            dossiers.append(
                {
                    "symbol": sym,
                    "kind": "existing_dossier",
                    "state": "evidence_attached",
                }
            )
    canonical = {}
    for r in capital.get("decisions", []):
        sym = r.get("ticker")
        if valid(sym):
            canonical[sym] = {
                "decision": r.get("decision"),
                "blockers": sorted(set(r.get("blockers") or [])),
                "has_bounded_draft": bool(r.get("order_draft")),
            }
    return {
        "as_of": published,
        "filings": filings,
        "ranked": leads,
        "dossiers": dossiers,
        "native": canonical,
        "global_native_blockers": sorted(set(capital.get("global_blockers") or [])),
        "market_wide_current": current,
        "market_wide_session": official.get("as_of_session"),
        "market_wide_status": official.get("status"),
        "earnings_coverage": (daily.get("earnings_events") or {}).get("coverage", {}),
    }


def extra_candidates(inputs, known):
    """Choose one previously omitted research lead, keeping the existing native ranking and instrument slots."""
    covered = set(known)
    for lead in inputs.get("ranked", []) + inputs.get("dossiers", []):
        if lead["symbol"] not in covered:
            return [lead["symbol"]]
    return []


def lead(kind, sym, identity, detail, *, source=None, evidence=None):
    return {
        "kind": kind,
        "symbol": sym,
        "evidence_key": digest([kind, sym, identity]),
        "detail": detail,
        "source": source,
        "public_review_evidence": evidence or "",
    }


def discovery(research, as_of):
    cutoff = stamp(as_of)
    inputs = research.get("discovery_inputs", {})
    if not timely(inputs.get("as_of"), cutoff):
        inputs = {}
    rows = []
    for x in inputs.get("filings", []):
        msg = f"{x['symbol']} filed {x['form']} on {x['session']} ({x['accession']})."
        rows.append(
            lead(
                x["kind"],
                x["symbol"],
                x["accession"],
                msg,
                source=x["source"],
                evidence=msg,
            )
        )
    for x in inputs.get("dossiers", []) + inputs.get("ranked", []):
        msg = (
            "A current evidence dossier is available for review."
            if x["kind"] == "existing_dossier"
            else f"Ranked first in the existing verified {x['session']} screen."
        )
        rows.append(lead(x["kind"], x["symbol"], x.get("state") or x.get("rank"), msg))
    market = research.get("market", {})
    sectors = {
        r.get("symbol"): r
        for r in market.get("sectors", [])
        if numeric(r.get("close_change_pct"))
        and timely(r.get("received_at"), cutoff)
        and r.get("session") == str(completed(cutoff))
    }
    if {"XLK", "XLI", "SPY"} <= sectors.keys():
        dif = sectors["XLI"]["close_change_pct"] - sectors["XLK"]["close_change_pct"]
        leader = "XLI" if dif > 0 else "XLK" if dif < 0 else None
        if leader:
            msg = f"{leader} led the technology/industrials pair by {abs(dif):.2f} percentage points on {sectors[leader]['session']}; a one-day sector observation."
            rows.append(
                lead(
                    "sector_comparison",
                    leader,
                    "relative_leader",
                    msg,
                    source=sectors[leader].get("source"),
                    evidence=msg,
                )
            )
    for c in market.get("calendar", []):
        now = cutoff.astimezone(NY).date()
        try:
            start, end = date.fromisoformat(c["start"]), date.fromisoformat(c["end"])
        except (KeyError, TypeError, ValueError):
            continue
        if (
            timely(c.get("observed_at"), cutoff)
            and start - timedelta(days=7) <= now <= end
        ):
            stage = "underway" if start <= now else "upcoming"
            msg = f"{c['description']}, scheduled {start} to {end} ({stage})."
            rows.append(
                lead(
                    "macro_catalyst",
                    "SPY",
                    [str(start), str(end), stage],
                    msg,
                    source=c.get("source"),
                    evidence=msg,
                )
            )
    if timely(REVIEWED_AT, cutoff):
        events = (
            (
                "NVDA",
                "2026-12-03T15:00:00+00:00",
                "Senate export-control hearing",
                NOTES["NVDA"]["sources"][1]["url"],
            ),
            (
                "GEV",
                "2026-12-03T13:00:00+00:00",
                "CEO investor fireside",
                NOTES["GEV"]["sources"][2]["url"],
            ),
        )
        for sym, at, name, url in events:
            clock = stamp(at)
            if clock - timedelta(days=1) <= cutoff <= clock + timedelta(days=1):
                stage = (
                    "release window reached; check the record"
                    if cutoff >= clock
                    else "scheduled"
                )
                msg = (
                    f"{sym} {name}, {clock.astimezone(NY):%b %d at %H:%M ET} ({stage})."
                )
                rows.append(
                    lead(
                        "issuer_catalyst",
                        sym,
                        [at, stage],
                        msg,
                        source=url,
                        evidence=msg,
                    )
                )
    unique = {r["evidence_key"]: r for r in rows}
    coverage = {
        "earnings_and_guidance": "Reviewed issuer results versus prior management ranges. Analyst consensus coverage is unavailable.",
        "fundamental_direction": "Comparable dated growth, margin, dilution and cash evidence for researched issuers.",
        "valuation": "Conditional issuer valuations and active production admissions have separate status.",
        "sectors_and_relative_momentum": "Technology versus industrials, index-relative price returns and the existing independent screen when complete.",
        "corporate_and_macro": "All recent filing issuers in the verified source, issuer-specific events and the FOMC calendar.",
        "horizons": "Event, short swing, medium-term operating review, long-term company case, short and protective hedge.",
        "market_wide_screen_current": bool(inputs.get("market_wide_current")),
        "market_wide_screen_session": inputs.get("market_wide_session"),
        "earnings_calendar_verified_days": (inputs.get("earnings_coverage") or {}).get(
            "days_verified"
        ),
        "earnings_calendar_requested_days": (inputs.get("earnings_coverage") or {}).get(
            "days_requested"
        ),
    }
    return {
        "as_of": cutoff.isoformat(),
        "leads": list(unique.values()),
        "coverage": coverage,
        "limitations": [
            "Coverage outside the issuer/portfolio universe depends on a fresh broad screen and confirmed event calendar.",
            "Issuer guidance beats measure performance versus management forecasts. A market consensus surprise requires a separately timestamped estimates source.",
            "One-day sector leadership, price moves and an arrived event window are follow-up leads. They carry no capital instruction.",
        ],
    }


_KNOWN = {
    "BRBR": "fundamental_compounder",
    "SNOW": "earnings_event",
    "NVDA": "fundamental_compounder",
    "RBRK": "fundamental_compounder",
    "ACM": "fundamental_compounder",
    "GEV": "fundamental_compounder",
}
_FAMILIES = {
    "portfolio_hedge": "SH",
    "market_swing": "QQQ",
    "tactical_directional_short": "QQQ",
    "strategic_beta": "SPY",
}


def memo(sym, family, horizon, cutoff):
    if sym == "FIVE" and family == "earnings_event":
        from .five_below import REVIEWED, review

        return review() if timely(REVIEWED, cutoff) else None
    if (
        sym == "ETN" and family in {"fundamental_compounder", "operating_conversion"}
    ) or (sym == "CRM" and family == "earnings_event"):
        return issuer_case(sym, horizon, as_of=cutoff)
    if _KNOWN.get(sym) == family:
        return {"as_of_utc": REVIEWED_AT, **NOTES[sym]}
    if _FAMILIES.get(family) == sym:
        return {**NOTES[family], "as_of_utc": REVIEWED_AT}
    return None


_KNOWN_ACCESSIONS = {
    "FIVE": {"000117760926000083"},
    "CRM": {"000110852426000258"},
    "SNOW": {"000164014726000046", "000162828026076732"},
}


def new_filings(case, known_at, cutoff):
    hits = []
    for c in case.get("citations", []):
        if (
            public_filing(c.get("url"))
            and timely(c.get("available_at"), cutoff)
            and stamp(c["available_at"]) > known_at
        ):
            if not any(
                a in c["url"] for a in _KNOWN_ACCESSIONS.get(case.get("symbol"), set())
            ):
                hits.append(c["url"])
    return sorted(set(hits))


def public_facts(case, cutoff):
    lines = []
    for key, item in sorted(case.get("fundamentals", {}).items()):
        if (
            not isinstance(item, dict)
            or not numeric(item.get("value"))
            or not timely(item.get("accepted_at"), cutoff)
        ):
            continue
        origin = urlsplit(item.get("source") or "")
        if (
            origin.hostname in {"www.sec.gov", "data.sec.gov"}
            and origin.scheme == "https"
        ):
            label = {
                "revenue_yoy_pct": "Revenue growth year over year",
                "net_margin_pct": "Net margin",
                "share_dilution_pct": "Change in diluted share count year over year",
                "ttm_free_cash_flow_margin_pct": "Trailing free-cash-flow margin",
            }.get(key)
            if label and item.get("period_end"):
                lines.append(
                    f"{label} for period ended {item['period_end']} was {item['value']:.2f}%."
                )
    return lines


def blockers(case, source):
    state = case.get("status")
    family = case.get("case_family")
    items = []
    if state == "rejected":
        items.append("rejected_by_native_evidence")
    elif state == "deferred":
        items.append("investment_evidence")
    elif state == "no_action":
        items.append(
            "maintain_control"
            if family == "strategic_beta"
            else "no_qualifying_trigger"
        )
    if case.get("native_action") == "BLOCKED":
        items.append("frozen_native_instruction")
    if family == "portfolio_hedge":
        items.append("risk_mandate_and_sizing")
    if family == "tactical_directional_short":
        items.append("borrow_and_execution_if_short")
    native = source.get("native", {}).get(case.get("symbol"), {})
    label = " ".join(native.get("blockers", []))
    if any(
        t in label
        for t in (
            "cash",
            "household",
            "available_shares",
            "order_terminal",
            "reserves_shares",
            "order_conflict",
        )
    ):
        items.append("account_or_order_evidence")
    if any(t in label for t in ("quote", "execution", "locate")):
        items.append("implementation_data")
    return list(dict.fromkeys(items))


def first_event_mark(case, cutoff, cache):
    """The single first regular close is reusable after later sessions advance."""
    sym = case["symbol"]
    if case.get("case_family") != "earnings_event" or sym not in (
        "CRM",
        "SNOW",
        "FIVE",
    ):
        return None
    d = date(2026, 12, 3)
    if cutoff < close(d):
        return None
    mark = case.get("latest_independent_close") or {}
    if not (
        mark.get("as_of")
        and stamp(mark["as_of"]) == close(d)
        and mark.get("source") == market_url(sym, d)
        and mark.get("symbol") == sym
        and mark.get("currency") == "USD"
        and numeric(mark.get("price"))
        and mark["price"] > 0
        and timely(mark.get("retrieved_at"), cutoff)
        and stamp(mark["retrieved_at"]) >= close(d)
    ):
        mark = archived_closes(cutoff, d, [sym], cache=cache).get(sym)
    if not mark:
        return None
    pre = {"CRM": 192.37, "SNOW": 298.75, "FIVE": 207.2599945}[sym]
    after = {"CRM": 171.1479, "SNOW": 319.7975, "FIVE": 222.89}[sym]
    observed_clock = "18:36" if sym == "FIVE" else "18:29"
    px = mark["price"]
    return {
        "session": str(d),
        "price_usd": px,
        "as_of": mark["as_of"],
        "source": mark["source"],
        "retrieved_at": mark["retrieved_at"],
        "description": f"The first post-release regular close on December 3 was ${px:,.2f}, {100 * (px / pre - 1):+.2f}% versus the December 2 regular close and {100 * (px / after - 1):+.2f}% versus its {observed_clock} ET after-hours chart observation.",
    }


def resolve(research, as_of, *, cache=CACHE):
    """Annotate each supplied case without overwriting its original disposition or information cutoff."""
    cutoff = stamp(as_of)
    source = research.get("discovery_inputs", {})
    if not timely(source.get("as_of"), cutoff):
        source = {}
    rows = []
    for case in research.get("opportunities", []):
        if case.get("source_cutoff") and not timely(case["source_cutoff"], cutoff):
            continue
        sym, family, horizon = case["symbol"], case["case_family"], case["horizon"]
        note = memo(sym, family, horizon, cutoff)
        if note and not timely(note["as_of_utc"], cutoff):
            note = None
        newer = new_filings(case, stamp(note["as_of_utc"]), cutoff) if note else []
        if note:
            for filing in source.get("filings", []):
                if (
                    filing["symbol"] == sym
                    and date.fromisoformat(filing["session"])
                    >= stamp(note["as_of_utc"]).astimezone(NY).date()
                    and filing["accession"].replace("-", "")
                    not in _KNOWN_ACCESSIONS.get(sym, set())
                ):
                    newer.append(filing["source"])
            newer = sorted(set(newer))
        if note and not newer:
            r = dict(note)
            resolution = (
                "dated_evidence_reviewed"
                if case.get("status") != "no_action"
                else "no_action_reviewed"
            )
            safe = r["evidence"][:3]
        else:
            facts = public_facts(case, cutoff)
            safe = [*(f"New SEC filing for {sym}: {url}" for url in newer), *facts][:3]
            r = {
                "summary": f"New filing for {sym} requires a new financial review."
                if newer
                else case.get("thesis", "Current case awaiting review."),
                "evidence": safe,
                "missing": case.get("uncertainty")
                or "A reviewed forecast, downside case and dated entry conditions.",
                "confirmation": "Reconcile the latest reported period, cash per share and any guidance with the prior reviewed period and valuation.",
                "invalidation": case.get("invalidation")
                or "A reversal of the underlying cash-flow or risk premise.",
                "trigger": "Review the new filing and compare its reported figures with prior guidance now."
                if newer
                else "Review the next issuer disclosure, validated valuation admission or bounded native instruction.",
                "valuation": "A dated prior valuation stays in the historical report. A new target requires independently reviewed evidence.",
                "scenarios": [],
                "sources": [{"label": "SEC filing", "url": u} for u in newer],
                "as_of_utc": min(
                    cutoff,
                    stamp(case.get("source_cutoff") or research.get("as_of") or as_of),
                ).isoformat(),
            }
            resolution = (
                "new_filing_requires_reassessment"
                if newer
                else "monitoring_review_required"
            )
        event_mark = first_event_mark(case, cutoff, cache) if note else None
        if event_mark:
            r["evidence"] = [event_mark["description"], *r["evidence"]]
            safe = [event_mark["description"], *safe][:3]
            r["sources"] = [
                {
                    "label": "First post-release regular session",
                    "url": event_mark["source"],
                },
                *r["sources"],
            ]
            if not newer:
                r["summary"] = event_mark["description"] + " " + r["summary"]
                r["as_of_utc"] = event_mark["retrieved_at"]
                r["trigger"] = (
                    "Reassess on revised issuer guidance, the next quarterly filing, or a newly admitted event valuation and bounded instruction."
                )
                r["missing"] = (
                    "A current issuer-specific valuation, qualified entry and exit terms, and subsequent operating evidence. The first regular-session price reaction has been observed."
                )
                resolution = "first_regular_reaction_observed"
        # Newer signed valuations retain their own decision horizon and admission lineage.
        admission = next(
            (
                c.get("url")
                for c in case.get("citations", [])
                if c.get("title") == "Admitted issuer valuation"
                and timely(c.get("available_at"), cutoff)
            ),
            None,
        )
        if (
            admission
            and (case.get("valuation") or {}).get("status") == "admitted_current"
            and not newer
        ):
            terms = case["valuation"]
            mapped = [
                (key, case.get("scenarios", {}).get(key) or {})
                for key in ("bear", "base", "bull")
            ]
            if all(
                v.get("capital_comparison_eligible") is True
                and numeric(v.get("target_price"))
                for key, v in mapped
            ):
                r["valuation"] = (
                    f"A signed {terms.get('method')} valuation is admitted for {terms.get('horizon')}."
                )
                r["scenarios"] = [
                    {
                        "label": key,
                        "price_usd": v["target_price"],
                        "assumptions": v.get("description"),
                    }
                    for key, v in mapped
                ]
                resolution = "admitted_valuation_reviewed"
        original_source = source.get("native", {}).get(sym, {})
        terms = case.get("native_terms") or {}
        r.update(
            symbol=sym,
            case_family=family,
            horizon=horizon,
            status=case.get("status"),
            research_resolution=resolution,
            blockers=blockers(case, source),
            native_action=case.get("native_action"),
            native_conditions=original_source.get("blockers", []),
            new_filing_urls=newer,
            public_review_evidence=safe,
            thesis=case.get("thesis"),
            first_regular_reaction=event_mark,
            has_new_evidence=bool(
                newer
                or admission
                or event_mark
                or (note and family not in {"portfolio_hedge", "strategic_beta"})
            ),
            alternatives=case.get("alternatives") or [],
            has_original_bounded_draft=original_source.get("has_bounded_draft"),
            eligible_for_simulated_entry=bool(case.get("eligible_for_simulated_entry")),
            eligible_for_simulated_reduction=bool(
                case.get("eligible_for_simulated_reduction")
            ),
        )
        r["evidence_key"] = digest(
            [
                sym,
                family,
                horizon,
                r["summary"],
                r["evidence"],
                r["valuation"],
                r["scenarios"],
                r["confirmation"],
                r["invalidation"],
                r["trigger"],
                r["missing"],
                sorted(case.get("material_filing_accessions") or []),
                r["status"],
                r["native_action"],
                terms.get("instruction_id"),
                admission,
                r["eligible_for_simulated_entry"],
                r["eligible_for_simulated_reduction"],
                original_source.get("blockers", []),
                newer,
                public_facts(case, cutoff),
            ]
        )
        apply_trigger(r, research.get("qqq_grouped_check"), cutoff)
        rows.append(r)
    return rows
