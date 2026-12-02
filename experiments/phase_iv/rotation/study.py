"""Economic attribution of the frozen Nasdaq rule on previously observed data."""

import argparse
import json
from pathlib import Path
import sys

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
III = HERE.parents[1] / "phase_iii"
sys.path.insert(0, str(III))
from shared import (
    CFG,
    SCALE,
    Market,
    block_test,
    return_panel,
    save,
    simulate,
    targets_for_period,
)
from rotation.study import account as frozen_account

SPEC = json.loads((HERE / "protocol.json").read_text())
FUNDS = ["QQQ", "TQQQ", "SQQQ"]
K = pd.Series([1.0, 3.0, -3.0], index=FUNDS)
COMPONENTS = [
    "passive_at_allocation",
    "mean_directional_weight_difference",
    "directional_timing",
    "extra_leverage",
    "fund_tracking",
    "cash_yield",
    "execution_cost",
]


def total(r):
    return np.expm1(np.log1p(r).sum())


def decompose(daily, prices):
    nav = daily.equity.shift().iloc[1:]
    weights = daily[["weight_" + s for s in FUNDS]].shift().iloc[1:].copy()
    weights.columns = FUNDS
    moves = prices[FUNDS].reindex(daily.index).pct_change(fill_method=None).iloc[1:]
    unit_direction = weights.QQQ + weights.TQQQ - weights.SQQQ
    exposure = weights @ K
    # The reference mean is descriptive. It never determines a trade.
    mean_direction = unit_direction.mean()
    q = moves.QQQ
    out = pd.DataFrame(index=q.index)
    out["passive_at_allocation"] = nav * SCALE * q
    out["mean_directional_weight_difference"] = nav * (mean_direction - SCALE) * q
    out["directional_timing"] = nav * (unit_direction - mean_direction) * q
    out["extra_leverage"] = nav * (exposure - unit_direction) * q
    out["fund_tracking"] = nav * (
        weights * moves.sub(pd.DataFrame({s: K[s] * q for s in FUNDS}))
    ).sum(axis=1)
    out["cash_yield"] = daily.cash_interest
    out["execution_cost"] = -daily.transaction_cost
    out["change_in_nav"] = daily.equity.diff()
    out["residual_usd"] = out[COMPONENTS].sum(axis=1) - out.change_in_nav
    if out.residual_usd.abs().max() > 1e-6:
        raise ValueError("attribution does not reconcile to daily NAV")
    out["signed_exposure"] = exposure
    out["gross_equivalent_exposure"] = weights @ K.abs()
    out["prior_nav"] = nav
    out["qqq_return"] = q
    out["frozen_return"] = daily.daily_return.iloc[1:]
    out["state"] = np.select(
        [weights.TQQQ.gt(1e-10), weights.SQQQ.gt(1e-10), weights.QQQ.gt(1e-10)],
        ["TQQQ", "SQQQ", "QQQ"],
        default="cash",
    )
    for fund in ["TQQQ", "SQQQ"]:
        multiple = K[fund]
        # Exact log compounding relative to a power of QQQ wealth for one unit in the fund.
        out[fund + "_daily_reset_log_gap"] = np.log1p(
            multiple * q
        ) - multiple * np.log1p(q)
        out[fund + "_actual_tracking_log_gap"] = np.log1p(moves[fund]) - np.log1p(
            multiple * q
        )
        out[fund + "_realized_variance_approx"] = (
            -0.5 * multiple * (multiple - 1) * q**2
        )
    return out


def constant(market, index, symbol, weight):
    targets = pd.DataFrame(np.nan, index=index, columns=[symbol])
    week = index.to_period("W-FRI")
    rebalance = np.r_[True, week[1:] != week[:-1]]
    targets.loc[rebalance, symbol] = weight
    return simulate(
        market.prices.loc[index, [symbol]],
        targets,
        market.rates.loc[index],
        CFG["engine"],
    )[0]


def portfolio_metrics(r):
    growth = np.r_[1.0, np.cumprod(1 + r)]
    return dict(
        total_return=growth[-1] - 1,
        ann_vol=r.std() * np.sqrt(252),
        max_drawdown=(1 - growth / np.maximum.accumulate(growth)).max(),
    )


