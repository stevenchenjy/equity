"""Cutoff-bound company research and original prospective registry audit."""

import csv, hashlib, io, json, math, sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from . import registry
from .native import apply_native
from .prices import stage_public_closes as stage_public_closes
from .prices import (
    CACHE,
    NY,
    close,
    completed,
    load_public_closes,
    previous_session,
    session,
    stamp,
    valid,
)

RUNTIME = Path.home() / "LocalRuntime/equity"
DAILY = "04_research/company_research/daily_decision.json"
CAPITAL = "08_reviews/current/capital_decision.local.json"
DATA = "03_source_data/equity_research"
RESEARCH = "04_research/company_research"
FED_URL = "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"
FED_OBS = "2026-12-02T22:00:05+00:00"
FACTS = {
    "revenue_yoy_pct": "year-over-year revenue growth",
    "net_margin_pct": "quarterly net margin",
    "ttm_free_cash_flow_margin_pct": "trailing free-cash-flow margin",
    "share_dilution_pct": "year-over-year change in diluted shares",
}

# Analyst questions conditional on the dated filings. The economic tests are not company guidance.
CASES = {
    "ETN": (
        "Electrical equipment orders support growth if Eaton converts backlog into sales and cash per diluted share.",
        "Order cancellations, acquisition costs or weaker cash conversion would undermine the case.",
        "Compare industrial exposure through XLI and broader exposure through SPY.",
    ),
    "CRM": (
        "Salesforce's enterprise subscription case depends on contracted demand turning into cash after economic compensation and financing costs.",
        "Slower current remaining performance obligations, weak organic growth or a widening gap between cash generation and per-share economics would weaken the case.",
        "Compare a diversified software or broad-market holding while the new filing is reconciled.",
    ),
    "SNOW": (
        "Snowflake's consumption model rewards sustained customer usage. Growth needs to survive slower cloud workloads and compensation dilution.",
        "Lower product revenue growth combined with weaker retention or persistent dilution would weaken the case.",
        "Compare broad technology exposure or await the filing update in cash.",
    ),
    "GEV": (
        "Grid investment supports GE Vernova if its equipment backlog converts at improving margins and services contribute recurring cash.",
        "Project delays, warranty charges or deteriorating contract margins would weaken the case.",
        "Compare industrial exposure through XLI.",
    ),
    "NVDA": (
        "Demand for accelerated computing can sustain NVIDIA's earnings if customers keep deploying new systems and gross margins hold.",
        "Lower data-center demand or falling cash per diluted share through a product transition would weaken the case.",
        "Compare the issuer concentration with QQQ or SPY.",
    ),
    "RBRK": (
        "Rubrik's subscription case depends on recurring revenue converting into cash per diluted share as the business scales.",
        "A deterioration in recurring growth alongside rising dilution would weaken the case.",
        "Compare broad software exposure or retain cash.",
    ),
    "ACM": (
        "AECOM's design-services case depends on converting awarded projects into cash as labor and contract costs change.",
        "Weak cash conversion across reporting periods or material project losses would weaken the case.",
        "Compare diversified industrial exposure through XLI.",
    ),
}
ETF = {
    "SPY": (
        "Maintain a diversified US large-cap benchmark for comparing proposed single-stock deployments.",
        "A change in the portfolio's required equity exposure or the capital reserve would reopen sizing.",
        "Cash and the existing broad-market position.",
    ),
    "QQQ": (
        "A Nasdaq-100 swing requires follow-through in the index and corroborating breadth. The latest completed close can establish a reference level.",
        "Failure of breadth or trend confirmation, or a reversal through a separately approved risk level, would invalidate a swing entry.",
        "SPY, a smaller unlevered allocation or cash.",
    ),
    "SH": (
        "An inverse S&P 500 ETF could reduce a measured positive market beta over a short risk window. Daily reset makes a multi-day hedge path dependent.",
        "Remove or resize only after beta, hedge budget, exposure drift and the exit window are independently measured.",
        "Compare trimming the underlying exposure, protective puts or remaining unhedged.",
    ),
}


def num(x):
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def eligible(value, cutoff):
    try:
        return bool(value) and stamp(value) <= cutoff
    except (ValueError, TypeError, AttributeError):
        return False


def read_file(path, cutoff):
    """Mutable files must have actually existed by the cutoff, including their last write."""
    try:
        with path.open("rb") as handle:
            import os

            before = os.fstat(handle.fileno())
            if datetime.fromtimestamp(before.st_mtime, timezone.utc) > cutoff:
                return None
            data = handle.read()
            after = os.fstat(handle.fileno())
            if (before.st_ino, before.st_mtime_ns, before.st_size) != (
                after.st_ino,
                after.st_mtime_ns,
                after.st_size,
            ):
                raise ValueError("source moved during read")
            return data
    except FileNotFoundError:
        return None


def optional_json(path, cutoff):
    raw = read_file(path, cutoff)
    if not raw:
        return {}
    r = json.loads(raw)
    return r if not r.get("generated_at") or eligible(r["generated_at"], cutoff) else {}


def read_csv(path, cutoff, clock):
    raw = read_file(path, cutoff)
    if raw is None:
        return {}
    return {
        r["ticker"]: r
        for r in csv.DictReader(io.StringIO(raw.decode()))
        if valid(r.get("ticker")) and eligible(r.get(clock), cutoff)
    }


