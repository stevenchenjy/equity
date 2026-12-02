"""Subsequent QQQ thesis checks using existing completed, split-adjusted grouped bars."""

from datetime import date, datetime, UTC
import hashlib
import json
from math import isfinite
from statistics import fmean

from experiments.phase_vi.shadow.common import close, previous_session
from ..research.prices import completed
from .case_notes import SOURCES

REFERENCE_SESSION = date(2026, 12, 2)
COHORT = tuple(SOURCES["dec2_breadth"]["raw_quote_digests"])


def price(value):
    return type(value) in (int, float) and isfinite(value) and value > 0


def evaluate(series, cohort):
    if any(
        len(series.get(sym, ())) != 21 or not all(price(v) for v in series[sym])
        for sym in ("QQQ", "SPY")
    ):
        return None
    votes = [
        series[sym]
        for sym in cohort
        if len(series.get(sym, ())) == 21 and all(price(v) for v in series[sym])
    ]
    above = sum(x[-1] > fmean(x[-20:]) for x in votes)
    missing = len(cohort) - len(votes)
    # A missing name cannot be assumed to support or negate either thesis.
    majority = above > len(cohort) / 2
    if not majority and above + missing > len(cohort) / 2:
        return None
    q, spy = series["QQQ"], series["SPY"]
    relative = [100 * (q[-1] / q[i] - spy[-1] / spy[i]) for i in (-6, 0)]
    reference = fmean(q[-20:])
    bearish = q[-1] < reference and not majority
    swing = (
        "confirmed"
        if majority and min(relative) > 0
        else "weakened"
        if bearish
        else "mixed"
    )
    return {
        "eligible_names": len(votes),
        "above": above,
        "cohort": len(cohort),
        "excess_5d_pp": relative[0],
        "excess_20d_pp": relative[1],
        "distance_20d_pct": 100 * (q[-1] / reference - 1),
        "market_swing": swing,
        "tactical_directional_short": "confirmed" if bearish else "unconfirmed",
    }


def grouped_view(runtime, cutoff, *, cohort=COHORT):
    from ..research.live_source import read_file

    day = completed(cutoff)
    if day <= REFERENCE_SESSION:
        return None
    days = [day]
    for _ in range(20):
        days.append(previous_session(days[-1]))
    series = {s: [] for s in (*cohort, "QQQ", "SPY")}
    directory = runtime / "03_source_data/equity_research/market_discovery.local"
    latest = close(day)
    # Check the newest session first so a stale source does no historical work.
    for d in days:
        path = directory / f"grouped-{d}.local.json"
        try:
            raw = read_file(path, cutoff)
            if not raw:
                return None
            at = datetime.fromtimestamp(path.stat().st_mtime, UTC)
            if at > cutoff or at < close(d):
                return None
            wrapper = json.loads(raw)
            data = wrapper["payload"]
            if (
                data.get("complete") is not True
                or data.get("adjusted") is not True
                or data.get("session") != str(d)
                or not isinstance(data.get("rows"), dict)
            ):
                return None
            material = json.dumps(
                data, sort_keys=True, separators=(",", ":"), allow_nan=False
            ).encode()
            if hashlib.sha256(material).hexdigest() != wrapper["sha256"]:
                return None
            for s in series:
                series[s].append((data["rows"].get(s) or {}).get("c"))
            latest = max(latest, at)
        except (ValueError, TypeError, KeyError, OSError, AttributeError):
            return None
    view = evaluate({s: values[::-1] for s, values in series.items()}, cohort)
    if not view:
        return None
    return {**view, "session": str(day), "available_at": latest.isoformat()}


def apply_trigger(row, view, cutoff):
    """Measure each close while issuing thesis revisions only on a threshold transition."""
    from experiments.phase_vi.shadow.common import digest, stamp

    family = row["case_family"]
    if (
        row["symbol"] != "QQQ"
        or family not in {"market_swing", "tactical_directional_short"}
        or not view
    ):
        return
    if (
        stamp(view["available_at"]) > cutoff
        or view["session"] != str(completed(cutoff))
        or view["session"] <= str(REFERENCE_SESSION)
    ):
        return
    stage = view[family]
    baseline = {"market_swing": "mixed", "tactical_directional_short": "unconfirmed"}[
        family
    ]
    evidence = (
        f"At the {view['session']} close, QQQ outperformed SPY by {view['excess_5d_pp']:+.2f} percentage points over five sessions and {view['excess_20d_pp']:+.2f} over twenty. "
        f"QQQ stood {view['distance_20d_pct']:+.2f}% relative to its twenty-session mean. {view['above']} of {view['eligible_names']} usable names in the fixed {view['cohort']}-security roster were above their own average."
    )
    row["evidence"] = [evidence, *row["evidence"]]
    row["latest_index_check"] = dict(view)
    row["summary"] = (
        f"The {family.replace('_', ' ')} review condition was {stage} at the {view['session']} close. The original entry, financing and risk requirements still apply."
    )
    row["trigger"] = (
        "Recalculate relative returns and constituent breadth at the next completed close, or revisit on a signed bounded instruction."
    )
    row["as_of_utc"] = view["available_at"]
    if stage != baseline:
        row["evidence_key"] = digest([row["evidence_key"], "index threshold", stage])
