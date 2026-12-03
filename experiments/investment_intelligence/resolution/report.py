"""Owner-facing changes and the evidence behind each research disposition."""

from collections import Counter
import posixpath

from ..summary import cell, clock, phrase


def prose(value):
    if isinstance(value, list):
        return " ".join(prose(item) for item in value if item)
    if isinstance(value, dict):
        return " · ".join(
            f"{k.replace('_', ' ')} {prose(v)}"
            for k, v in value.items()
            if v is not None
        )
    return str(value if value is not None else "").replace("\n", " ")


def detail(notes, research):
    lines = ["# Opportunity follow-up", ""]
    for row, case in zip(notes, research["opportunities"], strict=True):
        lines.extend(
            [
                f"## {row['symbol']} · {case['horizon']} · {case['case_family'].replace('_', ' ')}",
                "",
                f"**{phrase(row['research_resolution']).capitalize()}.** {prose(row.get('summary') or case['thesis'])}",
            ]
        )
        for field, title in (
            ("evidence", "Evidence"),
            ("valuation", "Valuation and payoff"),
            ("scenarios", "Conditional scenarios"),
            ("missing", "Unresolved"),
            ("confirmation", "Confirmation"),
            ("invalidation", "Invalidation"),
            ("trigger", "Next check"),
            ("blockers", "Eligibility"),
        ):
            value = row.get(field)
            if (
                field == "scenarios"
                and isinstance(value, list)
                and value
                and all(isinstance(x, dict) and "price_usd" in x for x in value)
            ):
                lines.extend(
                    [
                        "",
                        "| Scenario | Price (USD) | Price return | Assumptions |",
                        "|---|---:|---:|---|",
                    ]
                )
                for x in value:
                    ret = x.get("price_return_pct")
                    display = (
                        f"{ret:+.2f}%"
                        if isinstance(ret, (float, int))
                        else "Unquantified"
                    )
                    lines.append(
                        f"| {cell(x.get('label'))} | {x['price_usd']:.2f} | {display} | {cell(x.get('assumptions'))} |"
                    )
            elif value:
                lines.extend(["", f"**{title}.** {prose(value)}"])
        refs = [
            s
            for s in row.get("sources", [])
            if isinstance(s, dict) and str(s.get("url", "")).startswith("https://")
        ]
        if refs:
            lines.extend(
                [
                    "",
                    " · ".join(
                        f"[{s.get('label') or s.get('name') or 'Source'}]({s['url']})"
                        for s in refs
                    ),
                ]
            )
        lines.append("")
    return "\n".join(lines)


def telemetry(packet):
    research = packet["research"]
    close = research.get("public_close_refresh") or {}
    counts = Counter(
        v
        for name in ("symbols", "previous_session_symbols")
        for v in (close.get(name) or {}).values()
    )
    return dict(
        public_close_requests=counts["staged"] + counts["unavailable"],
        public_close_cache_hits=counts["cached"],
        public_close_failures=counts["unavailable"],
        public_close_error=research.get("public_close_refresh_error"),
        broker=packet["instruments"].get("request_telemetry"),
        broker_error=packet["instruments"].get("error_class"),
    )