def publication(runtime, cutoff):
    pub = runtime / "08_reviews/decision_publications.local"
    if not (pub / "current").exists():
        return {}, {}, None
    gen = (pub / "current").resolve(strict=True)
    if gen.parent != (pub / "generations").resolve():
        raise ValueError("unexpected publication directory")
    raw = read_file(gen / "manifest.json", cutoff)
    if not raw:
        return {}, {}, None
    if hashlib.sha256(raw).hexdigest() != gen.name:
        # The producer identifies a generation using canonical JSON, excluding formatting.
        m = json.loads(raw)
        from experiments.phase_vi.shadow.common import digest

        if digest(m) != gen.name:
            raise ValueError("publication manifest differs from physical generation")
    else:
        m = json.loads(raw)
    times = [stamp(m["provenance"]["generated_at"])]
    docs = []
    for member in (DAILY, CAPITAL):
        raw = read_file(gen / Path(member).name, cutoff)
        if raw is None:
            return {}, {}, None
        if hashlib.sha256(raw).hexdigest() != m["members"][member]:
            raise ValueError("publication member mismatch")
        doc = json.loads(raw)
        docs.append(doc)
        if member == CAPITAL:
            doc["_verified_member"] = m["members"][member]
        if doc.get("generated_at"):
            times.append(stamp(doc["generated_at"]))
    return (*docs, max(times).isoformat()) if max(times) <= cutoff else ({}, {}, None)


def citation(title, url, at):
    return {"title": title, "url": url, "available_at": at}


def financial_fields(row, cutoff):
    prov = json.loads(row.get("field_provenance_json") or "{}")
    obs = {}
    for k, label in FACTS.items():
        f = prov.get(k, {})
        if (
            f.get("status") != "available"
            or not eligible(f.get("available_at_utc"), cutoff)
            or num(row.get(k)) is None
        ):
            continue
        if any(
            isinstance(c, dict)
            and c.get("available_at_utc")
            and not eligible(c.get("available_at_utc"), cutoff)
            for c in f.get("components", [])
        ):
            continue
        obs[k] = {
            "value": num(row[k]),
            "label": label,
            "period_end": f.get("end"),
            "accepted_at": f["available_at_utc"],
            "source": f.get("source_url") or row.get("source_url"),
            "form": f.get("form"),
            "accession": f.get("accn"),
        }
    return obs


def calendar(cutoff):
    if not eligible(FED_OBS, cutoff):
        return []
    dates = [
        (
            "2026-12-08",
            "2026-12-09",
            "FOMC meeting and Summary of Economic Projections",
            "scheduled",
            FED_OBS,
        )
    ]
    observed_2027 = "2026-12-02T22:12:42+00:00"
    for start, end in (
        ("01-26", "01-27"),
        ("03-16", "03-17"),
        ("04-27", "04-28"),
        ("06-08", "06-09"),
        ("07-27", "07-28"),
        ("09-14", "09-15"),
        ("10-26", "10-27"),
    ):
        dates.append(
            ("2027-" + start, "2027-" + end, "FOMC meeting", "tentative", observed_2027)
        )
    return [
        {
            "start": a,
            "end": b,
            "description": c,
            "status": status,
            "source": FED_URL,
            "observed_at": observed,
        }
        for a, b, c, status, observed in dates
        if eligible(observed, cutoff) and b >= str(cutoff.astimezone(NY).date())
    ][:1]


def event_summary(event):
    return f" The Federal Reserve lists a {event['status']} meeting for {event['start']} through {event['end']}. Changes in the expected path of rates could affect long-duration equities."


def market_data(runtime, cutoff, market_rows, prices):
    rg = optional_json(runtime / RESEARCH / "market_regime.local.json", cutoff)
    allow = {str(completed(cutoff)), str(previous_session(completed(cutoff)))}
    sectors = []
    for ticker, label in (
        ("SPY", "US large caps"),
        ("QQQ", "Nasdaq-100"),
        ("XLK", "Technology"),
        ("XLI", "Industrials"),
        ("XLF", "Financials"),
        ("XLE", "Energy"),
    ):
        row = market_rows.get(ticker, {})
        if row.get("market_session_date") not in allow:
            continue
        a, b = num(row.get("last_price")), num(row.get("previous_close"))
        if a and b and a > 0 and b > 0:
            sectors.append(
                {
                    "symbol": ticker,
                    "exposure": label,
                    "session": row["market_session_date"],
                    "close_change_pct": 100 * (a / b - 1),
                    "received_at": row["data_timestamp"],
                    "source": row["data_source"],
                }
            )
    reg = rg.get("regime", "unavailable")
    status = rg.get("status", "unavailable")
    summary = f"The dated production regime is {reg} ({status})."
    if sectors:
        summary += (
            " "
            + ", ".join(
                f"{s['symbol']} {s['close_change_pct']:+.2f}% on {s['session']}"
                for s in sectors[:4]
            )
            + "."
        )
    ev = calendar(cutoff)
    if ev:
        summary += event_summary(ev[0])
    return {
        "summary": summary,
        "sectors": sectors,
        "calendar": ev,
        "regime_status": status,
        "regime": reg,
        "regime_source_at": rg.get("generated_at"),
        "coverage": {
            "independent_completed_closes": list(prices),
            "benchmark_and_sector_bars": len(sectors),
            "breadth_names": (rg.get("metrics") or {}).get("breadth_names"),
            "technical_confirmation": "A single close cannot establish a trend or provide an intraday entry.",
        },
    }


