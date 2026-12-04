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
            performance=value.get("experimental_performance"),
            shadow_comparison=value.get("experimental_shadow_comparison"),
            account=value.get("account_evidence"),
            scanner=value.get("scanner_pilot"),
            experimental_mark=sleeve.get("mark"),
            eligible=value["eligible_strategies"],
            orders=len(e["orders"]),
            fills=len(e["fills"]),
            issues=value["issues"],
            mark=e["mark"],
            accelerated=(
                dict(
                    status=trial["status"],
                    limit_usd=trial.get("limit_usd"),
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
                f"{len(value['eligible'])} formally qualified strategies, {value['orders']} pilot order records and {value['fills']} actual fills as of {value['at']}.",
                "Readiness, rationale, costs and resulting exposure appear in the owner's local report.",
                "",
                f"[Live pilot report](<{value['location']}>)",
            ]
        )
        trial = value.get("accelerated")
        if trial:
            out.append(
                f"The experimental pilot (USD {trial.get('limit_usd') or 'unverified'} limit at observation) reported {trial['candidates']} native candidate decisions, {trial['orders']} order records and {trial['fills']} actual fills. Its latest observation was {trial['status'].replace('_', ' ')}."
            )
        perf = value.get("performance")
        if perf:
            out.append(
                f"Experimental realized P&L USD {perf['realized_usd']}, unrealized USD {perf['unrealized_usd']}, confirmed fees USD {perf['fees_usd']}, fills awaiting fees {perf['pending_fee_fills']}."
            )
            mark = value.get("experimental_mark") or {}
            out.append(
                f"Marked exposure USD {mark.get('exposure_usd', '0')}, drawdown {float(mark.get('drawdown', 0)):.2%}."
            )
        comparison = value.get("shadow_comparison")
        if comparison:
            if comparison["status"] == "matched":
                closes = ", ".join(
                    f"{k} {v:.2%}" for k, v in comparison["shadow"].items()
                )
                out.append(
                    f"From {comparison['first']} to {comparison['last']}, the experimental portfolio returned {comparison['live']:.2%}, cash 0%, and the five shadow books returned {closes}. The experimental marks are executable bids in the final 90 seconds."
                )
            else:
                out.append("Shadow comparison " + comparison["status"] + ".")
        account = value.get("account")
        if account:
            out.append(
                f"Moomoo NAV USD {account['nav']}, available cash floor USD {account['settled_cash']}, working broker orders {account['open_orders']} at {account['as_of']}."
            )
        scanner = value.get("scanner")
        if scanner:
            out.append(
                f"Registered scanner decisions in scope: {len(scanner['candidates'])}. {scanner['status'].replace('_', ' ')}."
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


def performance(orders, fills, mark):
    """Average-cost P&L from real fills. Report incomplete benchmark and fee evidence."""
    from decimal import Decimal as D

    order_by_id = {o["broker_id"]: o for o in orders if o.get("broker_id")}
    rows = {}
    pending = 0
    for f in fills:
        o = order_by_id[f["order_id"]]
        key = (
            o.get("signal", {}).get("profile", "native cash decision"),
            o.get("instrument", "unclassified"),
            f["symbol"],
        )
        row = rows.setdefault(
            key,
            dict(
                quantity=D(0),
                basis=D(0),
                realized=D(0),
                fees=D(0),
                spy_units=D(0),
                spy_basis=D(0),
                spy_realized=D(0),
                matched=True,
            ),
        )
        qty, px = D(f["quantity"]), D(f["price"])
        fee = D(f["fee_usd"] or 0)
        pending += int(f["fee_usd"] is None)
        row["fees"] += fee
        ref = o.get("benchmark") or {}
        paired = (
            ref and 0 <= (stamp(f["at"]) - stamp(ref["as_of"])).total_seconds() <= 5
        )
        if not paired:
            row["matched"] = False
        if f["side"] == "buy":
            row["basis"] += qty * px + fee
            row["quantity"] += qty
            if paired:
                row["spy_units"] += qty * px / D(ref["ask"])
                row["spy_basis"] += qty * px
        else:
            part = qty / row["quantity"]
            row["realized"] += qty * px - fee - row["basis"] * part
            if paired:
                row["spy_realized"] += part * (
                    row["spy_units"] * D(ref["bid"]) - row["spy_basis"]
                )
            for field in ("basis", "spy_units", "spy_basis"):
                row[field] *= 1 - part
            row["quantity"] -= qty
    attributed = []
    for (profile, instrument, symbol), r in rows.items():
        bid = (mark or {}).get("bids", {}).get(symbol)
        open_pnl = (
            (D(bid) * r["quantity"] - r["basis"])
            if bid
            else (None if r["quantity"] else D(0))
        )
        spy = (mark or {}).get("benchmark")
        passive = r["spy_realized"] if r["matched"] and not r["quantity"] else None
        if r["quantity"] and r["matched"] and spy:
            passive = (
                r["spy_realized"] + r["spy_units"] * D(spy["bid"]) - r["spy_basis"]
            )
        attributed.append(
            dict(
                profile=profile,
                instrument=instrument,
                symbol=symbol,
                realized_usd=str(r["realized"]),
                unrealized_usd=str(open_pnl) if open_pnl is not None else None,
                fees_usd=str(r["fees"]),
                matched_spy_price_pnl_usd=str(passive) if passive is not None else None,
            )
        )
    return dict(
        attribution=attributed,
        pending_fee_fills=pending,
        realized_usd=str(sum(D(r["realized_usd"]) for r in attributed)),
        unrealized_usd=(
            str(sum(D(r["unrealized_usd"]) for r in attributed))
            if all(r["unrealized_usd"] is not None for r in attributed)
            else None
        ),
        fees_usd=str(sum(D(r["fees_usd"]) for r in attributed)),
    )


def shadow_comparison(state, data):
    """Compare matched session endpoints using the pilot's final 90-second bid marks."""
    from decimal import Decimal as D
    from experiments.phase_vi.shadow.common import NY

    marks = dict(state.get("experimental_close_marks") or {})
    fills = state["accelerated"]["fills"]
    if not fills:
        return dict(status="awaiting first experimental fill")
    first_fill = min(stamp(f["at"]) for f in fills)
    for f in fills:
        t = stamp(f["at"])
        day = str(t.astimezone(NY).date())
        if day in marks and stamp(marks[day]["at"]) < t:
            del marks[day]
    health = data.shadow["collector"]
    if (
        health["status"] != "ok"
        or not health["head_verified"]
        or health.get("stale_as_of")
    ):
        return dict(status="shadow integrity check pending")
    dates = {
        r["body"]["day"]: r["body"]
        for r in data.shadow["trail"]["valuation"]
        if r["body"]["timely"]
    }
    common = sorted(
        d for d in dates.keys() & marks.keys() if stamp(marks[d]["at"]) >= first_fill
    )
    if len(common) < 2:
        return dict(
            status="awaiting two matched session-end observations", observed=len(common)
        )
    a, b = common[0], common[-1]
    live = D(marks[b]["nav"]) / D(marks[a]["nav"]) - 1
    shadow = {
        k: float(D(str(v["nav"])) / D(str(dates[a]["performance"][k]["nav"])) - 1)
        for k, v in dates[b]["performance"].items()
        if D(str(dates[a]["performance"][k]["nav"])) > 0
    }
    return dict(
        status="matched",
        first=a,
        last=b,
        live=float(live),
        shadow=shadow,
        cash=0,
        first_live_at=marks[a]["at"],
        last_live_at=marks[b]["at"],
    )