def markdown(packet):
    res = packet["resolution"]
    reg = packet["resolution_registry"]
    validation = packet["instruments"].get("market_hours_validation") or {}
    events = reg["events"]
    notes = res["cases"]
    actual = packet["allocation"].get("selection", {})
    lines = [
        "# Equity investment intelligence",
        "",
        f"**{clock(packet['sealed_at'])}** · {phrase(actual.get('decision'), 'No action').capitalize()}",
        "",
        f"{reg['raw_events']} observations covered {reg['unique_opportunities']} opportunities. "
        f"New opportunities, thesis revisions and new investment decisions totaled {reg['new_opportunities']}, {reg['thesis_revisions']} and {reg['new_decisions']}, respectively. "
        f"{reg['unchanged_monitoring']} were unchanged monitoring observations.",
        "",
    ]
    material = [(e, n) for e, n in zip(events, notes, strict=True) if e["reasons"]]
    new_cases = [(e, n) for e, n in material if e["new_opportunity"]]
    if new_cases:
        lines.extend(["## Newly discovered opportunities", ""])
        for event, note in new_cases:
            lines.extend(
                [
                    f"**{event['symbol']} · {note['horizon']}.** {prose(note.get('summary'))}",
                    f"Next check — {prose(note['trigger'])}",
                    "",
                ]
            )
    material = [(e, n) for e, n in material if not e["new_opportunity"]]
    if material:
        lines.extend(["## What changed", ""])
        for e, n in material[:3]:
            lines.extend(
                [
                    f"**{e['symbol']} · {n['horizon']}.** {prose(n.get('summary') or n.get('research_resolution'))}",
                    f"Next check — {prose(n['trigger'])}",
                    "",
                ]
            )
    else:
        lines.extend(
            [
                "The current observations preserved every prior thesis and disposition.",
                "",
            ]
        )
    leads = res["discovery"].get("leads", [])
    new = set(reg["discovery_events"])
    if new:
        lines.extend(["## New screening evidence", ""])
        for x in [x for x in leads if x["evidence_key"] in new][:4]:
            lines.extend(
                [f"- **{x['symbol']}** · {prose(x.get('detail') or x['kind'])}"]
            )
        lines.append("")
    request = packet.get("codex_review")
    if request:
        target = posixpath.relpath(
            "research-reviews/" + request + ".md", "reports/" + packet["slot"]
        )
        lines.extend([f"[Codex assessment of these material changes]({target})", ""])
    lines.extend(
        [
            "## Decisions and next checks",
            "",
            "| Opportunity | Research horizon | Disposition | Reassessment trigger |",
            "|---|---|---|---|",
        ]
    )
    for e, n in zip(events, notes, strict=True):
        lines.append(
            f"| {e['symbol']} · {n['case_family'].replace('_', ' ')} | {n['horizon']} | {cell(n['status'])} | {cell(prose(n['trigger']))} |"
        )
    lines.extend(
        [
            "",
            "[Evidence, scenarios, valuations and eligibility for every case](company-research.md).",
            "",
            "## Portfolio and instruments",
            "",
        ]
    )
    for k, v in packet["portfolio"]["accounts"].items():
        lines.append(
            f"- **{k.title()}** · {phrase(v.get('status'))} at {clock(v.get('as_of'))}."
        )
    lines.extend(
        [
            "",
            f"Household coverage is {phrase(packet['portfolio']['household'].get('status'), 'partial')}. "
            "The cash and existing-holdings comparisons use the account cutoffs shown in the [portfolio and risk report](portfolio.md).",
            "",
            f"The market-hours validation status is **{phrase(validation.get('status'), 'unavailable')}**. "
            + (
                f"The next regular session opens {clock(validation['next_regular_open'])}. "
                if validation.get("next_regular_open")
                else ""
            )
            + "[Instrument economics, execution limits and source clocks](instruments.md).",
            "",
            "## Prospective record",
            "",
        ]
    )
    funding = packet["allocation"].get("selection", {})
    proposals = funding.get("proposed_conditional_positions")
    if isinstance(proposals, int):
        idx = lines.index("## Prospective record")
        lines[idx:idx] = [
            f"{proposals} conditional paper positions meet the funding and entry rules. "
            f"The simulation reserved ${funding.get('conditional_paper_cash_reserved_usd', 0):,.2f}. "
            "Retaining holdings and cash carries no modeled turnover cost.",
            "",
        ]
    market = packet["research"].get("market", {}).get("summary")
    if market:
        idx = lines.index("## Portfolio and instruments")
        lines[idx:idx] = ["## Market context", "", str(market), ""]
    f = packet["frozen"]
    lines.extend(
        [
            f"The five shadow portfolios have {f['shadow_sessions']} sealed sessions and {sum(f['shadow_fills'].values())} simulated fills. "
            f"The frozen Nasdaq strategy has {f['nasdaq_sessions']} sealed sessions and {f['nasdaq_fills']} simulated strategy {'fill' if f['nasdaq_fills'] == 1 else 'fills'}. "
            f"The original decision registry has {f['sealed_outcomes']} completed outcomes.",
            "",
        ]
    )
    activity = f.get("shadow_activity") or {}
    if activity:
        orders = activity["books"]
        lines += [
            "| Shadow portfolio | Working simulated orders | Rejected orders | Simulated fills |",
            "|---|---:|---:|---:|",
        ]
        for book, v in sorted(orders.items()):
            lines.append(
                f"| {book} | {v['open_simulated_orders']} | {v['order_states'].get('rejected', 0)} | {v['simulated_fills']} |"
            )
        state = activity["collector_outcomes"]
        lines += [
            "",
            f"The first eligible full close is {clock(activity['first_eligible_full_close'])}. "
            f"The collector lists {len(state.get('missed_sessions') or [])} missed sessions and "
            f"{len(state.get('issues') or [])} current issues.",
            "",
        ]
    execution = f.get("nasdaq_execution")
    if execution:
        lines += [
            f"Execution lineage covers {execution['primary_fills']} Nasdaq strategy fills and "
            f"{execution['benchmark_fills']} benchmark fills. Each trace links the original order, signal, close and source receipt. "
            + execution["order_rejection_tracking"],
            "",
        ]
    regular = packet.get("regular_session_evidence", {}).get("december_3_validation")
    if regular:
        lines += [
            "## December 3 market-hours verification",
            "",
            f"**{phrase(regular['status']).capitalize()}.** {regular['authenticated_regular_samples']} authenticated regular-session samples, "
            f"{regular['complete_book_sets']} complete book sets and {regular['firm_atomic_quotes']} firm multi-leg quotes. "
            f"The registered market window opens {clock(regular['scheduled_open'])}.",
            "",
        ]
        if regular.get("latest_verified_sample"):
            ref = posixpath.relpath(
                regular["latest_verified_sample"]["slot"] + "/instruments.md",
                packet["slot"],
            )
            lines += [
                f"[Latest verified regular-session instrument observations]({ref})",
                "",
            ]
    cf = packet.get("counterfactual")
    if cf:
        lines += [
            "## Outcomes after passing on an opportunity",
            "",
            f"{cf['unique_decisions']} distinct decisions are enrolled, including {cf['cohorts'].get('prospective', 0)} first recorded after registration. "
            f"{cf['outcome_checkpoints']} decision checkpoints have measured returns. "
            "The fixed horizons are 1, 5, 10, 20, 60 and 126 sessions.",
            "",
        ]
        if cf.get("next_unresolved_endpoint"):
            lines += [
                f"The earliest unmeasured endpoint is {cf['next_unresolved_endpoint']} at or after 18:00 Eastern. "
                "Missing dated prices leave a checkpoint pending.",
                "",
            ]
        if cf["outcome_checkpoints"]:
            lines += [
                "| Sessions | Cohort | Observed | Awaiting data | Directional comparisons | Mean missed upside | Mean avoided loss |",
                "|---:|---|---:|---:|---:|---:|---:|",
            ]
            for h, groups in cf["by_horizon"].items():
                for cohort, v in groups.items():
                    if v["calendar_matured"]:
                        values = [
                            "—" if v[k] is None else f"{v[k]:.2%}"
                            for k in ("mean_missed_upside", "mean_avoided_loss")
                        ]
                        lines += [
                            f"| {h} | {phrase(cohort)} | {v['observed']} | {v['awaiting_data']} | {v['directional_comparisons']} | {values[0]} | {values[1]} |"
                        ]
            lines += ["", cf["measurement"], ""]
    review = res.get("eligibility_review")
    if review:
        lines += [
            "## Eligibility review",
            "",
            "The proposed distinction applies to research triage. "
            "The registered dispositions above govern the simulations.",
            "",
        ]
        for category, count in sorted(review["counts"].items()):
            names = [
                r["symbol"] + " " + r["horizon"]
                for r in review["cases"]
                if r["interpretation"] == category
            ]
            lines += [
                f"- **{category.capitalize()} ({count})** · " + ", ".join(names) + "."
            ]
        lines += ["", review["proposal"], ""]
    original = res.get("original_review_slot")
    if original and original != packet["slot"]:
        target = posixpath.relpath(original + "/company-research.md", packet["slot"])
        lines.extend([f"[Original twelve-case follow-up]({target})", ""])
    lines.extend(
        [
            "[Decision identifiers, discovery coverage, source ledger references and request counts](report.json).",
            "",
        ]
    )
    from experiments.pilot import reporting

    lines.extend(reporting.lines(packet.get("live_pilot")))
    return "\n".join(lines)