def case(sym, family, horizon, context):
    (
        daily,
        watch,
        held,
        inc,
        fund,
        models,
        dossiers,
        marks,
        market_rows,
        asof,
        published,
        files,
    ) = context
    native = watch.get(sym) or held.get(sym) or {}
    financial = fund.get(sym, {})
    obs = financial_fields(financial, asof)
    item = inc.get(sym, {})
    if not eligible(item.get("retrieved_at"), asof):
        item = {}
    filing = files.get(sym, [])
    events = [
        dict(f)
        for f in filing
        if f.get("filing_date", "") <= str(asof.astimezone(NY).date())
    ]
    pending = item.get("status") == "pending_incorporation"
    ds = dossiers.get(sym, {})
    if not ds or not eligible(ds.get("reviewed_at"), asof):
        ds = {}
    model = models.get("companies", {}).get(sym, {})
    covered = bool(native or obs or ds or events or sym in ETF)
    hypothesis = (CASES.get(sym) or ETF.get(sym)) if covered else None
    if not hypothesis:
        hypothesis = (
            (
                f"Review {sym}'s revenue growth, cash conversion and share count together before changing exposure.",
                "A reversal in per-share cash generation or a material filing would require a new review.",
                "Compare SPY and cash using the same capital and horizon.",
            )
            if covered
            else (
                f"No verified issuer case is available for {sym} in the selected sources.",
                "Reassess on dated issuer evidence and a verified position identity.",
                "Maintain the existing position pending reconciliation.",
            )
        )
    cites = []
    catalysts = []
    for f in obs.values():
        if f["source"]:
            cites.append(
                citation(
                    f.get("form") or "SEC reported fact", f["source"], f["accepted_at"]
                )
            )
    for ev in events:
        matched = ev.get("accession_number") == item.get("latest_material_accession")
        when = ev.get("accepted_at") or (
            item.get("latest_material_published_at") if matched else None
        )
        if when and not eligible(when, asof):
            continue
        cites.append(
            citation(
                f"{sym} {ev['form']} {ev['accession_number']}",
                ev["source_url"],
                when or published,
            )
        )
        catalysts.append(
            {
                "description": f"{ev['form']} filed {ev['filing_date']}. Review the dated filing before revising valuation.",
                "date": ev["filing_date"],
                "at": when,
                "source": ev["source_url"],
            }
        )
    if ds:
        for s in ds.get("sources", []):
            if (
                eligible(s.get("published_at"), asof)
                and eligible(s.get("fetched_at"), asof)
                and s.get("url")
            ):
                cites.append(
                    citation(
                        f"Reviewed {s.get('form', 'issuer source')}",
                        s["url"],
                        s["published_at"],
                    )
                )
    if published:
        cites.append(citation("Sealed research publication", DAILY, published))
    if not cites:
        cites.append(
            citation(
                "Bounded source coverage check",
                "local:company-research-coverage",
                asof.isoformat(),
            )
        )
    # Different reviewed facts may cite the same accession at the same clock.
    cites = list({(c["url"], c["available_at"]): c for c in cites}.values())
    price = None
    if sym in marks:
        m = marks[sym]
        price = {
            "value": m["price"],
            "at": m["as_of"],
            "source": m["source"],
            "basis": m["basis"],
            "received_at": m["retrieved_at"],
        }
    elif sym in market_rows:
        m = market_rows[sym]
        sday = m.get("market_session_date")
        n = num(m.get("last_price"))
        if (
            n
            and n > 0
            and sday in (str(completed(asof)), str(previous_session(completed(asof))))
        ):
            price = {
                "value": n,
                "at": close(datetime.fromisoformat(sday).date()).isoformat(),
                "source": m["data_source"],
                "basis": m["price_basis"],
                "received_at": m["data_timestamp"],
            }
    status = "deferred" if covered and sym not in ("SH", "SPY") else "no_action"
    if not covered:
        status = "unsupported"
    reasons = []
    if pending:
        reasons.append("Latest earnings disclosure awaits incorporation.")
    if not native.get("valuation_method") and sym not in ETF:
        reasons.append(
            "No current adopted company price-target method and horizon were supplied."
        )
    if sym == "QQQ":
        reasons.append(
            "A dated price alone does not confirm market breadth, a swing entry or an exit."
        )
    if sym == "SH":
        reasons.append(
            "The hedge mandate, measured portfolio beta, intended size and exit are unresolved."
        )
    if sym == "SPY":
        reasons.append(
            "Broad exposure is already a control. No independent deployment instruction."
        )
    if not covered:
        reasons.append("Missing verified current company evidence.")
    descriptions = [
        hypothesis[1],
        hypothesis[0],
        "The positive case requires confirmation by the next relevant operating or market observation.",
    ]
    scenarios = {}
    fwd = (model.get("sensitivity_scenarios") or {}).get("forward", [])
    names = [
        "slower_growth_more_dilution",
        "middle_sensitivity",
        "faster_growth_less_dilution",
    ]
    for key, identifier, desc in zip(("bear", "base", "bull"), names, descriptions):
        example = next(
            (
                r
                for r in fwd
                if r.get("years") == 3
                and r.get("sensitivity") == identifier
                and r.get("assumption_kind")
                == "illustrative_policy_sensitivity_not_company_forecast"
            ),
            {},
        )
        target = num(example.get("terminal_price"))
        scenarios[key] = {
            "description": desc,
            "target_price": target,
            "return_from_source_price": target / price["value"] - 1
            if target and price
            else None,
            "horizon": "3 years" if example else horizon,
            "kind": "illustrative_policy_sensitivity"
            if example
            else "qualitative_conditional",
            "assumptions": example.get("assumptions"),
            "capital_comparison_eligible": False,
        }
    if fwd:
        cites.append(
            citation(
                "Production long-horizon policy sensitivity",
                f"{RESEARCH}/long_horizon_research.local.json",
                models["generated_at"],
            )
        )
    if not catalysts and covered and sym not in ETF:
        catalysts.append(
            {
                "description": "Next issuer earnings disclosure. The selected source supplies no verified future release date.",
                "date": None,
                "at": None,
                "source": None,
            }
        )
    if sym in ETF and calendar(asof):
        catalysts.extend(calendar(asof))
    val = {
        "status": "illustrative_policy_grid_only"
        if any(s["target_price"] for s in scenarios.values())
        else "current_targets_unavailable",
        "current_issuer_forecast_available": False,
        "financial_period": financial.get("latest_period_end"),
        "latest_model_review_at": ds.get("reviewed_at"),
        "review_period": ds.get("financial_period_end"),
        "model_reference_session": models.get("market_session_date") if fwd else None,
    }
    known = [c["available_at"] for c in cites if c["available_at"]]
    if financial.get("fetched_at"):
        known.append(financial["fetched_at"])
    if item.get("retrieved_at"):
        known.append(item["retrieved_at"])
    if ds.get("reviewed_at"):
        known.append(ds["reviewed_at"])
    identity = registry.digest(
        [
            "v1",
            sym,
            family,
            horizon,
            native.get("action"),
            status,
            [
                (k, f["period_end"], f["accession"], f["value"])
                for k, f in sorted(obs.items())
            ],
            sorted(e.get("accession_number", "") for e in events),
            item.get("latest_material_accession"),
            item.get("status"),
            ds.get("review_id"),
            ds.get("version"),
            reasons,
            [(k, s["target_price"], s["assumptions"]) for k, s in scenarios.items()],
        ]
    )
    return {
        "symbol": sym,
        "case_family": family,
        "decision_key": identity,
        "horizon": horizon,
        "thesis": hypothesis[0],
        "status": status,
        "source_status": item.get("status")
        or native.get("action")
        or ("coverage_only" if covered else "unavailable"),
        "eligible_for_simulated_entry": False,
        "price": price,
        "valuation": val,
        "fundamentals": obs,
        "catalysts": catalysts,
        "scenarios": scenarios,
        "uncertainty": " ".join(reasons)
        or "No signed sizing or forecast probability is available.",
        "invalidation": hypothesis[1],
        "portfolio_exposures": {
            "held_in_production_view": sym in held,
            "role": "hedge"
            if sym == "SH"
            else "broad beta"
            if sym == "SPY"
            else "technology benchmark"
            if sym == "QQQ"
            else "single issuer",
        },
        "alternatives": [hypothesis[2]],
        "citations": cites,
        "source_cutoff": max(map(stamp, known)).isoformat(),
        "material_filing_accessions": [e["accession_number"] for e in events],
    }


