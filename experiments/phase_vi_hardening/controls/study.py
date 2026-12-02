"""Descriptive D/C matched-opportunity controls. No collector, broker or write connection."""

import argparse
import math
from collections import Counter
from datetime import UTC, date, datetime
from pathlib import Path
from statistics import mean

from experiments.phase_vi.execution import simulator
from experiments.phase_vi.shadow.common import (
    POLICY,
    clock,
    close,
    digest,
    last_due,
    next_session,
    stamp,
)

from .outputs import deliver
from .source import (
    REGISTRATION_COMMIT,
    RULE_SHA,
    SPEC,
    SYMBOLS,
    common_opportunity,
    read_prefix,
)

CAPITAL = SPEC["capital_usd"]
TARGET = CAPITAL * SPEC["requested_qqq_delta_nav"]
RATES = dict(
    cash_rate=POLICY["cash_rate_annual"],
    debit_spread=POLICY["financing_rate_annual"] - POLICY["cash_rate_annual"],
)
HORIZONS = (1, 5, 20)


def tick(state, day, packet):
    m = packet["market"]
    return simulator.advance(
        state,
        at=close(day).isoformat(),
        quotes=m["quotes"],
        actions=m["actions"],
        rates=RATES,
    )


def order(state, symbol, units, op, precision, h, side, p, eligible):
    identity = digest(
        [SPEC["control_version"], op["version_id"], precision, h, symbol, side]
    )
    if not units:
        return state, identity
    req = dict(
        id=identity,
        decision_id=digest(["matched-control-decision", identity]),
        opportunity_id=op["opportunity_id"],
        version_id=op["version_id"],
        created_at=p["wall"],
        information_cutoff=op["information_cutoff"] if side == "open" else p["wall"],
        eligible_at=close(eligible).isoformat(),
        expires_at=close(eligible).isoformat(),
        type="market",
        tif="DAY",
        partial=True,
        legs=[dict(symbol=symbol, quantity=units)],
    )
    return simulator.submit(state, req, quotes=p["market"]["quotes"]), identity


def arm(path, op, precision, symbol, h):
    """One independent funded lot; route size is fixed before observing the eligible close."""
    d, p = path[0]
    unit = SPEC["controls"][precision]
    mult = 3 if symbol == "TQQQ" else 1
    signal_mark = p["market"]["quotes"][symbol]["mark"]
    units = math.floor(TARGET / (mult * signal_mark) / unit) * unit
    state = simulator.initial_state(
        CAPITAL, margin=False, fractional=unit < 1, max_leverage=1.0
    )
    state = tick(state, d, p)
    state, opening = order(
        state, symbol, units, op, precision, h, "open", p, path[1][0]
    )
    state = tick(state, *path[1])
    entry_units = state["positions"].get(symbol, 0.0)
    entry_exposure = mult * entry_units * path[1][1]["market"]["quotes"][symbol]["mark"]
    for day, mark in path[2:-1]:
        state = tick(state, day, mark)
    held = state["positions"].get(symbol, 0.0)
    state, ending = order(
        state, symbol, -held, op, precision, h, "exit", path[-2][1], path[-1][0]
    )
    state = tick(state, *path[-1])

    def disposition(oid, empty):
        rec = state["orders"].get(oid)
        if rec is None:
            return dict(status=empty, filled_units=0.0, fills=[])
        fills = [f for f in state["fills"] if f["order_id"] == oid]
        request = rec["request"]
        return dict(
            order_id=oid,
            decision_id=request["decision_id"],
            opportunity_id=request["opportunity_id"],
            version_id=request["version_id"],
            created_at=request["created_at"],
            eligible_at=request["eligible_at"],
            status=rec["status"],
            reason=rec.get("reason"),
            filled_units=sum(f["quantity"] for f in fills),
            fills=fills,
        )

    final = state["metrics"]["nav"]
    return dict(
        symbol=symbol,
        signal_units=units,
        signal_delta_usd=mult * units * signal_mark,
        entry_delta_usd=entry_exposure,
        entry=disposition(opening, "zero_lot"),
        exit=disposition(ending, "no_held_units"),
        residual_units=state["positions"].get(symbol, 0.0),
        terminal_nav=final,
        net_return=final / CAPITAL - 1,
        cost_usd={
            k: state["totals"][k]
            for k in (
                "fees",
                "spread_cost",
                "slippage",
                "cash_interest",
                "financing",
                "borrow",
            )
        },
    )


