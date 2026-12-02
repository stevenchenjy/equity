"""Deterministic funded QQQ/TQQQ risk-policy replay on already observed markets."""

import argparse
from pathlib import Path
import sys
import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2]))
from experiments.phase_vi.risk.allocation import PROFILES, adaptive_scale
from experiments.phase_vi.risk.analytics import drawdowns, tails, market_risk

P2 = HERE.parents[1] / "phase_ii/data"
OUT = HERE / "results"
COST = 0.0005


def physical_weights(exposure):
    if not 0 <= exposure <= 3:
        raise ValueError("Unattainable effective exposure")
    if exposure <= 1:
        return np.array([exposure, 0.0])
    geared = (exposure - 1) / 2
    return np.array([1 - geared, geared])


def funded_reset(values, cash, target, cost=COST):
    nav = cash + sum(values)
    after = nav
    for _ in range(15):
        requested = target * after
        fee = sum(abs(requested - values)) * cost
        after = nav - fee
    updated = target * after
    cash = after - sum(updated)
    if cash < -1e-8 or min(updated) < -1e-9:
        raise ArithmeticError("Unfunded target")
    return updated, max(0.0, cash), fee, sum(abs(updated - values))


def inputs():
    px = pd.read_csv(P2 / "prices.csv.gz", index_col="date", parse_dates=True)
    ret = px.pct_change(fill_method=None)
    risk = ret.SPY.rolling(63, min_periods=63).std() * np.sqrt(252)
    rates = pd.read_csv(
        P2 / "rates.csv.gz", index_col="date", parse_dates=True
    ).annual_rate
    lag = rates.reindex(px.index - pd.Timedelta(days=7), method="ffill").to_numpy()
    days = px.index.to_series().diff().dt.days.fillna(0).to_numpy()
    panel = (
        ret[["QQQ", "TQQQ"]]
        .assign(vol=risk, cashret=lag * days / 365)
        .loc["2011-01-01":"2026-11-30"]
    )
    if panel.isna().any().any():
        raise ValueError("Missing required dated inputs")
    return panel


def replay(panel, profile, adaptive, start=100000):
    funds = np.zeros(2)
    cash = float(start)
    peak = old = cash
    month = None
    queued = None
    rows = []
    cap = profile["effective_leverage"]
    for i, r in enumerate(panel.itertuples()):
        fee = 0.0
        turn = 0.0
        predate = None
        if i:
            funds *= np.array([1 + r.QQQ, 1 + r.TQQQ])
            cash *= 1 + r.cashret
        pre_nav = sum(funds) + cash
        pre_gross = (funds[0] + 3 * funds[1]) / pre_nav
        if queued is not None:
            predate, target = queued
            funds, cash, fee, turn = funded_reset(funds, cash, target)
            queued = None
        nav = cash + sum(funds)
        peak = max(peak, nav)
        dd = 1 - nav / peak
        exp = (funds[0] + 3 * funds[1]) / nav
        cur = (r.Index.year, r.Index.month)
        # A crossing first becomes observable at this close. Any trim occurs at a later close.
        signal = cur != month or exp > cap + 1e-10
        if signal:
            scale = adaptive_scale(dd, r.vol, profile) if adaptive else 1.0
            queued = (r.Index, physical_weights(cap * scale))
        rows.append(
            [
                r.Index,
                nav,
                nav / old - 1,
                dd,
                pre_gross,
                exp,
                fee,
                turn,
                cash,
                signal,
                predate,
            ]
        )
        old = nav
        month = cur
    return pd.DataFrame(
        rows,
        columns=[
            "date",
            "nav",
            "return",
            "drawdown",
            "before_fill_exposure",
            "effective_exposure",
            "fees",
            "notional",
            "cash",
            "signal",
            "filled_prior_signal_from",
        ],
    )