def filed_event(case_row, runtime, cutoff):
    """Pin the reviewed exhibit, actual acceptance clock and the fiscal period separately."""
    sym = case_row["symbol"]
    if (
        sym == "ETN"
        and case_row["valuation"]["financial_period"] == "2026-09-30"
        and eligible(FED_OBS, cutoff)
    ):
        link = "https://www.eaton.com/us/en-us/company/news-insights/news-releases/2026/eaton-reports-record-third-quarter-2026-results.html"
        case_row["issuer_update"] = (
            "For Q3 2026 Eaton reported electrical backlog up 46% and aerospace backlog up 33% year over year. Orders support future sales only if customers take delivery and margins hold."
        )
        case_row["citations"].append(
            citation("Eaton Q3 2026 earnings release", link, FED_OBS)
        )
        case_row["decision_key"] = registry.digest(
            [case_row["decision_key"], "eaton-q3-2026-reviewed"]
        )
    if (
        sym != "CRM"
        or "0001108524-26-000258" not in case_row["material_filing_accessions"]
    ):
        return
    exhibit_root = (
        runtime
        / "02_filings/issuer_filings/CRM/0001108524-26-000258/exhibits/crm-q3fy27xexhibit991.htm"
    )
    raw = read_file(exhibit_root / "primary_document.raw", cutoff)
    when = "2026-12-02T21:06:37+00:00"
    if (
        raw is None
        or not eligible(when, cutoff)
        or hashlib.sha256(raw).hexdigest()
        != "a5dc1302cd3c1cad6c8a8d3f62560036ac4334888d2d227ab7f5089d95453561"
    ):
        return
    link = "https://www.sec.gov/Archives/edgar/data/1108524/000110852426000258/crm-q3fy27xexhibit991.htm"
    case_row["issuer_update"] = (
        "Salesforce reported $11.6 billion of revenue, up 13% including $470 million from Informatica, for the quarter ended October 31. Current remaining performance obligations grew 14% to $33.6 billion. Free cash flow fell 33% to $1.5 billion, while GAAP operating margin was 22.8%. Management raised the midpoint of FY27 revenue guidance by $75 million. Review organic demand and per-share cash conversion before using the older July financial model."
    )
    case_row["citations"].append(
        citation("Salesforce Q3 FY27 earnings exhibit", link, when)
    )
    case_row["price_precedes_event"] = bool(
        case_row["price"] and stamp(case_row["price"]["at"]) < stamp(when)
    )
    if case_row["price_precedes_event"]:
        case_row["uncertainty"] += (
            " The regular close predates the earnings release and cannot measure the market reaction."
        )
    case_row["decision_key"] = registry.digest(
        [case_row["decision_key"], "salesforce-Q3FY27-exhibit-reviewed"]
    )