def attribute(days):
    previous = {b: CAPITAL for b in ("C", "D")}
    linked = {}
    contributions = []
    prior_index = 0
    for day, p in sorted(days.items()):
        v = p["valuation"]
        idx = v["session_number"]
        if idx > POLICY["primary_at"]:
            break
        if v["anchor"]:
            previous = {b: v["performance"][b]["nav"] for b in previous}
            continue
        if idx != prior_index + 1 or any(previous[b] <= 0 for b in previous):
            return dict(
                status="incomplete_parent_path", daily=contributions, cumulative=None
            )
        perf = v["performance"]
        vals = v["sleeve_dollars"]
        if set(vals["C"]) != set(vals["D"]):
            raise ValueError("C/D funded sleeves disagree")
        dollars = {s: vals["D"][s] - vals["C"][s] for s in vals["C"]}
        fractions = {
            s: vals["D"][s] / previous["D"] - vals["C"][s] / previous["C"]
            for s in dollars
        }
        # Scale each leg by its own actual prior wealth. Dollar differences then telescope exactly.
        for s in dollars:
            linked[s] = linked.get(s, 0.0) + dollars[s] / CAPITAL
        r = perf["D"]["daily"] - perf["C"]["daily"]
        if not math.isclose(sum(fractions.values()), r, abs_tol=1e-9):
            raise ValueError("Daily funded D/C attribution fails reconciliation")
        cumulative = (perf["D"]["nav"] - perf["C"]["nav"]) / CAPITAL
        if not math.isclose(sum(linked.values()), cumulative, abs_tol=1e-9):
            raise ValueError("Linked D/C wealth difference fails reconciliation")
        contributions.append(
            dict(
                day=str(day),
                timely=v["timely"],
                daily_net_difference=r,
                component_return_differences=fractions,
                component_dollar_differences=dollars,
                cumulative_net_difference=cumulative,
            )
        )
        previous = {b: perf[b]["nav"] for b in previous}
        prior_index = idx
    return dict(
        status="observed" if contributions else "no_completed_sessions",
        daily=contributions,
        cumulative=dict(components=linked, net_difference=sum(linked.values()))
        if contributions
        else None,
    )


def pair_for(day, p, days, op, h, as_of):
    row = dict(
        signal=str(day),
        opportunity_id=op["opportunity_id"],
        version=op["version_id"],
        source_packet_sha256=p["input_hash"],
        information_cutoff=op["information_cutoff"],
        horizon=h,
        source_assessments={
            b: p["assessments"][(b, op["version_id"])]["decision_id"]
            for b in ("C", "D")
        },
    )
    if p["valuation"]["session_number"] + h + 1 > POLICY["primary_at"]:
        return dict(row, status="outside_parent_window")
    path = [day]
    try:
        for _ in range(h + 1):
            path.append(next_session(path[-1]))
    except ValueError:
        return dict(row, status="calendar_unavailable")
    row.update(entry_session=str(path[1]), exit_session=str(path[-1]))
    missing = []
    for d in path:
        item = days.get(d)
        if item and (not item["timely"] or item["market"] is None):
            missing.append(str(d))
        elif not item and clock(d, 18) <= as_of:
            missing.append(str(d))
    if missing:
        return dict(row, status="coverage_gap", gap_sessions=missing)
    if any(d not in days for d in path):
        return dict(row, status="pending")
    frames = [(d, days[d]) for d in path]
    row["market_sources"] = [
        dict(
            day=str(d),
            input_sha256=m["input_hash"],
            market_sha256=m["market"]["receipts"],
        )
        for d, m in frames
    ]
    pairs = {}
    for precision in SPEC["controls"]:
        a, b = [arm(frames, op, precision, s, h) for s in SYMBOLS]
        pairs[precision] = dict(
            ordinary=a,
            geared=b,
            geared_minus_ordinary=b["net_return"] - a["net_return"],
            signal_delta_difference_usd=b["signal_delta_usd"] - a["signal_delta_usd"],
            entry_delta_difference_usd=b["entry_delta_usd"] - a["entry_delta_usd"],
        )
    return dict(row, status="observed", pairs=pairs)


