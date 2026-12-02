"""Route existing research evidence to its appropriate horizon without issuing a new trade."""

from .schema import digest, validate


def attach_reviews(rows):
    """B preserves every native row. A/C/D add references to relevant company or event evidence."""
    research = {"A": [], "C": [], "D": []}
    for row in rows:
        link = row.get("source_link")
        if row["engine"] != "B" or not link:
            continue
        thesis = row.get("directional_thesis")
        scenarios = row.get("return_scenarios")
        facts = row.get("observed_facts", {})
        horizon = row.get("holding_period", {}).get("source_horizon")
        label = str(horizon or "").lower()
        event = row.get("catalyst_schedule")
        side = row.get("source_action")
        ref = dict(
            opportunity_id=row["opportunity_id"],
            registry_id=link["registry_decision_id"],
            underlying=row["underlying"],
            action=side,
            recorded_thesis=thesis,
            recorded_scenarios=scenarios,
            catalysts=event,
            source_sha256=row["sources"][0]["sha256"],
            source_time=row["sources"][0]["originated_at"],
            instruction="research_context_only",
            model_effect="none",
        )
        if row["underlying"] and (
            scenarios
            or "long_term" in label
            or link["origin"] in {"assessment", "manual"}
            and thesis
        ):
            research["A"].append(ref)
        if event or "tactical" in label:
            research["C"].append(ref)
        if str(side).upper() in {"REDUCE_REVIEW", "EXIT_REVIEW"} or facts.get(
            "raw_action"
        ) in {"deteriorating", "challenged"}:
            research["D"].append(ref)
    for r in rows:
        # B records carry the original evidence. Auxiliary review never overrides an engine's frozen rule.
        r["related_research"] = research.get(r["engine"], [])
        r["version_id"] = digest({k: v for k, v in r.items() if k != "version_id"})
        validate(r)
    return rows