def build(
    as_of,
    symbols=(),
    *,
    runtime=RUNTIME,
    registry_home=registry.REG,
    cache=CACHE,
    tracked_cases=(),
):
    from ..resolution.cases import extra_candidates, source_inputs
    from ..resolution.breadth import grouped_view
    from ..resolution import five_below

    cutoff = stamp(as_of)
    daily, capital, published = publication(runtime, cutoff)
    discovery_inputs = source_inputs(daily, capital, cutoff, published)
    watch = {
        r["ticker"]: r
        for r in daily.get("watch_candidates", [])
        if valid(r.get("ticker"))
    }
    held = {
        r["ticker"]: r
        for r in daily.get("held_positions", [])
        if valid(r.get("ticker"))
    }
    inc = optional_json(
        runtime / DATA / "earnings_incorporation_status.local.json", cutoff
    ).get("companies", {})
    fund = read_csv(runtime / DATA / "daily_fundamentals.csv", cutoff, "fetched_at")
    models = optional_json(
        runtime / RESEARCH / "long_horizon_research.local.json", cutoff
    )
    rs = optional_json(runtime / RESEARCH / "thesis_dossiers.local.json", cutoff).get(
        "records", []
    )
    dossiers = {}
    for r in sorted(
        (r for r in rs if eligible(r.get("reviewed_at"), cutoff)),
        key=lambda v: stamp(v["reviewed_at"]),
    ):
        dossiers[r["ticker"]] = r
    market_rows = read_csv(
        runtime / DATA / "market_data_snapshot.csv", cutoff, "data_timestamp"
    )
    files = {}
    for ev in daily.get("material_events", []):
        if (
            valid(ev.get("ticker"))
            and ev.get("filing_date")
            and ev.get("source_url")
            and ev.get("accession_number")
            and ev["filing_date"] <= str(cutoff.astimezone(NY).date())
        ):
            files.setdefault(ev["ticker"], []).append(ev)
    # A publication reset or holiday cannot turn an old filing into a new event.
    recent = [
        s
        for s in files
        if any(
            e["filing_date"] >= str(cutoff.astimezone(NY).date() - timedelta(days=7))
            for e in files[s]
        )
    ]
    rank = [
        s for s in watch if s not in ETF and financial_fields(fund.get(s, {}), cutoff)
    ]
    targets = list(dict.fromkeys(rank[:1] + recent[:1] + rank[1:]))[:2]
    try:
        audit, native = registry.audit(
            cutoff, registry_home, native_member=capital.get("_verified_member", "")
        )
    except (OSError, sqlite3.Error, ValueError, KeyError, TypeError) as error:
        audit = {
            "status": "unverified",
            "reason": type(error).__name__,
            "as_of": cutoff.isoformat(),
            "original_cutoff": registry.BASELINE,
        }
        native = {}
    positive = [s for s, r in native.items() if r["status"] == "PROPOSED"]
    negative = [s for s, r in native.items() if r["status"] == "REJECTED"]
    targets = list(dict.fromkeys(positive + targets))[:2]
    additional = list(
        dict.fromkeys(
            list(held)
            + [
                s.strip().upper()
                for s in symbols
                if isinstance(s, str) and valid(s.strip().upper())
            ]
        )
    )
    names = list(
        dict.fromkeys(
            targets + positive + recent + ["QQQ", "SH"] + additional + negative[:2]
        )
    )
    names.extend(extra_candidates(discovery_inputs, names))
    if five_below.active(cutoff):
        if "FIVE" not in recent:
            recent.append("FIVE")
        events = files.setdefault("FIVE", [])
        if not any(e["accession_number"] == five_below.ACCESSION for e in events):
            events.append(five_below.event())
    names = list(
        dict.fromkeys([*names, *recent, *(sym for sym, _, _ in tracked_cases)])
    )
    prices = load_public_closes(cutoff, names, cache=cache)
    mk = refresh_market(
        market_data(runtime, cutoff, market_rows, prices), cutoff, cache=cache
    )
    context = (
        daily,
        watch,
        held,
        inc,
        fund,
        models,
        dossiers,
        prices,
        market_rows,
        cutoff,
        published,
        files,
    )
    store = optional_json(
        runtime / "04_data/equity_research/company_valuation_admissions.local.json",
        cutoff,
    ).get("records", [])
    cases = []
    for s in names:
        family, horizon = (
            ("earnings_event", "1–20 sessions")
            if s in recent
            else ("market_swing", "5–20 sessions")
            if s == "QQQ"
            else ("portfolio_hedge", "1–5 sessions")
            if s == "SH"
            else ("strategic_beta", "1–3 years")
            if s == "SPY"
            else ("fundamental_compounder", "1–3 years")
        )
        row = case(s, family, horizon, context)
        if s == "FIVE" and family == "earnings_event" and five_below.active(cutoff):
            row["source_cutoff"] = max(
                stamp(row["source_cutoff"]), stamp(five_below.REVIEWED)
            ).isoformat()
        filed_event(row, runtime, cutoff)
        original = native.get(s)
        distinct_native = (
            original
            and original["status"] in {"PROPOSED", "REJECTED"}
            and family in {"portfolio_hedge", "market_swing"}
        )
        if distinct_native:
            from copy import deepcopy

            original_row = deepcopy(row)
            original_row["case_family"] = "native_capital_review"
            original_row["decision_key"] = registry.digest(
                [row["decision_key"], "native_capital_review"]
            )
            apply_native(original_row, original, cutoff)
            cases.append(original_row)
        if family not in {"portfolio_hedge", "market_swing"}:
            apply_native(
                row,
                native.get(s),
                cutoff,
                pending=inc.get(s, {}).get("status") == "pending_incorporation",
            )
            adopt_targets(row, watch.get(s) or held.get(s) or {}, cutoff, store)
        if row.get("issuer_update"):
            row["source_cutoff"] = max(
                stamp(row["source_cutoff"]),
                *(
                    stamp(c["available_at"])
                    for c in row["citations"]
                    if c["available_at"]
                ),
            ).isoformat()
        cases.append(row)
    cases.extend(horizon_reviews(cases, context, runtime))
    present = {(r["symbol"], r["case_family"], r["horizon"]) for r in cases}
    for sym, family, horizon in tracked_cases:
        if (sym, family, horizon) in present:
            continue
        # Re-evaluate the original economic subject with today's available sources.
        # A different ranked opportunity cannot supply its native instruction.
        row = case(sym, family, horizon, context)
        row["uncertainty"] += (
            " Original monitoring cohort. A current same-horizon decision is required."
        )
        cases.append(row)
        present.add((sym, family, horizon))
    return {
        "as_of": cutoff.isoformat(),
        "market": mk,
        "opportunities": cases,
        "registry": audit,
        "public_reference_prices": prices,
        "instrument_symbols": targets,
        "production_publication_at": published,
        "discovery_inputs": discovery_inputs,
        "qqq_grouped_check": grouped_view(runtime, cutoff),
        "coverage": {
            "ranked_watch": len(watch),
            "current_material_event_issuers": len(recent),
            "canonical_held": len(held),
            "held_and_requested": len(additional),
            "issued_cases": len(cases),
        },
    }


