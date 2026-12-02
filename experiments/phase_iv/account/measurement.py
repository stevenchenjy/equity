"""Account and consolidated performance from observed USD valuations and explicit flow evidence."""

import itertools
import math
from collections import defaultdict
from datetime import datetime


def instant(value):
    d = datetime.fromisoformat(value)
    if d.tzinfo is None:
        raise ValueError("a timezone-aware observation is required")
    return d


def amount(value):
    v = float(str(value).replace(",", "").replace("$", ""))
    if not math.isfinite(v):
        raise ValueError("non-finite account field")
    return v


def snapshot(
    account, at, nav, cash, positions, quality, *, realized=None, basis_id=None
):
    instant(at)
    nav, cash = amount(nav), amount(cash)
    if nav <= 0:
        raise ValueError("positive marked NAV required for percentage measures")
    vals = [amount(x["value"]) for x in positions]
    if len({x["symbol"] for x in positions}) != len(positions):
        raise ValueError("duplicate instrument")
    if abs(nav - cash - sum(vals)) > 0.0200001:
        raise ValueError("reported NAV fails cash and market-value identity")
    basis = (
        sum(amount(x["basis"]) for x in positions)
        if all(x.get("basis") is not None for x in positions)
        else None
    )
    return {
        "account": account,
        "at": at,
        "nav": nav,
        "cash": cash,
        "gross": sum(abs(x) for x in vals),
        "net": sum(vals),
        "unrealized": sum(vals) - basis if basis is not None else None,
        "realized": realized,
        "basis_id": basis_id,
        "quality": quality,
        "positions": positions,
    }


def covered(start, end, windows):
    left, right = instant(start), instant(end)
    for a, b in sorted((instant(i["start"]), instant(i["end"])) for i in windows):
        if a <= left <= b:
            left = max(left, b)
        if left >= right:
            return True
    return False


def period_mwr(start, end, opening, terminal, flows):
    """Dated investor IRR, expressed as a period return. One sign reversal guarantees uniqueness."""
    if not flows:
        return terminal / opening - 1
    begin = instant(start)
    # Date-only flow records use conventional ACT/365 dates. Exact timestamps use elapsed seconds.
    dated = any(f.get("date_only") for f in flows)

    def elapsed(at):
        val = instant(at)
        return (
            (val.date() - begin.date()).days if dated else (val - begin).total_seconds()
        )

    length = elapsed(end)
    if length <= 0:
        return None
    cash = defaultdict(float, {0: -opening})
    cash[length] += terminal
    for f in flows:
        cash[elapsed(f["at"])] -= f["amount"]
    points = sorted((t / length, v) for t, v in cash.items() if abs(v) > 1e-12)
    signs = [v > 0 for _, v in points]
    if (
        not signs
        or signs[0]
        or not signs[-1]
        or sum(x != y for x, y in itertools.pairwise(signs)) != 1
    ):
        return None

    def npv(z):
        normal = max(-z * t for t, _ in points)
        return sum(v * math.exp(-z * t - normal) for t, v in points)

    lo, hi = -60.0, 60.0
    if npv(lo) < 0 or npv(hi) > 0:
        return None
    for _ in range(130):
        mid = (lo + hi) / 2
        if npv(mid) > 0:
            lo = mid
        else:
            hi = mid
    return math.expm1((lo + hi) / 2)


def measures(a, b, flows):
    total = sum(f["amount"] for f in flows)
    cash = a["nav"]
    growth = 1.0
    valid = True
    groups = defaultdict(list)
    for f in flows:
        groups[instant(f["at"])].append(f)
    for stamp in sorted(groups):
        group = groups[stamp]
        values = {f.get("pre_nav") for f in group}
        pre = next(iter(values)) if len(values) == 1 else None
        net = sum(f["amount"] for f in group)
        if (
            pre is None
            or any(f.get("date_only") for f in group)
            or pre <= 0
            or pre + net <= 0
        ):
            valid = False
            break
        growth *= pre / cash
        cash = pre + net
    twr = growth * b["nav"] / cash - 1 if valid else None
    realized = None
    if (
        a.get("basis_id")
        and a["basis_id"] == b.get("basis_id")
        and a.get("realized") is not None
        and b.get("realized") is not None
    ):
        realized = b["realized"] - a["realized"]
    return {
        "external_flow": total,
        "economic_pnl": b["nav"] - a["nav"] - total,
        "twr": twr,
        "mwr_period": period_mwr(a["at"], b["at"], a["nav"], b["nav"], flows),
        "gross_exposure_end": b["gross"] / b["nav"]
        if b.get("gross") is not None
        else None,
        "net_exposure_end": b["net"] / b["nav"],
        "unrealized_end": b.get("unrealized"),
        "realized_period": realized,
    }


