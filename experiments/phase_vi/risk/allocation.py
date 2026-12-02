"""Pure funded allocation functions used by research portfolios and deterministic replays."""

from collections import Counter, defaultdict
import json
from math import isfinite, sqrt
from pathlib import Path
from numbers import Real

RULES = json.loads(Path(__file__).with_name("protocol.json").read_text())
PROFILES = {p["id"]: p for p in RULES["profiles"]}


def finite(value):
    return isinstance(value, Real) and not isinstance(value, bool) and isfinite(value)


def adaptive_scale(drawdown, realized_vol, profile):
    """Drawdown is a positive peak-to-current loss; vol is an annualized fraction."""
    if (
        not finite(drawdown)
        or not 0 <= drawdown <= 1
        or not finite(realized_vol)
        or realized_vol < 0
    ):
        return None
    policy = RULES["adaptive"]
    depth = drawdown / profile["drawdown_threshold"]
    tier = sum(depth >= threshold for threshold in policy["drawdown_ratios"])
    vol_factor = policy["volatility_target"] / realized_vol if realized_vol else 1.0
    return min(1.0, vol_factor, policy["multipliers"][tier])


def shadow_targets(portfolio, candidates, *, drawdown, realized_vol, nav):
    """Weights are positive funded security fractions; signed underlying direction is separate."""
    spec = RULES["shadow"][portfolio]
    profile = PROFILES[spec["profile"]]
    factor = adaptive_scale(drawdown, realized_vol, profile)
    bad_risk = factor is None or not finite(nav) or nav <= 0
    decisions = []
    good = defaultdict(list)
    count = Counter((v.get("engine"), v.get("symbol")) for v in candidates)
    for row in candidates:
        eng = row.get("engine")
        s = row.get("symbol")
        kind = row.get("kind")
        multiple = row.get("exposure_multiple", 1.0 if kind == "ordinary" else None)
        cap = row.get("max_weight", None if eng == "B" else 1.0)
        why = None
        if bad_risk:
            why = "missing_portfolio_risk_inputs"
        elif not row.get("opportunity_id") or not s or eng not in spec["budgets"]:
            why = "missing_opportunity_identity"
        elif row.get("eligible") is not True:
            why = "opportunity_ineligible"
        elif not spec["budgets"][eng]:
            why = "engine_outside_this_portfolio"
        elif (
            s in {"TQQQ", "SQQQ", "SH"}
            and (kind, multiple)
            != {
                "TQQQ": ("leveraged_etf", 3.0),
                "SQQQ": ("inverse_etf", -3.0),
                "SH": ("inverse_etf", -1.0),
            }[s]
        ):
            why = "known_fund_terms_inconsistent"
        elif kind not in spec["allowed"]:
            why = "instrument_not_fundable_under_profile"
        elif (
            not finite(multiple)
            or multiple == 0
            or (kind == "ordinary" and multiple != 1)
            or (kind == "inverse_etf" and multiple >= 0)
            or (kind == "leveraged_etf" and multiple <= 1)
        ):
            why = "missing_or_inconsistent_economic_multiple"
        elif not finite(cap) or not 0 <= cap <= 1:
            why = "missing_or_invalid_source_size_cap"
        elif count[(eng, s)] > 1:
            why = "conflicting_candidates_same_engine_symbol"
        rec = {
            "opportunity_id": row.get("opportunity_id"),
            "symbol": s,
            "engine": eng,
            "weight": 0.0,
            "reason": why or "funded",
        }
        decisions.append(rec)
        if not why:
            good[eng].append((rec, multiple, cap))
    gross = 0.0
    for eng, items in good.items():
        equal = spec["budgets"][eng] * factor / len(items)
        for rec, multiple, cap in items:
            rec["weight"] = min(equal, cap)
            gross += abs(multiple) * rec["weight"]
    scaler = min(1, profile["effective_leverage"] / gross) if gross else 1.0
    weights = defaultdict(float)
    for rec in decisions:
        rec["weight"] *= scaler
        if rec["weight"] > 0:
            weights[rec["symbol"]] += rec["weight"]
    total = sum(weights.values())
    return {
        "profile": spec["profile"],
        "weights": dict(sorted(weights.items())),
        "decisions": decisions,
        "reserve_weight": max(0.0, 1 - total),
        "minimum_reserve": spec["reserve"],
        "risk_scale": factor,
        "effective_gross_target": gross * scaler,
        "leverage_ceiling": profile["effective_leverage"],
        "drawdown_threshold": profile["drawdown_threshold"],
        "cash_policy": "fully_paid_settled_cash",
        "margin_allowed": False,
        "borrowing_allowed": False,
        "status": "deferred" if bad_risk else ("allocated" if total else "no_action"),
    }