def render(report):
    lines = [
        "# Company and market research",
        "",
        f"Information available through {report['as_of']}.",
        "",
        report["market"]["summary"],
        "",
    ]
    calendar_rows = report["market"].get("calendar", [])
    for ev in calendar_rows:
        lines.extend(
            [
                f"{ev['status'].capitalize()} for {ev['start']} through {ev['end']}. {ev['description']}. [Federal Reserve calendar]({ev['source']})",
                "",
            ]
        )
    for r in report["opportunities"]:
        lines.extend(
            [f"## {r['symbol']} · {r['horizon']} · {r['status']}", "", r["thesis"], ""]
        )
        if r.get("issuer_update"):
            lines.extend([r["issuer_update"], ""])
        if r.get("technical_summary"):
            lines.extend([r["technical_summary"], ""])
        if r.get("native_action"):
            lines.extend(
                [
                    f"Original reviewed disposition: {r['native_action']} ({r['native_reason']}).",
                    "",
                ]
            )
        for f in r["fundamentals"].values():
            lines.append(
                f"- {f['label'].capitalize()} was {f['value']:.2f}% for the period ending {f['period_end']}. The filed fact was available {f['accepted_at']}."
            )
        if r["fundamentals"]:
            lines.append("")
        p = r.get("price")
        latest = r.get("latest_independent_close")
        if latest and (not p or latest["as_of"] != p["at"]):
            lines.extend(
                [
                    f"Separately observed regular close was ${latest['price']:.2f} as of {latest['as_of']}, received {latest['retrieved_at']}. [Independent price source]({latest['source']})",
                    "",
                ]
            )
        if p:
            lines.extend(
                [
                    f"Reference price was ${p['value']:.2f} at {p['at']} ({p['basis']}).",
                    "",
                ]
            )
        if r["valuation"].get("latest_model_review_at"):
            lines.extend(
                [
                    f"The earlier model review was dated {r['valuation']['latest_model_review_at']} for the period ending {r['valuation'].get('review_period')}.",
                    "",
                ]
            )
        for k, s in r["scenarios"].items():
            if s.get("kind") == "admitted_current_issuer_valuation":
                text = f"The adopted target is ${s['target_price']:.2f} over {s['horizon']}."
            elif s.get("target_price") is not None:
                a = s["assumptions"]
                text = f"The illustrative {s['horizon']} terminal price is ${s['target_price']:.2f} with revenue growth of {a['revenue_cagr_pct']}% per year, a terminal cash margin of {a['terminal_fcf_margin_pct']}%, dilution of {a['annual_dilution_pct']}% per year and a {a['terminal_price_to_fcf_multiple']}× terminal cash-flow multiple."
            else:
                text = s["description"]
            lines.append(f"- **{k.capitalize()} case** — {text}")
        lines.extend(
            [
                "",
                r["uncertainty"],
                "",
                f"Review trigger — {r['invalidation']}",
                "",
                *r["alternatives"],
                "",
            ]
        )
        for c in r.get("catalysts", []):
            lines.extend([c["description"], ""])
        for c in r["citations"]:
            path = c["url"]
            ref = (
                f"[{c['title']}]({path})"
                if path.startswith("https://")
                else str(c["title"])
            )
            lines.append(f"- {ref} · {c['available_at']}")
        lines.append("")
    reg = report["registry"]
    lines.extend(["## Prospective registry", ""])
    if reg.get("status") == "verified":
        for k, label in (("original", "Frozen original"), ("live", "Current verified")):
            v = reg[k]
            lines.extend(
                [
                    f"{label} cohort contains {v['decision_records']} records, {v['native_decision_groups']} native decision groups and {v['origin_specific_material_signatures']} within-source material signatures. Eligible securities account for {v['capture_and_forecast'].get('security_markout_eligible', 0)} records, with {v['capture_and_forecast'].get('mapped_sector', 0)} mapped sector comparators. {v['outcomes_due']} checkpoints are due and {v['observed_outcomes']} have been recorded.",
                    "",
                ]
            )
        lines.extend([reg["outcome_origin"], "", reg["live"]["interpretation"], ""])
    else:
        lines.append(
            "The original ledger could not be verified at this cutoff. Qualified native entry and outcome assessment are unavailable."
        )
    return "\n".join(lines)


