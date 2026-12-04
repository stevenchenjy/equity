"""Publish one registered research observation inside the existing private reporting cycle."""

from datetime import UTC, datetime
from pathlib import Path
import json
import re
import posixpath

from experiments.operational_integration.operations import worker
from experiments.phase_vi_hardening.reporting import custody
from . import journal
from .resolution import (
    counterfactual,
    eligibility,
    report as followup_report,
    reviews,
    session_evidence,
    versions,
)

DETAILS = ("company-research.md", "instruments.md", "portfolio.md")


def deps():
    from . import portfolio, instruments
    from .research import live_source

    return portfolio, instruments, live_source


def selected_symbols(research):
    ranked = research.get("instrument_symbols")
    if ranked is None:
        ranked = [case["symbol"] for case in research["opportunities"]]
    names = []
    for ticker in ranked:
        if (
            isinstance(ticker, str)
            and re.fullmatch(r"[A-Z][A-Z0-9.-]{0,9}", ticker)
            and ticker not in (*names, "QQQ")
        ):
            names.append(ticker)
        if len(names) == 2:
            break
    return [*names, "QQQ"]


def held_names(portfolio):
    return sorted(
        {
            x["symbol"]
            for a in portfolio.get("accounts", {}).values()
            for x in a.get("holdings", [])
            if x.get("symbol")
        }
    )


def collect(start, view):
    portfolio, instruments, live = deps()
    account = portfolio.build(start)
    research = live.build(
        start, symbols=held_names(account), tracked_cases=view.get("tracked_cases", ())
    )
    targets = selected_symbols(research)
    # Only closes published and actually retrieved before their separate analysis cutoff are eligible.
    # Research cases retain their earlier source cutoffs even if new market data arrives.
    try:
        close_names = list(
            dict.fromkeys(
                [
                    *targets,
                    "SPY",
                    "XLK",
                    "XLI",
                    *(r["symbol"] for r in research["opportunities"]),
                ]
            )
        )[:24]
        research["public_close_refresh"] = live.stage_public_closes(symbols=close_names)
        checked = datetime.now(UTC)
        updated = live.load_public_closes(checked, close_names)
        for row in research["opportunities"]:
            row["latest_independent_close"] = updated.get(row["symbol"])
        research["public_reference_prices"] = {
            **research.get("public_reference_prices", {}),
            **updated,
        }
        research["market"] = live.refresh_market(research["market"], checked, updated)
        research["public_close_checked_at"] = checked.isoformat()
    except (OSError, ValueError, RuntimeError, TimeoutError) as exc:
        research["public_close_refresh_error"] = type(exc).__name__
    # Live broker numbers live only inside the adapter's in-memory comparison.
    try:
        transient = instruments.build(
            datetime.now(UTC),
            targets,
            portfolio={
                **account,
                "public_reference_prices": research.get("public_reference_prices", {}),
            },
        )
        observed = instruments.persistable(transient)
        del transient
    except Exception as exc:
        observed = {
            "scope": "broker_read_unavailable",
            "status": "unavailable",
            "error_class": type(exc).__name__,
            "symbols": [],
            "requested_symbols": targets,
        }
    allocation = portfolio.compare(account, research["opportunities"], observed)
    details = {
        "company-research.md": live.render(research),
        "portfolio.md": portfolio.render(account, allocation),
        "instruments.md": instruments.render(observed)
        if observed.get("scope") != "broker_read_unavailable"
        else "The broker read was unavailable. The next live callback can reassess these routes.\n",
    }
    titles = {
        "company-research.md": "Company research",
        "instruments.md": "Instrument evidence and scenarios",
        "portfolio.md": "Brokerage holdings and capital comparisons",
    }
    for name, content in details.items():
        if not re.search(r"^# [^#]", content, re.M):
            details[name] = f"# {titles[name]}\n\n" + content
    result = dict(
        portfolio=account,
        research=research,
        instruments=observed,
        allocation=allocation,
        instrument_symbols=targets,
        detail_markdown=details,
        frozen={
            "shadow_sessions": view["shadow_sessions"],
            "shadow_fills": view["shadow_simulated_fills"],
            "nasdaq_sessions": view["nasdaq"]["sessions"],
            "nasdaq_fills": view["nasdaq"]["simulated_primary_fills"],
            "registry_decisions": view["decisions"]["decisions"],
            "sealed_outcomes": view["decisions"]["outcomes"],
            "shadow_activity": view.get("shadow_activity"),
            "nasdaq_execution": view["nasdaq"].get("execution_trace"),
        },
    )
    if view.get("live_pilot"):
        result["live_pilot"] = view["live_pilot"]
    if versions.eligible(start):
        from .resolution import cases as followup

        checked = datetime.now(UTC)
        result["resolution"] = {
            "as_of": checked.isoformat(),
            "cases": followup.resolve(research, checked),
            "discovery": followup.discovery(research, checked),
            "source_lineage": {
                "phase_vi": view.get("simulated_source_lineage"),
                "nasdaq_primary": view["nasdaq"].get("source_lineage"),
                "phase_v_outcomes": {
                    "count": view["decisions"].get("outcomes"),
                    "latest": view["decisions"].get("recent_outcomes"),
                },
            },
        }
        result["resolution"]["eligibility_review"] = eligibility.assess(
            result["resolution"]["cases"]
        )
        result["resolution"]["telemetry"] = followup_report.telemetry(result)
        result["detail_markdown"]["company-research.md"] = (
            followup_report.detail(result["resolution"]["cases"], research)
            + "\n"
            + re.sub(r"^(#{1,5}) ", r"#\1 ", details["company-research.md"], flags=re.M)
        )
    return result