def weighted_risk(weights, cov):
    n = len(weights)
    if len(cov) != n or any(len(row) != n for row in cov):
        raise ValueError("Covariance dimensions differ")
    if any(
        not finite(cov[i][j]) or abs(cov[i][j] - cov[j][i]) > 1e-10
        for i in range(n)
        for j in range(n)
    ):
        raise ValueError("Covariance contains missing values or is asymmetric")
    if any(not finite(w) for w in weights):
        raise ValueError("Missing position weight")
    lower = [[0.0] * n for _ in range(n)]
    for i in range(n):
        for j in range(i + 1):
            residual = cov[i][j] - sum(lower[i][k] * lower[j][k] for k in range(j))
            if i == j:
                if residual < -1e-10:
                    raise ValueError("Covariance is not positive semidefinite")
                lower[i][j] = sqrt(max(0.0, residual))
            elif lower[j][j] > 1e-12:
                lower[i][j] = residual / lower[j][j]
            elif abs(residual) > 1e-10:
                raise ValueError("Inconsistent zero-variance covariance")
    marginal = [sum(row[j] * weights[j] for j in range(n)) for row in cov]
    contribution = [v * w for v, w in zip(marginal, weights)]
    var = sum(contribution)
    if var < -1e-12:
        raise ValueError("Negative variance")
    return max(var, 0.0), contribution


def _balanced_risk(cov):
    """Coordinate descent for equal positive variance contributions, with bounded convergence."""
    n = len(cov)
    if any(cov[j][j] <= 0 for j in range(n)):
        raise ValueError("Positive diagonal is required")
    scale = sum(cov[j][j] for j in range(n)) / n
    cov = [[v / scale for v in row] for row in cov]
    x = [1.0] * n
    for _ in range(1000):
        for j in range(n):
            cross = sum(cov[j][k] * x[k] for k in range(n) if k != j)
            x[j] = 2 / (cross + sqrt(cross**2 + 4 * cov[j][j]))
        _, contributions = weighted_risk(x, cov)
        if max(abs(z - 1.0) for z in contributions) < 1e-8:
            return x
    raise ValueError("Risk contribution calculation did not converge")


def allocate(method, items, *, budget=1.0, covariance=None, engine_budgets=None):
    """Independent sizing comparisons. Return a funded weight per unique opportunity symbol."""
    if not finite(budget) or not 0 <= budget <= 1:
        raise ValueError("Invalid funded budget")
    valid = [v for v in items if v.get("eligible") is True]
    if not valid:
        return {}
    names = [v["symbol"] for v in valid]
    if len(set(names)) != len(names):
        raise ValueError("Duplicate opportunity symbol")
    if method == "fixed_engine":
        if (
            engine_budgets is None
            or any(not finite(v) or v < 0 for v in engine_budgets.values())
            or sum(engine_budgets.values()) > 1 + 1e-10
        ):
            raise ValueError("Invalid engine budgets")
        counts = Counter(v["engine"] for v in valid)
        return {
            v["symbol"]: budget
            * engine_budgets.get(v["engine"], 0)
            / counts[v["engine"]]
            for v in valid
        }
    if method == "equal":
        scores = [1.0] * len(names)
    elif method == "evidence":
        scores = [v.get("reliability") for v in valid]
        if any(not finite(x) or not 0 <= x <= 1 for x in scores):
            raise ValueError("Missing evidence reliability")
    elif method == "expected_net":
        scores = []
        for v in valid:
            if (
                any(
                    not finite(v.get(k))
                    for k in ("expected_return", "uncertainty", "round_trip_cost")
                )
                or min(v["uncertainty"], v["round_trip_cost"]) < 0
            ):
                raise ValueError("Missing scenario or cost")
            scores.append(
                max(0.0, v["expected_return"] - v["uncertainty"] - v["round_trip_cost"])
            )
    elif method in ("inverse_vol", "risk_contribution"):
        if covariance is None:
            raise ValueError("Missing covariance")
        if len(covariance) == len(items) and len(items) != len(valid):
            idx = [j for j, v in enumerate(items) if v.get("eligible") is True]
            covariance = [[covariance[i][j] for j in idx] for i in idx]
        weighted_risk([1.0] * len(names), covariance)
        if any(covariance[j][j] <= 0 for j in range(len(names))):
            raise ValueError("Positive variance required")
        scores = (
            [1 / sqrt(covariance[j][j]) for j in range(len(names))]
            if method == "inverse_vol"
            else _balanced_risk(covariance)
        )
    else:
        raise ValueError("Unsupported sizing method")
    total = sum(scores)
    return {s: budget * v / total if total else 0.0 for s, v in zip(names, scores)}


def reallocation(
    edge_new, edge_old, *, uncertainty, cost, variance_before, variance_after, liquid
):
    """Comparable horizon expected returns and variances; a unit risk-aversion charge is illustrative."""
    vals = (edge_new, edge_old, uncertainty, cost, variance_before, variance_after)
    if (
        not all(finite(v) for v in vals)
        or min(uncertainty, cost, variance_before, variance_after) < 0
        or liquid is not True
    ):
        return {"decision": "defer", "incremental_utility": None}
    utility = (
        edge_new
        - edge_old
        - uncertainty
        - cost
        - 0.5 * (variance_after - variance_before)
    )
    return {
        "decision": "replace" if utility > 0 else "retain",
        "incremental_utility": utility,
    }
