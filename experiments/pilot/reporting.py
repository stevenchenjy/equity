"""Attach a dated summary of the isolated pilot ledger to existing reports."""

from datetime import timedelta
import json
from pathlib import Path
from experiments.phase_vi.shadow.common import stamp
from experiments.phase_vi_hardening.reporting import custody

HOME = Path.home() / "Library/Application Support/EquityLivePilot"


def summary(asof, home=HOME):
    from . import simulation

    if not home.is_dir():
        return None
    try:
        if custody.regular(home / "fault.json", private=True, missing=True):
            return {"status": "pilot callback failed"}
        raw = custody.read(home / "current.json", private=True, missing=True)
        if raw is None:
            return {"status": "pending first pilot callback"}
        value = json.loads(raw)
        age = stamp(asof) - stamp(value["at"])
        if not timedelta() <= age <= timedelta(minutes=45):
            return {"status": "pilot observation stale or outside report cutoff"}
        e = value["execution"]
        trial = value.get("accelerated_pilot")
        sleeve = e.get("accelerated") or {}
        return dict(
            status="observed",
            simulation=simulation.latest_verified(home, asof),
            at=value["at"],
            eligible=value["eligible_strategies"],
            orders=len(e["orders"]),
            fills=len(e["fills"]),
            issues=value["issues"],
            mark=e["mark"],
            accelerated=(
                dict(
                    status=trial["status"],
                    candidates=trial["candidates"],
                    orders=len(sleeve.get("orders", [])),
                    fills=len(sleeve.get("fills", [])),
                )
                if trial
                else None
            ),
            emergency_stop=e["emergency_stop"],
            location=str(home / "readiness.md"),
        )
    except (ValueError, KeyError, OSError, TypeError):
        return {"status": "pilot receipt unavailable"}


def lines(value):
    if not value:
        return []
    out = ["", "## Limited live pilot", ""]
    if value["status"] == "observed":
        out.extend(
            [
                f"{len(value['eligible'])} eligible strategies, {value['orders']} pilot order records and {value['fills']} actual fills as of {value['at']}.",
                "Readiness, rationale, costs and resulting exposure appear in the owner's local report.",
                "",
                f"[Live pilot report](<{value['location']}>)",
            ]
        )
        trial = value.get("accelerated")
        if trial:
            out.append(
                f"The separate $20 execution pilot reported {trial['candidates']} candidate decisions, {trial['orders']} order records and {trial['fills']} actual fills. Its latest observation was {trial['status'].replace('_', ' ')}."
            )
        simulation = value.get("simulation")
        if simulation and simulation["status"] == "verified":
            count = simulation["decision_entry_count"]
            entry = (
                "The decision-based simulation held $290 in cash."
                if count == 0
                else f"The source contained {count} eligible simulated entries."
            )
            out += [
                "",
                entry,
                f"[Hypothetical $290 allocations, costs and scenario results](<{simulation['report_path']}>)",
            ]
        elif simulation:
            out += [
                "",
                "The full-account simulation could not be verified at this cutoff.",
            ]
    else:
        out.append(value["status"].capitalize() + ".")
    return out
