"""Descriptive statistics on net marked NAV. Input returns include all account charges."""
from __future__ import annotations

import numpy as np
import pandas as pd

DAYS = 252


def ratio(a, b):
    return a / b if np.isfinite(b) and abs(b) > 1e-13 else np.nan


def annual_sharpe(active):
    return ratio(np.sqrt(DAYS) * active.mean(), active.std(ddof=1))


def drawdown_stats(nav):
    peak = nav.cummax()
    drawdown = 1 - nav / peak
    trough = drawdown.idxmax()
    peak_date = nav.loc[:trough][nav.loc[:trough] == peak[trough]].index[-1]
    after = nav.loc[trough:]
    recovered = after[after >= peak[trough]]
    end = recovered.index[0] if len(recovered) else nav.index[-1]
    return {
        "max_drawdown": drawdown.max(), "dd_peak": peak_date.date(),
        "dd_trough": trough.date(), "dd_recovery": end.date() if len(recovered) else None,
        "dd_underwater_calendar_days": (end - peak_date).days,
        "dd_trough_to_recovery_days": (end - trough).days if len(recovered) else np.nan,
        "dd_censored": not len(recovered)
    }


def calendar_returns(ret, freq):
    return ret.add(1).resample(freq).prod(min_count=1).sub(1)


def summarize(daily, closed, reference, initial_margin, maintenance_margin, shocks):
    """Anchor is included in daily, excluded from dated daily returns."""
    d = daily.iloc[1:]
    nav = daily.equity
    r = d.daily_return
    cash = reference["cash"].reindex(r.index)
    market = reference["spy"].reindex(r.index)
    if cash.isna().any() or market.isna().any():
        raise ValueError("benchmark interval mismatch")
    excess = r - cash
    market_excess = market - cash
    beta = ratio(excess.cov(market_excess), market_excess.var())
    years = (nav.index[-1] - nav.index[0]).days / 365.25
    total = nav.iloc[-1] / nav.iloc[0] - 1
    cagr = (1 + total) ** (1 / years) - 1 if total >= -1 else np.nan
    cash_cagr = cash.add(1).prod() ** (1 / years) - 1
    weights = d.filter(regex=r"^weight_").rename(columns=lambda col: col[7:])
    shock = weights.mul(pd.Series(shocks).reindex(weights.columns), axis=1).sum(axis=1)
    post_shock_gross = weights.mul(1 + pd.Series(shocks).reindex(weights.columns), axis=1).abs().sum(axis=1)
    shock_calls = (1 + shock) < maintenance_margin * post_shock_gross
    # Idiosyncratic squeeze stress for positions held short, with other instruments flat.
    squeeze = 0.5 * weights.clip(upper=0).sum(axis=1)
    gross = weights.abs().sum(axis=1)
    embedded = gross.copy()
    if "TQQQ" in weights:
        embedded += 2 * weights["TQQQ"].abs()
    signed = weights.sum(axis=1)
    if "TQQQ" in weights:
        signed += 2 * weights["TQQQ"]
    if "SH" in weights:
        signed -= 2 * weights["SH"]
    pnl = closed["net_pnl"].astype(float)
    wins, losses = pnl[pnl > 0].sum(), -pnl[pnl < 0].sum()
    dd = drawdown_stats(nav)
    tail = r.quantile(0.05)
    info = {
        "start": r.index[0].date(), "end": r.index[-1].date(), "sessions": len(r),
        "total_return": total, "cagr": cagr, "volatility": r.std() * np.sqrt(DAYS),
        "sharpe": annual_sharpe(excess),
        "sortino": ratio(excess.mean() * np.sqrt(DAYS), np.sqrt((excess.clip(upper=0)**2).mean())),
        "calmar": ratio(cagr, dd["max_drawdown"]), "beta_spy": beta,
        "alpha_spy_ann": DAYS * (excess.mean() - beta * market_excess.mean()),
        "var95_loss": max(0, -tail), "cvar95_loss": max(0, -r[r <= tail].mean()),
        "worst_day": r.min(), "worst_week": calendar_returns(r,"W-FRI").min(),
        "worst_month": calendar_returns(r,"ME").min(),
        "closed_lots": len(pnl), "lot_win_rate": (pnl > 0).mean(),
        "lot_profit_factor": ratio(wins, losses), "lot_expectancy_usd": pnl.mean(),
        "lot_mean_hold_days": closed.holding_days.mean(),
        "turnover_per_year": d.turnover.sum() / years, "execution_cost_usd": d.transaction_cost.sum(),
        "financing_usd": d.financing_cost.sum(), "borrow_usd": d.borrow_cost.sum(),
        "cash_interest_usd": d.cash_interest.sum(), "mean_gross": gross.mean(),
        "mean_net": d.net_exposure.mean(), "mean_lookthrough_gross": embedded.mean(),
        "max_single_weight": d.max_weight.max(), "mean_lookthrough_net": signed.mean(),
        "mean_initial_margin_fraction": initial_margin * gross.mean(),
        "cagr_excess_per_gross": ratio(cagr - cash_cagr, embedded.mean()),
        "peak_maintenance_utilization": d.margin_utilization.max(),
        "margin_breach_days": int(d.margin_breach.sum()), "liquidation_days": int(d.liquidation.sum()),
        "insolvent_days": int(d.insolvent.sum()), "worst_static_shock": shock.min(),
        "avg_static_shock": shock.mean(), "static_shock_margin_days": int(shock_calls.sum()),
        "worst_short_squeeze": squeeze.min(), **dd
    }
    for name, benchmark in reference.items():
        a = benchmark.reindex(r.index)
        if not a.isna().any():
            info[f"excess_total_vs_{name}"] = total - (a.add(1).prod() - 1)
            info[f"excess_cagr_vs_{name}"] = cagr - (a.add(1).prod() ** (1 / years) - 1)
    return info