def refresh_market(market, as_of, prices=None, *, cache=CACHE):
    """Update four benchmark/sector observations without promoting them to a breadth signal."""
    cutoff = stamp(as_of)
    d = completed(cutoff)
    symbols = ("SPY", "QQQ", "XLK", "XLI")
    prior = load_public_closes(
        cutoff, symbols, cache=cache, for_day=previous_session(d)
    )
    current = (
        prices
        if prices is not None
        else load_public_closes(cutoff, symbols, cache=cache)
    )
    changes = []
    labels = {
        "SPY": "US large caps",
        "QQQ": "Nasdaq-100",
        "XLK": "Technology",
        "XLI": "Industrials",
    }
    for sym in symbols:
        a = current.get(sym)
        b = prior.get(sym)
        if (
            not a
            or not b
            or not eligible(a["retrieved_at"], cutoff)
            or stamp(a["as_of"]) != close(d)
        ):
            continue
        changes.append(
            {
                "symbol": sym,
                "exposure": labels[sym],
                "session": str(d),
                "close_change_pct": 100 * (a["price"] / b["price"] - 1),
                "received_at": max(
                    stamp(a["retrieved_at"]), stamp(b["retrieved_at"])
                ).isoformat(),
                "source": a["source"],
                "previous_source": b["source"],
                "basis": "Nominal close-to-close price change, excludes distributions.",
            }
        )
    if not changes:
        return market
    sector = changes + [
        v
        for v in market["sectors"]
        if v["symbol"] not in {x["symbol"] for x in changes}
    ]
    summary = (
        ", ".join(
            f"{x['symbol']} {x['close_change_pct']:+.2f}% on {x['session']}"
            for x in changes
        )
        + "."
    )
    summary += f" These are nominal close-to-close returns. Production regime {market['regime']} ({market['regime_status']}) with {market['coverage']['breadth_names']} breadth constituents reported."
    if market["calendar"]:
        c = market["calendar"][0]
        summary += event_summary(c)
    return {
        **market,
        "summary": summary,
        "sectors": sector,
        "coverage": {**market["coverage"], "current_public_pairs": len(changes)},
    }


def adopt_targets(row, native, cutoff, store=()):
    """Admit the exact current, unexpired signed production valuation only."""
    if not row["eligible_for_simulated_entry"] or not row.get("price"):
        return
    proof = native.get("company_valuation_admission") or {}
    if isinstance(proof, str):
        try:
            proof = json.loads(proof)
        except ValueError:
            return
    if proof.get("status") != "admitted_current" or not proof.get("record_sha256"):
        return
    r = next(
        (
            v
            for v in store
            if v.get("ticker") == row["symbol"]
            and v.get("record_sha256") == proof["record_sha256"]
        ),
        None,
    )
    if (
        not r
        or not r.get("case_citations")
        or not r.get("method")
        or not r.get("horizon")
    ):
        return
    if any(
        not r.get(k) or r[k] != proof.get(k)
        for k in ("review_record_sha256", "model_sha256")
    ):
        return
    if (
        registry.digest({k: v for k, v in r.items() if k != "record_sha256"})
        != r["record_sha256"]
    ):
        return
    if (
        not eligible(r.get("reviewed_at"), cutoff)
        or not r.get("next_review_at")
        or stamp(r["next_review_at"]) <= cutoff
    ):
        return
    if r["financial_period_end"] != row["valuation"].get("financial_period"):
        return
    ts = [
        num((r.get("scenario_prices") or {}).get(k)) for k in ("bear", "base", "bull")
    ]
    if any(z is None or z <= 0 for z in ts) or ts != sorted(ts):
        return
    if row["price"]["at"] != close(completed(cutoff)).isoformat():
        return
    for k, target in zip(("bear", "base", "bull"), ts):
        row["scenarios"][k] = {
            **row["scenarios"][k],
            "target_price": target,
            "return_from_source_price": target / row["price"]["value"] - 1,
            "horizon": r["horizon"],
            "kind": "admitted_current_issuer_valuation",
            "assumptions": None,
            "capital_comparison_eligible": True,
        }
    row["valuation"].update(
        status="admitted_current",
        method=r["method"],
        horizon=r["horizon"],
        current_issuer_forecast_available=True,
    )
    row["citations"].append(
        citation(
            "Admitted issuer valuation",
            "local:company-valuation-admission/" + r["record_sha256"],
            r["reviewed_at"],
        )
    )
    row["decision_key"] = registry.digest([row["decision_key"], r["record_sha256"]])