def detail_files(packet):
    details = packet["detail_markdown"]
    if set(details) != set(DETAILS):
        raise ValueError("expected the three registered detail documents")
    for name in DETAILS:
        raw = details[name].encode()
        if not raw.strip():
            raise ValueError("empty intelligence appendix")
        yield name, raw


def publish_details(dest, packet, verify=False):
    for name, raw in detail_files(packet):
        path = dest / name
        if verify:
            if custody.read(path, private=True) != raw:
                raise ValueError("research detail differs from sealed packet")
        else:
            custody.publish(path, raw, private=True)


def current(db, home, status):
    row = db.execute(
        "SELECT slot,asof,body FROM bundles WHERE slot LIKE 'intelligence/%' AND published=1 "
        "ORDER BY rowid DESC LIMIT 1"
    ).fetchone()
    if row is None:
        return {"status": status, "latest": None}
    slot, asof, body = row
    packet = json.loads(body)
    observed = packet["instruments"]
    broker_status = observed.get("auth_status")
    unavailable = observed.get(
        "scope"
    ) == "broker_read_unavailable" or broker_status not in (None, "authenticated")
    return {
        **(
            {
                "resolution_registry": {
                    k: v
                    for k, v in packet["resolution_registry"].items()
                    if k
                    in (
                        "raw_events",
                        "unique_opportunities",
                        "thesis_revisions",
                        "new_decisions",
                        "unchanged_monitoring",
                    )
                },
                "new_candidates": [
                    {
                        "symbol": note["symbol"],
                        "horizon": note["horizon"],
                        "summary": note["summary"],
                        "trigger": note["trigger"],
                    }
                    for event, note in zip(
                        packet["resolution_registry"]["events"],
                        packet["resolution"]["cases"],
                        strict=True,
                    )
                    if event["new_opportunity"]
                ],
                "monitoring_subjects": [
                    event["symbol"]
                    for event in packet["resolution_registry"]["events"]
                    if not event["reasons"]
                ],
                "codex_review": reviews.status(db, packet.get("codex_review")),
                "review_usage": reviews.usage_summary(db),
            }
            if "resolution_registry" in packet
            else {}
        ),
        "market_read_unavailable": unavailable,
        "status": status,
        "latest": slot,
        "observed": asof,
        "private_report": str(Path(home) / "reports" / slot / "report.md"),
    }


def tracking_cohort(db, start):
    slot = "intelligence/2026-12-02/postmarket-1830"
    row = db.execute(
        "SELECT body,sha FROM bundles WHERE published=1 AND slot=? AND asof<=?",
        (slot, journal.stamp(start).isoformat()),
    ).fetchone()
    if not row:
        return ()
    body, digest = row
    if worker.digest(body) != digest:
        raise ValueError("original monitoring cohort digest differs")
    packet = json.loads(body)
    if packet["slot"] != slot or journal.stamp(packet["sealed_at"]) > journal.stamp(
        start
    ):
        raise ValueError("monitoring cohort publication clock mismatch")
    return tuple(
        (c["symbol"], c["case_family"], c["horizon"])
        for c in packet["research"]["opportunities"]
    )


