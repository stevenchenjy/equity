"""Economic exposures, historical risk, drawdown and carry for a marked, mixed-instrument book."""

from collections import defaultdict
from datetime import datetime, timedelta, time
from zoneinfo import ZoneInfo
from math import ceil, floor, sqrt
from statistics import mean
from .allocation import finite


def quantile(values, p):
    values = sorted(values)
    u = (len(values) - 1) * p
    return values[floor(u)] * (1 - (u % 1)) + values[ceil(u)] * (u % 1)


def tails(returns, confidence=0.95):
    """Historical loss quantile and average worst 5% with fractional boundary observation."""
    if not returns:
        return {"var": None, "cvar": None}
    losses = sorted((-v for v in returns), reverse=True)
    n = round((1 - confidence) * len(losses), 12)
    count = floor(n)
    remainder = n - count
    es = (sum(losses[:count]) + (remainder * losses[count] if remainder else 0)) / n
    return {"var": quantile(losses, confidence), "cvar": es}


def drawdowns(nav_history):
    vals = list(nav_history)
    if (
        not vals
        or not finite(vals[0])
        or vals[0] <= 0
        or any(not finite(x) for x in vals)
    ):
        raise ValueError("NAV path requires valid observations")
    peak = vals[0]
    pk = 0
    deepest = 0.0
    max_len = 0
    trough = 0
    low_peak = 0
    recovery = None
    for i, value in enumerate(vals):
        if value >= peak:
            max_len = max(max_len, i - pk if i > pk + 1 else 0)
            if recovery is None and deepest > 0 and value >= vals[low_peak]:
                recovery = i
            peak = value
            pk = i
        else:
            dd = 1 - value / peak
            if dd > deepest:
                deepest = dd
                trough = i
                low_peak = pk
                recovery = None
    max_len = max(max_len, len(vals) - 1 - pk)
    return {
        "drawdown": max(0.0, 1 - vals[-1] / peak),
        "max_drawdown": deepest,
        "peak_index": low_peak,
        "trough_index": trough,
        "recovery_index": recovery,
        "worst_peak_to_recovery_sessions": None
        if recovery is None
        else recovery - low_peak,
        "ongoing_drawdown_sessions": len(vals) - 1 - pk,
        "longest_underwater_or_recovery_sessions": max_len,
    }