def short_technical(runtime, cutoff):
    r = optional_json(runtime / DATA / "tactical_price_history.local.json", cutoff)
    now = completed(cutoff)
    q = (r.get("tickers") or {}).get("QQQ", {})
    if (
        r.get("validated") is not True
        or q.get("analytics_basis") != "split_adjusted_to_observed_session_v1"
        or r.get("market_session") not in {str(now), str(previous_session(now))}
    ):
        return None
    b = q.get("analytic_bars", [])[-20:]
    if len(b) != 20 or any(
        num(x.get("close")) is None or num(x["close"]) <= 0 for x in b
    ):
        return None
    days = [datetime.fromisoformat(x["session_date"]).date() for x in b]
    if (
        days[-1].isoformat() != r["market_session"]
        or any(not session(d) for d in days)
        or any(previous_session(d) != p for p, d in zip(days, days[1:]))
    ):
        return None
    return {
        "symbol": "QQQ",
        "session": r["market_session"],
        "available_at": r["generated_at"],
        "source": q["source_url"],
        "window_sessions": 20,
        "close_vs_average_pct": 100
        * (float(b[-1]["close"]) / (sum(float(x["close"]) for x in b) / 20) - 1),
        "price_change_5_sessions_pct": 100
        * (float(b[-1]["close"]) / float(b[-6]["close"]) - 1),
        "basis": q["analytics_basis"],
    }


def horizon_reviews(cases, context, runtime):
    from copy import deepcopy

    additional = []
    q = next((r for r in cases if r["case_family"] == "market_swing"), None)
    t = short_technical(runtime, context[9])
    if q and t:
        q["technical"] = t
        q["technical_summary"] = (
            f"Through {t['session']}, QQQ closed {t['close_vs_average_pct']:+.2f}% relative to its 20-session average and moved {t['price_change_5_sessions_pct']:+.2f}% over five sessions, on a split-adjusted price basis."
        )
        q["citations"].append(
            citation("Massive dated technical history", t["source"], t["available_at"])
        )

    def separate(
        base, family, horizon, thesis, bear, base_case, bull, status, uncertainty
    ):
        r = deepcopy(base)
        r.update(
            case_family=family,
            horizon=horizon,
            thesis=thesis,
            status=status,
            uncertainty=uncertainty,
            eligible_for_simulated_entry=False,
            eligible_for_simulated_reduction=False,
            native_terms=None,
        )
        r["valuation"] = {
            **r["valuation"],
            "status": "no_current_target_for_this_horizon",
            "current_issuer_forecast_available": False,
        }
        r["scenarios"] = {
            k: {
                "description": v,
                "target_price": None,
                "return_from_source_price": None,
                "horizon": horizon,
                "kind": "qualitative_conditional",
                "capital_comparison_eligible": False,
            }
            for k, v in zip(("bear", "base", "bull"), (bear, base_case, bull))
        }
        r["decision_key"] = registry.digest(
            [family, base["decision_key"], horizon, thesis, status]
        )
        return r

    if q:
        r = separate(
            q,
            "tactical_directional_short",
            "1–5 sessions",
            "Consider bearish Nasdaq-100 exposure only with a fresh downside trigger, corroborating breadth and independently verified implementation terms.",
            "A failed rally with broad selling could support a dated bearish setup.",
            "An inconclusive tape provides no directional edge.",
            "A broad advance or overnight squeeze could produce losses on bearish exposure.",
            "no_action",
            "No original independent bearish trigger, contemporaneous breadth confirmation, or verified borrow was supplied by these sources.",
        )
        r["invalidation"] = (
            "A recovery in breadth or the absence of a dated downside trigger removes the tactical short case."
        )
        r["alternatives"] = [
            "Cash, reducing an existing long, or a separately budgeted protective put."
        ]
        additional.append(r)
    medium = next(
        (
            r
            for r in cases
            if r["case_family"] == "fundamental_compounder" and r["fundamentals"]
        ),
        None,
    )
    if medium:
        etn = medium["symbol"] == "ETN"
        r = separate(
            medium,
            "operating_conversion",
            "1–4 quarters",
            "Track conversion of Eaton's Electrical and Aerospace backlog into revenue and cash per share over the next four quarterly reports."
            if etn
            else f"Test {medium['symbol']}'s reported revenue growth against margins and free cash flow per diluted share over its next four reports.",
            "Order delays, cost inflation or dilution reduce cash growth per share.",
            "Revenue grows while cash realization depends on working-capital timing.",
            "Rising sales and sustained margins increase cash per diluted share.",
            "deferred",
            "Quarterly cash and margin conversion require subsequent filings. The long-term terminal grid supplies no one-year target.",
        )
        additional.append(r)
    return additional