def frontier(metrics):
    """Cash participates in the frontier. Loss magnitude and volatility are minimized."""
    rows = []
    for risk in ("max_drawdown", "volatility"):
        for name, row in metrics.iterrows():
            dominated = ((metrics.cagr >= row.cagr) & (metrics[risk] <= row[risk]) &
                         ((metrics.cagr > row.cagr) | (metrics[risk] < row[risk])))
            rows.append({"risk":risk, "strategy":name, "on_frontier":not dominated.any(),
                         "cagr":row.cagr,"risk_value":row[risk]})
    return pd.DataFrame(rows)


def uncertainty(panel, names, config):
    """Synchronized circular block bootstrap, pointwise percentile CIs and max-t adjustment."""
    a = panel[names].sub(panel.spy, axis=0).to_numpy()
    n, k = a.shape
    length = config["block_sessions"]
    count = int(np.ceil(n / length))
    rng = np.random.default_rng(config["seed"])
    means = np.empty((config["draws"], k))
    # Circular rolling block sums let us draw once for all competing strategies.
    extended = np.concatenate((a, a[:length]), axis=0)
    cumulative = np.vstack([np.zeros(k), extended.cumsum(axis=0)])
    full = cumulative[length:length+n] - cumulative[:n]
    last = n - (count - 1) * length
    partial = cumulative[last:last+n] - cumulative[:n]
    for i in range(len(means)):
        starts = rng.integers(0, n, size=count)
        means[i] = (full[starts[:-1]].sum(axis=0) + partial[starts[-1]]) / n
    mu = a.mean(axis=0)
    se = means.std(axis=0, ddof=1)
    valid = se > 1e-12
    max_t = ((means[:,valid] - mu[valid]) / se[valid]).max(axis=1)
    obs = np.divide(mu, se, out=np.full(k,np.nan), where=valid)
    p = [(1 + np.count_nonzero(max_t >= x)) / (1 + len(max_t)) if np.isfinite(x) else np.nan for x in obs]
    lo, hi = np.quantile(means, [0.025,0.975], axis=0) * DAYS
    return pd.DataFrame({"strategy":names,"ann_arithmetic_excess_spy":mu * DAYS,
                         "ci_low":lo,"ci_high":hi,"max_t_one_sided_adjusted_p":p,
                         "block_sessions":length,"draws":len(means)})