def signal_date_coverage(as_of, days, inception):
    d = date.fromisoformat(POLICY["anchor"])
    missing = []
    expected = 0
    try:
        due = last_due(as_of)
        for _ in range(POLICY["primary_at"] + 1):
            if d > due:
                break
            if close(d) > max(stamp(SPEC["registered_utc"]), stamp(inception)):
                expected += 1
                if d not in days:
                    missing.append(str(d))
            if d == due:
                break
            d = next_session(d)
        status = (
            "complete_through_due_close" if not missing else "missing_due_source_closes"
        )
    except ValueError:
        status = "calendar_extension_required"
    return dict(
        status=status,
        expected_due_source_closes=expected,
        missing_due_source_closes=missing,
    )


def analyze(db, as_of):
    as_of = stamp(as_of)
    reg, prefix, days = read_prefix(db, as_of)
    if reg["mode"] == "prospective" and as_of > datetime.now(UTC):
        raise ValueError("Future as-of on a prospective ledger")
    eligibility = Counter()
    rows = []
    for day, p in sorted(days.items()):
        status, op = common_opportunity(day, p, reg["registered_at"])
        eligibility[status] += 1
        if op:
            rows.extend(pair_for(day, p, days, op, h, as_of) for h in HORIZONS)
    summary = []
    for h in HORIZONS:
        study = [r for r in rows if r["horizon"] == h]
        counts = dict(Counter(x["status"] for x in study))
        means = {}
        for control in SPEC["controls"]:
            match = [x["pairs"][control] for x in study if x["status"] == "observed"]
            means[control] = dict(
                completed=len(match),
                mean_difference=mean(x["geared_minus_ordinary"] for x in match)
                if match
                else None,
                both_entries_received_units=sum(
                    x["ordinary"]["entry"]["filled_units"] > 0
                    and x["geared"]["entry"]["filled_units"] > 0
                    for x in match
                ),
                both_fully_exited=sum(
                    x["ordinary"]["exit"]["status"] == "filled"
                    and x["geared"]["exit"]["status"] == "filled"
                    for x in match
                ),
            )
        summary.append(dict(horizon=h, status_counts=counts, controls=means))
    return dict(
        version=SPEC["control_version"],
        registration_sha256=RULE_SHA,
        registration_commit=REGISTRATION_COMMIT,
        registered_at=SPEC["registered_utc"],
        source_mode=reg["mode"],
        source_registered_at=reg["registered_at"],
        cutoff=as_of.isoformat(),
        source_prefix=prefix,
        decision_date_coverage=signal_date_coverage(as_of, days, reg["registered_at"]),
        signal_date_status=dict(eligibility),
        funded_d_minus_c_attribution=attribute(days),
        paired_summaries=summary,
        pairs=rows,
    )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--db", type=Path, required=True)
    p.add_argument("--as-of", required=True)
    p.add_argument("--output-dir", type=Path)
    p.add_argument(
        "--aggregate",
        action="store_true",
        help="export counts and coverage only, with no returns or decision lineage",
    )
    args = p.parse_args()
    report = analyze(args.db, args.as_of)
    deliver(report, args.db, args.output_dir, args.aggregate)


if __name__ == "__main__":
    main()