def scheduled(
    db,
    home,
    start,
    view,
    *,
    collector=collect,
    clock=lambda: datetime.now(UTC),
    fail=lambda stage: None,
    reviewer=reviews.analyze,
):
    from .summary import markdown

    reviews.initialize(db)
    slot = journal.slot(start)
    if slot is None:
        return current(db, home, "outside_registered_hours")
    worker.publish_pending(db, home, fail)
    if db.execute("SELECT 1 FROM bundles WHERE slot=?", (slot,)).fetchone():
        reviews.dispatch(db, home, reviewer)
        return current(db, home, "already_published")
    packet = collector(start, {**view, "tracked_cases": tracking_cohort(db, start)})
    if "resolution" in packet and view.get("market_wide", {}).get("material_filings"):
        discovery = packet["resolution"]["discovery"]
        leads = discovery.setdefault("leads", [])
        known = {entry["evidence_key"] for entry in leads}
        leads.extend(
            entry
            for entry in view["market_wide"]["material_filings"]
            if entry["evidence_key"] not in known
        )
    track_outcomes = "resolution" in packet and journal.stamp(start) >= journal.stamp(
        counterfactual.protocol()["registered_at"]
    )
    if track_outcomes:
        counterfactual.initialize(db)
        prepared = counterfactual.prepare(db, home, start)
    end = journal.stamp(clock())
    if end < journal.stamp(start):
        raise ValueError("report clock reversed")
    packet.update(
        kind="investment_intelligence",
        slot=slot,
        started_at=journal.stamp(start).isoformat(),
        sealed_at=end.isoformat(),
        registration_sha256=journal.REGISTRATION_SHA,
        registration_commit=journal.REGISTRATION_COMMIT,
        authority="Owner-only investment research and simulated decision support. Funded orders: zero.",
    )
    journal.initialize(db)
    versions.initialize(db)
    with db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT 1 FROM bundles WHERE slot=?", (slot,)).fetchone():
            return current(db, home, "already_published")
        packet["observations"] = journal.record(db, packet, end)
        packet["period_quality"] = journal.periods(db, end)
        for period, row in packet["period_quality"].items():
            prefix = (
                "weekly/" + row["from"]
                if period == "week"
                else "monthly/" + row["from"][:7]
            ) + "/"
            legacy = db.execute(
                "SELECT slot FROM bundles WHERE slot LIKE ? AND published=1 AND asof<=? "
                "ORDER BY rowid DESC LIMIT 1",
                (prefix + "%", end.isoformat()),
            ).fetchone()
            if legacy:
                row["existing_performance_report"] = posixpath.relpath(
                    legacy[0] + "/report.md", slot
                )
        if "resolution" in packet:
            if not versions.eligible(start):
                raise ValueError("research resolution precedes registration")
            first = db.execute(
                "SELECT slot FROM opportunity_events ORDER BY seq LIMIT 1"
            ).fetchone()
            packet["resolution"]["original_review_slot"] = first[0] if first else slot
            if not first:
                attach_original_cases(db, packet, end)
            packet["resolution_registry"] = versions.record(db, packet)
            if track_outcomes:
                packet["counterfactual"] = counterfactual.update(
                    db, packet, end, prepared
                )
                packet["regular_session_evidence"] = session_evidence.daily(db, packet)
            packet["codex_review"] = reviews.enqueue(db, packet)
        body = worker.encoded(packet)
        md = (
            followup_report.markdown(packet)
            if "resolution" in packet
            else markdown(packet)
        ).encode()
        db.execute(
            "INSERT INTO bundles(slot,asof,body,md,sha,md_sha) VALUES(?,?,?,?,?,?)",
            (slot, end.isoformat(), body, md, worker.digest(body), worker.digest(md)),
        )
    fail("intelligence_after_commit")
    worker.publish_pending(db, home, fail)
    reviews.dispatch(db, home, reviewer)
    return current(db, home, "published")