def match_vol(market, idx, symbol, desired):
    # Fit the funded constant-weight comparator with its own costs and cash interest.
    lo, hi = 0.0, 1.0

    def vol(weight):
        return constant(market, idx, symbol, weight).daily_return.iloc[
            1:
        ].std() * np.sqrt(252)

    if not vol(lo) <= desired <= vol(hi):
        raise ValueError(
            "desired volatility outside the registered unlevered control range"
        )
    for _ in range(24):
        mid = (lo + hi) / 2
        if vol(mid) < desired:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def removed(panel):
    rows = []
    for n in SPEC["best_days"]["counts"]:
        for basis in ("frozen", "qqq", "own"):
            for col in panel:
                series = panel[col] if basis == "own" else panel[basis]
                days = series.nlargest(n, keep="first").index
                incl = panel.index.difference(days)
                rows.append(
                    dict(
                        anchor=basis,
                        removed=n,
                        portfolio=col,
                        dates="|".join(d.strftime("%F") for d in days),
                        remaining_return=total(panel.loc[incl, col]),
                        frozen_on_same_remaining_dates=total(panel.loc[incl, "frozen"]),
                    )
                )
    return pd.DataFrame(rows)


def weekly_calls(market, idx):
    spec = market.specs["nasdaq_126"]
    # A weekly signal at s orders at s+1 close. The return to the next fill starts after s+1.
    target = market.signals["nasdaq_126"].reindex(idx).dropna()
    fill = idx.get_indexer(target.index) + 1
    valid = fill < len(idx)
    target = target.loc[valid]
    fill = fill[valid]
    prices = market.prices.QQQ.loc[idx]
    result = []
    for i in range(len(fill) - 1):
        a, b = fill[i : i + 2]
        result.append(
            dict(
                signal_date=target.index[i],
                entry_close=idx[a],
                next_entry_close=idx[b],
                signed_target=float(target.iloc[i] @ K) * SCALE,
                forward_qqq=prices.iloc[b] / prices.iloc[a] - 1,
                sessions=b - a,
            )
        )
    return pd.DataFrame(result)


def forecast_scores(x, y):
    positive = y > 0
    negative = y < 0
    calls = (x != 0) & (y != 0)
    up = calls & positive
    down = calls & negative
    balanced = (
        ((x[up] > 0).mean() + (x[down] < 0).mean()) / 2
        if up.any() and down.any()
        else np.nan
    )
    return np.array([balanced - 0.5, np.mean((x - x.mean()) * (y - y.mean()))])


