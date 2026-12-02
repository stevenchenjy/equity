"""Common-session comparison of executed research accounts with source-specific controls."""

import argparse
from pathlib import Path

import numpy as np
import pandas as pd
from shared import CFG, HERE, Market, block_test, fit_factors, save


def load_books(carry=False):
    frames = []
    for source in (
        "rotation",
        "pairs",
        "events",
        "concentration",
        "stocks",
        "stock_filings",
        "stock_valuation",
    ):
        path = (
            HERE / "stocks/results/filing_daily.csv.gz"
            if source == "stock_filings"
            else HERE / source / "results/daily.csv.gz"
        )
        if source == "stock_valuation":
            path = HERE / "stocks/results/valuation_daily.csv.gz"
        daily = pd.read_csv(path, parse_dates=["date"])
        if carry and source == "rotation":
            carried = pd.read_csv(
                HERE / "rotation/results/carry_in_daily.csv.gz", parse_dates=["date"]
            )
            daily = pd.concat(
                [daily[daily.date < pd.Timestamp("2026-01-01")], carried],
                ignore_index=True,
            )
        daily = daily.rename(
            columns={
                "net_return": "daily_return",
                "nav": "equity",
                "max_name_weight": "max_weight",
            }
        )
        if source == "stocks":
            daily = daily[
                ~daily.strategy.isin(["stock_spy", "stock_cash", "stock_nested"])
            ]
        elif source == "rotation":
            daily = daily[~daily.strategy.isin(["equal_1"])]
        daily["lookthrough_gross"] = daily.gross_exposure
        for symbol in ("TQQQ", "SQQQ"):
            if "weight_" + symbol in daily:
                daily["lookthrough_gross"] += (
                    2 * daily["weight_" + symbol].fillna(0).abs()
                )
        daily["source"] = source
        # Divide dollar costs by actual prior NAV for comparable per-session costs.
        for fee in ("transaction_cost", "financing_cost", "borrow_cost"):
            daily[fee + "_rate"] = daily[fee] * (1 + daily.daily_return) / daily.equity
        cols = [
            "date",
            "strategy",
            "source",
            "daily_return",
            "turnover",
            "gross_exposure",
            "net_exposure",
            "lookthrough_gross",
            "max_weight",
            "margin_breach",
            "transaction_cost_rate",
            "financing_cost_rate",
            "borrow_cost_rate",
        ]
        frames.append(daily[cols])
    panel = pd.concat(frames, ignore_index=True)
    panel = panel[panel.date >= pd.Timestamp("2022-01-01")].copy()
    if panel.duplicated(["date", "strategy"]).any():
        raise ValueError("duplicated daily record")
    ret = panel.pivot(index="date", columns="strategy", values="daily_return")
    if ret.isna().any().any():
        raise ValueError("unequal daily coverage")
    return panel, ret


def classification(k, source):
    if k in (
        "cash",
        "spy",
        "qqq",
        "tqqq",
        "control_scaled",
        "control_full",
        "stock_equal",
    ):
        return "market exposure", "Retain as benchmark"
    if source == "concentration" or k == "trend_1":
        status = (
            "Retain as benchmark"
            if k in ("equal_weight", "trend_1", "erc", "inverse_vol")
            else "Requires additional research"
        )
        return "defensive", status
    if source == "rotation":
        return (
            "market exposure",
            "Eligible for prospective testing"
            if k == "n126_scaled"
            else "Requires additional research",
        )
    if source in ("pairs", "stock_filings") or k in (
        "event_spread",
        "stock_deterioration_spread",
    ):
        return "potential independent alpha", "Rejected based on evidence"
    return "potential independent alpha", "Requires additional research"


def comparator(k, source):
    if k.startswith("n") and source == "rotation":
        return "control_scaled" if k.endswith("_scaled") else "control_full"
    if k == "stock_filing_long" or source == "stock_valuation":
        return "stock_equal"
    if source == "stocks" and k not in (
        "stock_equal",
        "stock_neutral",
        "stock_sector_spread",
        "stock_deterioration_spread",
    ):
        return "stock_equal"
    if source in ("pairs", "events", "stock_filings") or k in (
        "stock_neutral",
        "stock_sector_spread",
        "stock_deterioration_spread",
        "cash",
    ):
        return "cash"
    return "spy"


def make_risk_controls(ret, market):
    fits = {}
    # The 2025 match is frozen in calendar time for this retrospective 2026 comparison.
    for year in (2025, 2026):
        ix = market.index(f"{year}-01-01", min(f"{year}-12-31", "2026-11-30"))
        returns = {
            n: market.controls(ix, n / 10)[0].daily_return.iloc[1:] for n in range(31)
        }
        fits[year] = pd.DataFrame(returns)
    pre, post = fits[2025], fits[2026]
    rows = []
    for key in ret:
        r, v = ret[key].reindex(pre.index), ret[key].reindex(post.index)
        for dim in ("volatility", "beta"):

            def measure(values, benchmark):
                if dim == "volatility":
                    return values.std() * np.sqrt(252)
                cash = ret.cash.reindex(values.index)
                market_excess = benchmark - cash
                return (values - cash).cov(market_excess) / market_excess.var()

            target = measure(r, pre[10])
            chosen = min(pre, key=lambda n: (abs(measure(pre[n], pre[10]) - target), n))
            rows.append(
                dict(
                    strategy=key,
                    dimension=dim,
                    control_spy_weight=chosen / 10,
                    fit_first=pre.index[0],
                    fit_last=pre.index[-1],
                    target_fit=target,
                    control_fit=measure(pre[chosen], pre[10]),
                    realized_strategy=measure(v, post[10]),
                    realized_control=measure(post[chosen], post[10]),
                    net_return=(1 + v).prod() - 1,
                    control_return=(1 + post[chosen]).prod() - 1,
                )
            )
    return pd.DataFrame(rows)