def interval_result(a, b, flows, windows):
    result = {"account": a["account"], "start": a["at"], "end": b["at"]}
    if instant(a["at"]) >= instant(b["at"]):
        raise ValueError("unordered interval")
    if not covered(a["at"], b["at"], windows):
        return {**result, "status": "activity_coverage_missing"}
    active = []
    first, last = instant(a["at"]), instant(b["at"])
    for f in flows:
        t = instant(f["at"])
        if f.get("date_only") and t.date() in (first.date(), last.date()):
            # The ordering relative to an intraday endpoint is unknown. A close captures all dated rows.
            if t.date() == first.date():
                if a["quality"] == "after_close":
                    continue
                return {**result, "status": "flow_endpoint_order_unverified"}
            if t.date() == last.date() and b["quality"] == "after_close":
                active.append(f)
                continue
            return {**result, "status": "flow_endpoint_order_unverified"}
        if first < t <= last:
            active.append(f)
    return {**result, "status": "measured", **measures(a, b, active)}


def combined(a, b, flows, windows, required):
    """Consolidate only aligned snapshots and matched internal transfers; retain external contributions."""
    if set(a) != set(required) or set(b) != set(required):
        return {"status": "missing_account_observations"}
    for frame in [a, b]:
        if len({instant(x["at"]) for x in frame.values()}) != 1:
            return {"status": "valuation_times_differ"}
    first, last = next(iter(a.values()))["at"], next(iter(b.values()))["at"]
    if any(not covered(first, last, windows.get(k, [])) for k in required):
        return {"status": "activity_coverage_missing"}
    claimed = defaultdict(list)
    external = []
    for f in flows:
        if (
            f["account"] in required
            and f.get("date_only")
            and instant(f["at"]).date() in {instant(first).date(), instant(last).date()}
        ):
            return {"status": "flow_endpoint_order_unverified"}
        if not instant(first) < instant(f["at"]) <= instant(last):
            continue
        if f["account"] not in required:
            continue
        if f["kind"] == "interaccount":
            if not f.get("transfer_id"):
                return {"status": "unmatched_transfer"}
            claimed[f["transfer_id"]].append(f)
        elif f["kind"] == "external":
            external.append({**f, "pre_nav": f.get("household_pre_nav")})
        else:
            return {"status": "flow_type_unresolved"}
    for legs in claimed.values():
        if (
            len(legs) != 2
            or legs[0]["account"] == legs[1]["account"]
            or abs(sum(v["amount"] for v in legs)) > 0.005
            or legs[0]["amount"] * legs[1]["amount"] >= 0
        ):
            return {"status": "unmatched_transfer"}

    def add(z):
        return {
            "at": next(iter(z.values()))["at"],
            **{k: sum(v[k] for v in z.values()) for k in ["nav", "net"]},
            "gross": sum(v["gross"] for v in z.values())
            if all(v.get("gross") is not None for v in z.values())
            else None,
            "unrealized": sum(v["unrealized"] for v in z.values())
            if all(v.get("unrealized") is not None for v in z.values())
            else None,
        }

    if any(
        f.get("date_only")
        and instant(f["at"]).date() in {instant(first).date(), instant(last).date()}
        for f in external
    ):
        return {"status": "flow_endpoint_order_unverified"}
    result = measures(add(a), add(b), external)
    if all(
        a[k].get("basis_id")
        and a[k]["basis_id"] == b[k].get("basis_id")
        and a[k].get("realized") is not None
        and b[k].get("realized") is not None
        for k in required
    ):
        result["realized_period"] = sum(
            b[k]["realized"] - a[k]["realized"] for k in required
        )
    return {"status": "measured", "matched_transfers": len(claimed), **result}
