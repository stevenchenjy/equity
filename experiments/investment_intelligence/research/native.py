"""Original Phase VI B conditions translated to reported paper research eligibility."""

from experiments.phase_vi.engines.active import active_records
from experiments.phase_vi.shadow.common import NY, stamp
from .registry import digest

INCEPTION = "2026-12-02T18:31:04.727699+00:00"


def canonical_events(snapshot, member, asof):
    if not member or snapshot.get("status") != "ok":
        return {}
    # Latest verified generation selection and economic draft validation belong to frozen B.
    gens = [e for e in snapshot["events"] if e["origin"] == "capital_generation"]
    if not gens:
        return {}
    latest = max(stamp(e["source_time"]) for e in gens)
    newest = [g for g in gens if stamp(g["source_time"]) == latest]
    if {g["source_id"] for g in newest} != {member}:
        return {}
    candidates = [
        e
        for e in snapshot["events"]
        if e["origin"] == "capital_opportunity"
        and e["source_id"].startswith(member + "/")
    ]
    reduced = {**snapshot, "events": newest + candidates}
    cutoff = stamp(asof)
    rows = active_records(
        str(cutoff.astimezone(NY).date()),
        cutoff.isoformat(),
        cutoff.isoformat(),
        "intraday",
        reduced,
    )
    groups = {}
    for r in rows:
        if (r.get("source_link") or {}).get("canonical_current") and r.get(
            "underlying"
        ):
            groups.setdefault(r["underlying"], []).append(r)
    # Do not choose between simultaneous conflicting source instructions.
    out = {}
    for sym, entries in groups.items():
        if (
            len(
                {
                    (
                        r["source_action"],
                        (r.get("implementation") or {}).get("instruction_id"),
                        r["reason"],
                    )
                    for r in entries
                }
            )
            == 1
        ):
            out[sym] = entries[-1]
    return out


def apply_native(row, native, asof, *, pending=False):
    if not native:
        return
    sym = row["symbol"]
    act = str(native["source_action"]).upper()
    impl = native.get("implementation") or {}
    reason = native["reason"]
    state = native["status"]
    row["native_action"] = act
    row["native_reason"] = reason
    row["native_terms"] = impl or None
    row["eligible_for_simulated_reduction"] = False
    row["source_status"] = act
    if state == "REJECTED" or act in {
        "INVALIDATED",
        "THESIS_INVALIDATED",
        "REJECTED",
        "EXIT_INVALIDATED",
    }:
        row["status"] = "rejected"
    elif state == "DEFERRED":
        row["status"] = "deferred"
    elif state == "NO_ACTION":
        row["status"] = (
            "no_action"
            if reason == "original_day_draft_expired"
            or act in {"HOLD", "MAINTAIN", "NO_ACTION", "DO_NOT_ADD"}
            else row["status"]
        )
    elif state == "PROPOSED":
        t = stamp(asof)
        if not stamp(impl["starts_at"]) <= t < stamp(impl["expires_at"]):
            row["status"] = "deferred"
        elif impl["side"] == "buy" and pending:
            row["status"] = "deferred"
        elif impl["side"] == "buy":
            row["eligible_for_simulated_entry"] = True
            row["status"] = "conditional_paper_candidate"
        elif impl["side"] == "sell":
            row["eligible_for_simulated_reduction"] = True
            row["status"] = "conditional_paper_reduction"
        period = native.get("holding_period") or {}
        row["native_horizon"] = period
        row["horizon"] = str(
            period.get("source_horizon")
            or "native day instruction, holding horizon unspecified"
        ).replace("_", " ")
        if native.get("directional_thesis"):
            row["thesis"] = native["directional_thesis"]
        row["invalidation"] = native["invalidation"]
        row["uncertainty"] = (
            "The source limit, cancellation terms and original window bind any paper comparison. Fill, quantity and funding are unresolved."
        )
        if pending:
            row["uncertainty"] += (
                " A newer earnings disclosure remains pending incorporation."
            )
    sources = native["sources"]
    row["citations"].extend(
        {
            "title": "Sealed native capital decision",
            "url": "local:phase-v-registry/" + s["native_id"],
            "available_at": s["available_at"],
        }
        for s in sources
    )
    row["source_cutoff"] = max(
        [stamp(row["source_cutoff"])] + [stamp(s["available_at"]) for s in sources]
    ).isoformat()
    row["decision_key"] = digest(
        [
            row["decision_key"],
            act,
            reason,
            (impl or {}).get("instruction_id"),
            row["status"],
            # The observer subject already binds the horizon. Preserve version-one identities on replay.
            sym,
        ]
    )