def conditional(ret, level):
    rng = np.random.default_rng(20261202)
    n = 2000
    k = 21
    parts = rng.integers(len(ret), size=(n, 12))
    idx = ((parts[:, :, None] + np.arange(k)) % len(ret)).reshape(n, -1)
    nav = np.cumprod(1 + ret[idx], axis=1)
    peak = np.maximum.accumulate(np.maximum(1, nav), axis=1)
    dd = np.max(1 - nav / peak, axis=1)
    loss = 1 - nav[:, -1]

    def event(flags):
        p = flags.mean()
        return float(p), np.sqrt(p * (1 - p) / n)

    p, se = event(dd >= level)
    p50, se50 = event(nav.min(axis=1) <= 0.5)
    return dict(
        draws=n,
        sessions=252,
        block=k,
        seed=20261202,
        drawdown_threshold=level,
        probability_threshold_drawdown=p,
        mc_se_threshold=se,
        probability_half_initial_capital=p50,
        mc_se_half_initial=se50,
        median_max_drawdown=np.median(dd),
        p95_max_drawdown=np.quantile(dd, 0.95),
        conditional_terminal_loss_es95=np.sort(loss)[-100:].mean(),
    )


def run(out):
    out.mkdir(parents=True, exist_ok=True)
    panel = inputs()
    summary = []
    all_rows = []
    sims = []
    risk_rows = []
    reference = (
        pd.read_csv(P2 / "prices.csv.gz", index_col="date", parse_dates=True)[
            ["SPY", "QQQ"]
        ]
        .pct_change(fill_method=None)
        .tail(252)
    )
    panel_history = reference.to_dict(orient="index")
    for p in PROFILES.values():
        for adaptive in [False, True]:
            name = "adaptive" if adaptive else "fixed"
            d = replay(panel, p, adaptive)
            d["profile"] = p["id"]
            d["policy"] = name
            r = d["return"].to_numpy()
            diag = drawdowns(d.nav.tolist())
            n = len(d) - 1
            row = dict(
                profile=p["id"],
                policy=name,
                sessions=n,
                total_return=d.nav.iloc[-1] / d.nav.iloc[0] - 1,
                cagr=(d.nav.iloc[-1] / d.nav.iloc[0]) ** (252 / n) - 1,
                volatility=r[1:].std(ddof=1) * np.sqrt(252),
                mean_effective_exposure=d.effective_exposure.mean(),
                max_observed_pre_fill_exposure=d.before_fill_exposure.max(),
                trading_cost_dollars=d.fees.sum(),
                execution_dates=int(d.filled_prior_signal_from.count()),
                threshold_sessions=int((d.drawdown >= p["drawdown_threshold"]).sum()),
                **diag,
                **tails(list(r[1:])),
            )
            terminal_beta = market_risk(
                {"QQQ": float(d.effective_exposure.iloc[-1])}, panel_history
            )
            actual_hist = reference.copy()
            actual_hist["portfolio"] = d.set_index("date")["return"].reindex(
                reference.index
            )
            realized = market_risk({"portfolio": 1.0}, actual_hist)
            risk_rows.append(
                dict(
                    profile=p["id"],
                    policy=name,
                    date=reference.index[-1].date(),
                    observations=realized["observations"],
                    terminal_delta_nav=d.effective_exposure.iloc[-1],
                    estimated_beta_from_current_positions=terminal_beta["beta"],
                    current_delta_volatility=terminal_beta["portfolio_volatility"],
                    current_delta_var95=terminal_beta["var"],
                    current_delta_cvar95=terminal_beta["cvar"],
                    realized_annual_volatility=realized["portfolio_volatility"],
                    realized_252d_beta=realized["beta"],
                    realized_var95=realized["var"],
                    realized_cvar95=realized["cvar"],
                )
            )
            summary.append(row)
            sims.append(
                dict(
                    profile=p["id"],
                    policy=name,
                    **conditional(r[1:], p["drawdown_threshold"]),
                )
            )
            all_rows.append(d)
    save(pd.DataFrame(summary), out / "profile_replay.csv")
    save(pd.DataFrame(sims), out / "conditional_impairment.csv")
    save(pd.DataFrame(risk_rows), out / "risk_at_last_close.csv")
    save(pd.concat(all_rows), out / "profile_daily.csv.gz")


def save(df, path):
    df.to_csv(
        path,
        index=False,
        float_format="%.12g",
        lineterminator="\n",
        compression={"method": "gzip", "mtime": 0} if path.suffix == ".gz" else None,
    )


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=OUT)
    run(ap.parse_args().out)