def frontier(frame):
    rows = []
    for dim in ("max_drawdown", "volatility", "avg_lookthrough_gross"):
        for name, row in frame.iterrows():
            # Relative 1e-10 tolerance avoids declaring an economic tie a strict improvement.
            risk = frame[dim]
            ret = frame.cagr
            dominated = (
                (ret >= row.cagr - 1e-10)
                & (risk <= row[dim] + 1e-10)
                & ((ret > row.cagr + 1e-10) | (risk < row[dim] - 1e-10))
            )
            rows.append(
                dict(
                    strategy=name,
                    risk=dim,
                    risk_value=row[dim],
                    cagr=row.cagr,
                    on_frontier=not dominated.any(),
                )
            )
    return pd.DataFrame(rows)


def run(out):
    book, ret = load_books()
    market = Market(CFG["reserved"][1])
    boundaries = {
        "observed_2022_25": ("2022-01-01", "2025-12-31"),
        "observed_2026": ("2026-01-01", "2026-11-30"),
        "observed_2026_carry_in": ("2026-01-01", "2026-11-30"),
    }
    original_ret = ret
    for period, (start, end) in boundaries.items():
        if period == "observed_2026_carry_in":
            book, ret = load_books(carry=True)
        idx = market.index(start, end)
        r = ret.loc[idx[1:]]
        sample = book[book.date.isin(r.index)]
        factors = fit_factors(r).set_index("strategy")
        years = (idx[-1] - idx[0]).days / 365.25
        cash_cagr = np.expm1(np.log1p(r.cash).sum() / years)
        diffs = {}
        rows = []
        for key in r:
            d = sample[sample.strategy == key]
            src = d.source.iloc[0]
            group, status = classification(key, src)
            control = comparator(key, src)
            values = r[key]
            ex = values - r.cash
            lt = d.lookthrough_gross.mean()
            log_growth = np.log1p(values).sum()
            cagr = np.expm1(log_growth / years)
            path = np.r_[1.0, (1 + values).cumprod()]
            dd = (1 - path / np.maximum.accumulate(path)).max()
            loss = values.quantile(0.05)
            downside = np.sqrt(ex.clip(upper=0).pow(2).mean())
            if key != control and (values - r[control]).std() > 1e-12:
                diffs[key] = values - r[control]
            factor = factors.loc[key]
            rows.append(
                dict(
                    strategy=key,
                    source=src,
                    role=group,
                    classification=status,
                    comparator=control,
                    start=idx[1],
                    end=idx[-1],
                    sessions=len(values),
                    net_total=np.expm1(log_growth),
                    cagr=cagr,
                    excess_total=np.expm1(log_growth)
                    - np.expm1(np.log1p(r[control]).sum()),
                    volatility=values.std() * np.sqrt(252),
                    max_drawdown=dd,
                    sharpe=np.sqrt(252) * ex.mean() / ex.std()
                    if ex.std() > 1e-12
                    else np.nan,
                    sortino=np.sqrt(252) * ex.mean() / downside
                    if downside > 1e-12
                    else np.nan,
                    calmar=cagr / dd if dd > 1e-12 else np.nan,
                    cvar95_loss=max(0, -values[values <= loss].mean()),
                    worst_day=values.min(),
                    annual_turnover=d.turnover.sum() / years,
                    annual_cost_bps=d.transaction_cost_rate.sum() / years * 10000,
                    annual_financing_bps=d.financing_cost_rate.sum() / years * 10000,
                    annual_borrow_bps=d.borrow_cost_rate.sum() / years * 10000,
                    avg_funded_gross=d.gross_exposure.mean(),
                    avg_lookthrough_gross=lt,
                    avg_net=d.net_exposure.mean(),
                    avg_largest_position=d.max_weight.mean(),
                    peak_largest_position=d.max_weight.max(),
                    cagr_above_cash_per_gross=(cagr - cash_cagr) / lt
                    if lt > 1e-9
                    else np.nan,
                    corr_spy=values.corr(r.spy),
                    corr_equal_weight=values.corr(r.equal_weight),
                    corr_rotation=values.corr(r.n126_scaled),
                    factor_alpha_ann=factor.alpha_arithmetic_ann,
                    alpha_hac_lo95=factor.alpha_lo95,
                    alpha_hac_hi95=factor.alpha_hi95,
                    factor_r_squared=factor.r_squared,
                    factor_coverage_last=factor.end,
                    factor_sessions=factor.sessions,
                )
            )
        table = pd.DataFrame(rows).set_index("strategy")
        ci = block_test(pd.DataFrame(diffs), 20).set_index("strategy")
        table = table.join(
            ci[
                [
                    "ann_arithmetic_difference",
                    "ci_low",
                    "ci_high",
                    "max_t_one_sided_adjusted_p",
                ]
            ]
        )
        dest = out / period
        save(table, dest / "leaderboard.csv", index=True)
        save(frontier(table), dest / "frontier.csv")
        save(factors, dest / "six_factor_attribution.csv", index=True)
        save(r.corr(), dest / "correlation.csv", index=True)
        save(r, dest / "daily_returns.csv.gz", index=True)
    save(make_risk_controls(original_ret, market), out / "2026_prefit_controls.csv")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=HERE / "results")
    run(parser.parse_args().out)