def attach_original_cases(db, packet, cutoff):

    row = db.execute(
        "SELECT body FROM bundles WHERE slot=?",
        ("intelligence/2026-12-02/postmarket-1700",),
    ).fetchone()
    if not row:
        return
    from .resolution import cases as followup

    first = json.loads(row[0])
    original = first["research"]
    generation = packet["research"].get("discovery_inputs") or {}
    # Re-open native blocker details only from the very same signed publication.
    if generation.get("as_of") and generation["as_of"] == original.get(
        "production_publication_at"
    ):
        original = {**original, "discovery_inputs": generation}
    original_notes = followup.resolve(original, cutoff)

    def pair(c):
        return c["symbol"], c["case_family"], c["horizon"]

    if {pair(n) for n in original_notes} != {
        pair(c) for c in original["opportunities"]
    }:
        raise ValueError("original research case missing from follow-up")
    packet["resolution"]["original_audit"] = dict(
        slot=first["slot"], original_sealed_at=first["sealed_at"], cases=original_notes
    )
    shown = {pair(n) for n in packet["resolution"]["cases"]}
    absent = [
        (n, c)
        for n, c in zip(original_notes, original["opportunities"], strict=True)
        if pair(n) not in shown
    ]
    if absent:
        packet["detail_markdown"]["company-research.md"] += (
            "\n"
            + followup_report.detail(
                [n for n, c in absent], {"opportunities": [c for n, c in absent]}
            )
        )


def audit(db, home):
    rows = db.execute(
        "SELECT slot,body FROM bundles WHERE slot LIKE 'intelligence/%' ORDER BY rowid"
    )
    packets, observed, decisions = 0, 0, set()
    resolution_total = None
    counterfactual_cutoff = None
    previous = {}
    for slot, raw in rows:
        packet = json.loads(raw)
        dest = custody.private_directory(home, Path(home) / "reports" / slot)
        publish_details(dest, packet, verify=True)
        if (
            packet["registration_sha256"] != journal.REGISTRATION_SHA
            or journal.slot(packet["started_at"]) != slot
        ):
            raise ValueError("intelligence registration or observation clock mismatch")
        actual = db.execute(
            "SELECT subject,state,decision,kind,observed,disposition FROM research_observations "
            "WHERE slot=? ORDER BY seq",
            (slot,),
        ).fetchall()
        expected = list(journal.cases(packet))
        if len(actual) != len(expected) or len(actual) != len(packet["observations"]):
            raise ValueError("intelligence observation count mismatch")
        for (subject, state, ident, symbol, disposition, allocation), row, ob in zip(
            expected, actual, packet["observations"], strict=True
        ):
            old = previous.get(subject)
            kind = ("monitor" if old[0] == state else "revision") if old else "initial"
            decision = (
                old[1]
                if kind == "monitor"
                else journal.key(
                    [
                        journal.REGISTRATION_SHA,
                        subject,
                        state,
                        packet["sealed_at"],
                        slot,
                    ]
                )
            )
            if tuple(row) != (
                subject,
                state,
                decision,
                kind,
                packet["sealed_at"],
                disposition,
            ) or ob != dict(
                symbol=symbol,
                source_case=ident,
                subject=subject,
                state=state,
                research_status=disposition,
                allocation_status=allocation,
                observation=kind,
                decision_id=decision,
                sealed_at=packet["sealed_at"],
            ):
                raise ValueError("decision evidence link mismatch")
            previous[subject] = state, decision
            decisions.add(decision)
            observed += 1
        if "resolution_registry" in packet:
            versions.verify(db, packet)
            if "counterfactual" in packet:
                counterfactual.verify(db, packet)
                counterfactual_cutoff = packet["sealed_at"]
            if (
                "regular_session_evidence" in packet
                and session_evidence.daily(db, packet)
                != packet["regular_session_evidence"]
            ):
                raise ValueError("sealed market-hours evidence differs")
            resolution_total = packet["resolution_registry"]["cumulative"]
        packets += 1
    if (
        packets
        and db.execute("SELECT COUNT(*) FROM research_observations").fetchone()[0]
        != observed
    ):
        raise ValueError("observation without sealed research packet")
    return {
        **(
            {
                "opportunity_resolution": resolution_total,
                "material_reviews": reviews.audit(db, home),
            }
            if resolution_total
            else {}
        ),
        **(
            {
                "counterfactual_sources": counterfactual.verify_sources(
                    db, home, counterfactual_cutoff
                )
            }
            if counterfactual_cutoff
            else {}
        ),
        "reports": packets,
        "observations": observed,
        "distinct_decisions": len(decisions),
        "monitoring_repeats": observed - len(decisions),
    }
