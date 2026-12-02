"""Fixed allocation definitions. All estimates stop at the formation close."""

import numpy as np
import pandas as pd
from scipy.optimize import minimize

METHODS = [
    "equal",
    "confidence",
    "expected",
    "inverse_vol",
    "minimum_variance",
    "risk_contribution",
    "quarter_kelly",
    "uncertain_kelly",
    "cash_reserve",
    "hurdle",
    "conditional_hedge",
    "cash",
    "spy",
]


def normalize(x):
    x = np.asarray(x, float)
    return x / x.sum() if x.sum() > 0 else np.zeros_like(x)


def optimize(mu, cov, cap=1.0, full=False):
    n = len(mu)
    # Smooth concave economic objective on the long-only simplex. Rescale the
    # Jacobian with the objective for well-conditioned small daily covariance.
    scale = 1 / max(np.max(np.diag(cov)), 1e-9)
    result = minimize(
        lambda w: scale * (0.5 * w @ cov @ w - mu @ w),
        np.full(n, cap / n),
        jac=lambda w: scale * (cov @ w - mu),
        bounds=[(0, cap)] * n,
        constraints=[
            dict(
                type="eq" if full else "ineq",
                fun=lambda w: cap - w.sum(),
                jac=lambda w: -np.ones(n),
            )
        ],
        method="SLSQP",
        options={"ftol": 1e-10, "maxiter": 200},
    )
    if not result.success:
        raise ArithmeticError(result.message)
    w = np.clip(result.x, 0.0, cap)
    return w * min(1.0, cap / max(w.sum(), 1e-15))


def equal_risk(cov):
    scaled = cov / np.mean(np.diag(cov))
    n = len(cov)
    x = np.ones(n)
    for _ in range(1000):
        for j in range(n):
            cross = scaled[j] @ x - scaled[j, j] * x[j]
            x[j] = 2 / (cross + np.sqrt(cross**2 + 4 * scaled[j, j]))
        if np.max(np.abs(x * (scaled @ x) - 1)) < 1e-9:
            return normalize(x)
    raise ArithmeticError("risk contribution solver did not converge")


def weights(m):
    ret = m.adjusted.pct_change(fill_method=None)
    portfolio = {}
    summary = []
    old = []
    for date, formation in m.signals.groupby("decision", sort=True):
        ranking = formation.sort_values(
            ["distribution_yield", "symbol"], ascending=[False, True]
        ).symbol.tolist()
        top = ranking[:6]
        i = m.dates.get_loc(date)
        all_names = formation.symbol.to_list()
        realized = ret.loc[:date, all_names].tail(126)
        risk = realized.tail(63)[top]
        cov = risk.cov().to_numpy()
        shrunk = 0.8 * cov + 0.2 * np.diag(np.diag(cov))
        # Each trailing daily mean is shrunk halfway toward the pool mean of
        # the point-in-time 30. Cash rate is known at that formation.
        mean = realized.mean() - m.annual[i] / 252
        mu = 0.5 * mean + 0.5 * mean.mean()
        forecast = mu[top].to_numpy()
        se = realized[top].std().to_numpy() / np.sqrt(len(realized))
        w = {}
        w["equal"] = np.ones(6) / 6
        w["confidence"] = normalize(np.arange(6, 0, -1))
        w["expected"] = normalize(np.maximum(forecast, 0))
        w["inverse_vol"] = normalize(1 / risk.std().to_numpy())
        w["minimum_variance"] = optimize(np.zeros(6), shrunk, full=True)
        w["risk_contribution"] = equal_risk(shrunk)
        # Quarter Kelly maximizes mu'w - (1/2/0.25) w'Sigma w on a funded simplex.
        w["quarter_kelly"] = optimize(forecast, 4 * shrunk)
        w["uncertain_kelly"] = optimize(forecast - se, 4 * shrunk)
        w["cash_reserve"] = 0.8 * w["equal"]
        w["conditional_hedge"] = (
            0.75
            if m.adjusted.SPY.loc[date] < m.adjusted.SPY.loc[:date].tail(200).mean()
            else 1.0
        ) * w["equal"]
        targets = {k: dict(zip(top, vals)) for k, vals in w.items()}
        targets["conditional_hedge"]["SH"] = 1.0 - w["conditional_hedge"].sum()
        # Allow a previously held contender ranked 7–12 to retain one slot if
        # a new top-six replacement's estimated one-month advantage cannot pay
        # the specified two-side 10 bp hurdle. Previously removed members exit.
        keep = [s for s in old if s in top]
        challengers = [s for s in top if s not in keep]
        incumbents = sorted([s for s in old if s in ranking[6:12]], key=ranking.index)
        for new in challengers:
            if incumbents and 21 * (mu[new] - mu[incumbents[0]]) <= 0.001:
                keep.append(incumbents.pop(0))
            else:
                keep.append(new)
        old = keep
        targets["hurdle"] = dict.fromkeys(keep, 1 / 6)
        targets["cash"] = {}
        targets["spy"] = {"SPY": 1.0}
        portfolio[i] = targets
        for method, targets_by_symbol in targets.items():
            for symbol, frac in targets_by_symbol.items():
                summary.append(
                    (
                        date,
                        method,
                        symbol,
                        frac,
                        mu.get(symbol, np.nan),
                        se[top.index(symbol)] if symbol in top else np.nan,
                    )
                )
            summary.append(
                (
                    date,
                    method,
                    "USD",
                    max(0, 1 - sum(targets_by_symbol.values())),
                    np.nan,
                    np.nan,
                )
            )
    return portfolio, pd.DataFrame(
        summary,
        columns=[
            "decision",
            "method",
            "symbol",
            "weight",
            "shrunk_daily_excess_mean",
            "daily_mean_standard_error",
        ],
    )