def forecast(frame):
    x = frame.signed_target.to_numpy()
    y = frame.forward_qqq.to_numpy()
    score = forecast_scores(x, y)
    call = (x != 0) & (y != 0)
    shift = np.array([forecast_scores(np.roll(x, k), y) for k in range(len(y))])
    rng = np.random.default_rng(1262026)
    boots = []
    for _ in range(4000):
        starts = rng.integers(len(x), size=(len(x) + 3) // 4)
        select = ((starts[:, None] + np.arange(4)) % len(x)).ravel()[: len(x)]
        boots.append(forecast_scores(x[select], y[select]))
    bounds = np.nanquantile(boots, [0.025, 0.975], axis=0)
    rows = []
    for i, stat in enumerate(
        ["balanced_accuracy_minus_half", "signed_exposure_return_covariance"]
    ):
        observed = shift[:, i]
        p = np.mean(observed[np.isfinite(observed)] >= score[i] - 1e-14)
        rows.append(
            dict(
                metric=stat,
                estimate=score[i],
                ci_low=bounds[0, i],
                ci_high=bounds[1, i],
                raw_p=p,
                weeks=len(x),
                called=int(call.sum()),
                short_calls=int((x < 0).sum()),
                accuracy=(np.sign(x[call]) == np.sign(y[call])).mean(),
                always_up_accuracy=(y[call] > 0).mean(),
            )
        )
    return pd.DataFrame(rows)


def output(out):
    out.mkdir(exist_ok=True, parents=True)
    market = Market("2026-11-30")
    frames = {}
    history_fit = None

    def add(name, obj, period):
        frames.setdefault(name, []).append(obj.assign(period=period))

    for period, (start, end) in SPEC["periods"].items():
        idx = market.index(start, end)
        (book, _, _), _ = frozen_account(market, idx, 126, SCALE)
        attrib = decompose(book, market.prices)
        published = pd.read_csv(
            III / "rotation/results" / f"{period}_returns.csv.gz",
            index_col="date",
            parse_dates=True,
        )
        np.testing.assert_allclose(
            book.daily_return.iloc[1:], published.n126_scaled, atol=1e-12, rtol=0
        )
        if not attrib.index.equals(published.index):
            raise ValueError("phase III date mismatch")
        add("daily_attribution.csv.gz", attrib.reset_index(), period)
        summary = (
            attrib[COMPONENTS + ["change_in_nav"]]
            .sum()
            .rename_axis("component")
            .reset_index(name="dollars")
        )
        summary["points_on_initial_nav"] = 100 * summary.dollars / book.equity.iloc[0]
        add("attribution.csv", summary, period)
        state_rows = []
        for state, g in attrib.groupby("state"):
            row = dict(
                state=state,
                sessions=len(g),
                underlying_growth_on_days=total(g.qqq_return),
                underlying_vol_ann=g.qqq_return.std() * np.sqrt(252),
                underlying_up_fraction=g.qqq_return.gt(0).mean(),
                pnl_usd=g.change_in_nav.sum(),
                mean_prior_signed_exposure=g.signed_exposure.mean(),
            )
            if state in ["TQQQ", "SQQQ"]:
                for k in [
                    "daily_reset_log_gap",
                    "actual_tracking_log_gap",
                    "realized_variance_approx",
                ]:
                    row[k] = g[state + "_" + k].sum()
            state_rows.append(row)
        add("states_and_volatility.csv", pd.DataFrame(state_rows), period)
        if period == "history":
            history_fit = attrib.loc["2025"].copy()
            fit = attrib
            fit_idx = idx
        else:
            fit = history_fit
            fit_idx = market.index("2025-01-01", "2025-12-31")
        fit_sigma = fit.frozen_return.std() * np.sqrt(252)
        controls = {
            "capital_qqq": ("QQQ", SCALE),
            "net_qqq": ("QQQ", fit.signed_exposure.mean()),
            "gross_qqq": ("QQQ", fit.gross_equivalent_exposure.mean()),
        }
        for symbol in ["QQQ", "SPY"]:
            controls["risk_" + symbol.lower()] = (
                symbol,
                match_vol(market, fit_idx, symbol, fit_sigma),
            )
        panel = published[["cash", "qqq", "spy"]].copy()
        panel["frozen"] = book.daily_return.iloc[1:]
        rows = []
        for name, (sym, weight) in controls.items():
            acc = constant(market, idx, sym, weight)
            panel[name] = acc.daily_return.iloc[1:]
            rows.append(
                dict(
                    portfolio=name,
                    instrument=sym,
                    target_weight=weight,
                    fit_start=fit.index[0],
                    fit_end=fit.index[-1],
                    fit_frozen_volatility=fit_sigma,
                    **portfolio_metrics(panel[name]),
                )
            )
        rows.extend(
            dict(portfolio=name, **portfolio_metrics(panel[name]))
            for name in ["cash", "qqq", "spy", "frozen"]
        )
        add("controls.csv", pd.DataFrame(rows), period)
        differences = pd.DataFrame(
            {name: panel.frozen - panel[name] for name in controls}
        )
        # Joint one-sided max-t across five comparator differences within each observed period.
        add("control_uncertainty.csv", block_test(differences, 20, 4000), period)
        add("control_returns.csv.gz", panel.reset_index(), period)
        add("best_days.csv", removed(panel), period)
        weekly = weekly_calls(market, idx)
        add("weekly_calls.csv", weekly, period)
        add("forecast.csv", forecast(weekly), period)
    for filename, blocks in frames.items():
        result = pd.concat(blocks, ignore_index=True)
        if filename == "forecast.csv":
            p = result.raw_p.sort_values()
            result.loc[p.index, "holm_p"] = np.minimum(
                1, np.maximum.accumulate(p.to_numpy() * np.arange(len(p), 0, -1))
            )
        save(result, out / filename)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=HERE / "results")
    output(parser.parse_args().out)