def market_risk(
    exposures, history, benchmark="SPY", *, cutoff=None, min_observations=63
):
    """Signed delta / NAV by underlying. History is date→{symbol: total return} or like-indexed DataFrame."""
    if min_observations < 2 or any(not finite(w) for w in exposures.values()):
        raise ValueError("Invalid market risk inputs")
    weights = {s: w for s, w in exposures.items() if abs(w) > 1e-15}
    empty = dict(
        beta=None,
        beta_components={},
        variance_contributions={},
        portfolio_volatility=None,
        var=None,
        cvar=None,
    )
    if not weights:
        return dict(
            status="cash_only",
            observations=0,
            beta=0.0,
            beta_components={},
            variance_contributions={},
            portfolio_volatility=0.0,
            var=0.0,
            cvar=0.0,
        )
    if history is None:
        return dict(status="missing_history", observations=0, **empty)
    data = history.to_dict(orient="index") if hasattr(history, "to_dict") else history
    last_day = str(cutoff)[:10] if cutoff is not None else None
    if cutoff is not None and len(str(cutoff)) > 10:
        from ..execution.calendar_clock import EARLY

        dt = datetime.fromisoformat(str(cutoff).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            raise ValueError("Intraday market cutoff must specify a timezone")
        ny = dt.astimezone(ZoneInfo("America/New_York"))
        last_day = ny.date().isoformat()
        closing = time(13 if last_day in EARLY else 16)
        if ny.time() < closing:
            last_day = (ny.date() - timedelta(days=1)).isoformat()
    dates = [k for k in sorted(data) if last_day is None or str(k)[:10] <= last_day][
        -252:
    ]
    keys = sorted(set(weights) | {benchmark})
    if len(dates) < min_observations or any(
        not finite(data[k].get(s)) for k in dates for s in keys
    ):
        return dict(
            status="insufficient_synchronous_history", observations=len(dates), **empty
        )
    returns = {s: [data[d][s] for d in dates] for s in keys}
    means = {s: mean(values) for s, values in returns.items()}
    market = returns[benchmark]
    m = means[benchmark]
    norm = sum((x - m) ** 2 for x in market)
    path = [sum(w * data[d][s] for s, w in weights.items()) for d in dates]
    pmean = mean(path)
    var = sum((v - pmean) ** 2 for v in path) / (len(path) - 1)
    betas = (
        {
            s: w
            * sum((a - means[s]) * (b - m) for a, b in zip(returns[s], market))
            / norm
            for s, w in weights.items()
        }
        if norm > 0
        else {}
    )
    cov = {
        s: w
        * sum((a - means[s]) * (b - pmean) for a, b in zip(returns[s], path))
        / (len(path) - 1)
        for s, w in weights.items()
    }
    return dict(
        status="observed" if norm else "constant_benchmark",
        observations=len(path),
        first=str(dates[0])[:10],
        last=str(dates[-1])[:10],
        beta=sum(betas.values()) if betas else None,
        beta_components=betas,
        variance_contributions={k: v / var for k, v in cov.items()} if var else {},
        portfolio_volatility=sqrt(var * 252),
        **tails(path),
    )


def portfolio_risk(
    state,
    *,
    history=None,
    nav_history=None,
    sector_map=None,
    financing_rate=None,
    borrow_rates=None,
    cutoff=None,
):
    """Use the simulator's canonical measurements. Optional histories add independently measured risks."""
    metrics = state.get("metrics") or {}
    if not metrics:
        from ..execution.simulator import metrics as measure

        metrics = measure(state)
    nav = metrics["nav"]
    positives = nav > 0 and finite(nav)
    under = defaultdict(float)
    funded = {}
    sectors = defaultdict(float)
    shorts = {}
    missing = []
    greeks = {}
    for symbol, qty in state["positions"].items():
        if not qty:
            continue
        instr = state["instruments"].get(symbol, {})
        q = state["quotes"].get(symbol, {})
        if not all(
            finite(x)
            for x in [
                qty,
                q.get("mark"),
                q.get("spot"),
                q.get("delta"),
                instr.get("multiplier", 1),
            ]
        ):
            missing.append(symbol)
            continue
        mult = instr.get("multiplier", 1)
        name = instr.get("underlying") or symbol
        if instr.get("kind") in ("call", "put"):
            if any(not finite(q.get(k)) for k in ("gamma", "theta", "vega")):
                missing.append(symbol)
                continue
            g = greeks.setdefault(
                name,
                {
                    "delta_units": 0.0,
                    "gamma_per_point_squared": 0.0,
                    "vega_per_vol_point": 0.0,
                    "theta_per_day": 0.0,
                },
            )
            for field, label in [
                ("delta", "delta_units"),
                ("gamma", "gamma_per_point_squared"),
                ("vega", "vega_per_vol_point"),
                ("theta", "theta_per_day"),
            ]:
                g[label] += qty * mult * q[field]
        elif qty < 0:
            shorts[symbol] = -qty * q["mark"] * mult
        if not positives:
            continue
        funded[symbol] = qty * q["mark"] * mult / nav
        exposure = qty * mult * q["spot"] * q["delta"] / nav
        under[name] += exposure
        sectors[(sector_map or {}).get(name, "unclassified")] += exposure
    econ = (
        market_risk(
            under,
            history,
            cutoff=cutoff
            or state.get("last_at")
            or state.get("asof")
            or state.get("at"),
        )
        if positives and not missing
        else {"status": "missing_exposure", "beta": None, "var": None, "cvar": None}
    )
    if econ.get("status") == "cash_only" and any(state["positions"].values()):
        econ = {**econ, "status": "zero_net_linear_exposure"}
    econ["risk_basis"] = "current_underlying_delta_linear"
    debt = max(0.0, float(metrics["short_collateral"]) - float(metrics["cash"]))
    if financing_rate is None:
        rates = state.get("rates", {})
        if finite(rates.get("cash_rate")) and finite(rates.get("debit_spread")):
            financing_rate = rates["cash_rate"] + rates["debit_spread"]
    fin = (
        0.0
        if not debt
        else debt * financing_rate
        if finite(financing_rate) and financing_rate >= 0
        else None
    )
    br = (
        borrow_rates
        if borrow_rates is not None
        else {s: q.get("borrow_rate") for s, q in state["quotes"].items()}
    )
    borrow = (
        sum(a * br[s] for s, a in shorts.items())
        if all(finite(br.get(s)) and br[s] >= 0 for s in shorts)
        else None
    )
    path = list(nav_history) if nav_history is not None else []
    path_stats = drawdowns(path) if path else {}
    rets = [b / a - 1 for a, b in zip(path, path[1:]) if a > 0]
    historical = tails(rets) if len(rets) >= 63 else {"var": None, "cvar": None}
    return {
        "status": "marked" if positives and not missing else "incomplete_or_impaired",
        "missing_positions": missing,
        "metrics": metrics,
        "economic_exposure_by_underlying": dict(under),
        "funded_weight_by_symbol": funded,
        "signed_sector_exposure": dict(sectors),
        "option_greeks_by_underlying": greeks,
        "funded_hhi": sum(v * v for v in funded.values())
        if positives and not missing
        else None,
        "absolute_economic_exposure_after_underlying_netting": sum(
            abs(v) for v in under.values()
        )
        if positives and not missing
        else None,
        "estimated_annual_debit_interest": fin,
        "estimated_annual_stock_loan": borrow,
        "market_risk": econ,
        "drawdown_history": path_stats,
        "historical_nav_tail": historical,
    }
