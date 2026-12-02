"""Post-hoc reconciliation of the reserved diversified sleeve and Nasdaq rotation gap."""

import json
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
SOURCE = HERE.parent
RESULTS = SOURCE / "results" / "reserved"
KEYS = (
    "equal_1",
    "equal_125",
    "equal_15",
    "equal_2",
    "equal_3",
    "nasdaq_126",
    "nasdaq_200",
)
FEES = ("commission", "spread_cost", "slippage_cost")
ASSETS = ("SPY", "IEF", "GLD", "QQQ", "TQQQ", "SQQQ")
COLUMNS = (*ASSETS, "cash_interest", "financing", "borrow", *FEES)


def save(frame, filename):
    path = HERE / filename
    compression = (
        {"method": "gzip", "mtime": 0, "compresslevel": 9}
        if path.suffix == ".gz"
        else None
    )
    frame.to_csv(
        path,
        index=False,
        float_format="%.12g",
        lineterminator="\n",
        compression=compression,
    )


def attribution(ledger, fills, prices, raw_rates, terms):
    days = ledger.index
    p = prices.loc[days, list(ASSETS)]
    nav = ledger.equity
    movements = p.pct_change(fill_method=None)
    w = (
        ledger.reindex(columns=["weight_" + s for s in ASSETS])
        .fillna(0.0)
        .set_axis(ASSETS, axis=1)
    )
    delta = movements * w.shift() * nav.shift().to_numpy()[:, None]
    # Independently reconstruct holdings from every signed simulated fill.
    signed = fills.units * np.where(fills.side.eq("buy"), 1, -1)
    changes = fills.assign(net_units=signed).pivot_table(
        index="date", columns="symbol", values="net_units", aggfunc="sum"
    )
    units = changes.reindex(index=days, columns=ASSETS).fillna(0.0).cumsum()
    holding_difference = (units * p - w.mul(nav, axis=0)).abs().to_numpy().max()
    if holding_difference > 1e-4:
        raise ValueError(f"Holdings mismatch: {holding_difference}")
    # Rate on t uses only observations at least seven calendar days before t.
    obs = raw_rates.index
    pos = obs.searchsorted(days - pd.Timedelta(days=7), side="right") - 1
    rate = raw_rates.iloc[pos].set_axis(days)
    if (pos < 0).any() or ((days - obs[pos]) > pd.Timedelta(days=15)).any():
        raise ValueError("stale rate")
    elapsed = days.to_series().diff().dt.days / 365
    short = (w.clip(upper=0).sum(axis=1) * -nav).shift()
    free_cash = ledger.cash.shift() - short
    delta["cash_interest"] = free_cash.clip(lower=0) * rate * elapsed
    delta["financing"] = (
        -(-free_cash).clip(lower=0)
        * (rate + terms["financing_spread_bps"] / 10000).clip(lower=0)
        * elapsed
    )
    delta["borrow"] = -short * terms["short_borrow_bps"] / 10000 * elapsed
    for field in FEES:
        delta[field] = -fills.groupby("date")[field].sum().reindex(days, fill_value=0.0)
    for field, source, sign in [
        ("cash_interest", "cash_interest", 1),
        ("financing", "financing_cost", -1),
        ("borrow", "borrow_cost", -1),
    ]:
        np.testing.assert_allclose(
            delta[field].iloc[1:], sign * ledger[source].iloc[1:], atol=1e-7, rtol=1e-9
        )
    np.testing.assert_allclose(
        -delta[list(FEES)].sum(axis=1), ledger.transaction_cost, atol=1e-7, rtol=1e-9
    )
    delta = delta.iloc[1:]
    residual = delta.sum(axis=1) - nav.diff().iloc[1:]
    if residual.abs().max() > 1e-4:
        raise ValueError("Daily NAV bridge exceeds $0.0001")
    relative = delta.div(nav.shift().iloc[1:], axis=0)
    ret = ledger.daily_return.iloc[1:]
    np.testing.assert_allclose(relative.sum(axis=1), ret, atol=1e-10, rtol=1e-9)
    log_multiplier = np.divide(
        np.log1p(ret), ret, out=np.ones(len(ret)), where=ret != 0
    )
    log_components = relative.mul(log_multiplier, axis=0)
    np.testing.assert_allclose(
        log_components.sum(axis=1), np.log1p(ret), atol=1e-10, rtol=1e-9
    )
    return delta, log_components, w, residual


def summary(key, period, ledger, delta, start, end):
    selected = delta[(delta.index > start) & (delta.index <= end)]
    nav0, nav1 = ledger.equity.loc[[start, end]]
    total = selected.sum()
    out = {
        "strategy": key,
        "window": period,
        "anchor": start.date(),
        "end": end.date(),
        "sessions": len(selected),
        "start_nav": nav0,
        "end_nav": nav1,
        "net_pnl": nav1 - nav0,
        "net_return": nav1 / nav0 - 1,
        "component_sum_usd": total.sum(),
        "residual_usd": total.sum() - (nav1 - nav0),
    }
    for name, amount in total.items():
        out["usd_" + name] = amount
        out["contribution_to_return_" + name] = amount / nav0
    return out


def main():
    daily = pd.read_csv(RESULTS / "daily.csv.gz", parse_dates=["date"]).set_index(
        ["strategy", "date"]
    )
    fills = pd.read_csv(
        RESULTS / "executions.csv.gz", parse_dates=["date", "signal_date"]
    )
    prices = pd.read_csv(
        SOURCE / "data/prices.csv.gz", parse_dates=["date"], index_col="date"
    )
    raw_rates = pd.read_csv(
        SOURCE / "data/rates.csv.gz", parse_dates=["date"], index_col="date"
    ).annual_rate
    metrics = pd.read_csv(RESULTS / "metrics.csv", index_col="strategy")
    terms = json.loads((SOURCE / "protocol.json").read_text())["engine"]
    summary_rows = []
    log_parts = {}
    weight_frames = {}
    detail = []
    for key in KEYS:
        led = daily.loc[key]
        execution = fills.loc[fills.strategy == key]
        delta, log, w, residual = attribution(led, execution, prices, raw_rates, terms)
        log_parts[key] = log
        weight_frames[key] = w.shift().loc[delta.index]
        nav = led.equity
        trough = (1 - nav / nav.cummax()).idxmax()
        peak = nav.loc[:trough][nav.loc[:trough] == nav.cummax().loc[trough]].index[-1]
        np.testing.assert_allclose(
            1 - nav.loc[trough] / nav.loc[peak],
            metrics.loc[key, "max_drawdown"],
            atol=1e-11,
        )
        for label, first, last in [
            ("whole_reserved", nav.index[0], nav.index[-1]),
            ("observed_drawdown", peak, trough),
        ]:
            summary_rows.append(summary(key, label, led, delta, first, last))
        detail.append(
            delta.assign(
                strategy=key, nav_change_usd=nav.diff().iloc[1:], residual_usd=residual
            ).reset_index()
        )
    save(pd.DataFrame(summary_rows), "pnl_windows.csv")
    save(pd.concat(detail, ignore_index=True), "pnl_daily.csv.gz")
    long, slow = "nasdaq_126", "nasdaq_200"
    gap = log_parts[long] - log_parts[slow]
    daily_gap = gap.sum(axis=1)
    recorded = np.log1p(daily.loc[long].daily_return.iloc[1:]) - np.log1p(
        daily.loc[slow].daily_return.iloc[1:]
    )
    np.testing.assert_allclose(daily_gap, recorded, atol=1e-10)
    n1, n2 = daily.loc[long].equity, daily.loc[slow].equity
    np.testing.assert_allclose(
        daily_gap.sum(),
        np.log((n1.iloc[-1] / n1.iloc[0]) / (n2.iloc[-1] / n2.iloc[0])),
        atol=1e-9,
    )
    monthly = gap.groupby(gap.index.to_period("M")).sum()
    monthly["log_gap"] = monthly.sum(axis=1)
    monthly["absolute_daily_gap_sum"] = (
        daily_gap.abs().groupby(daily_gap.index.to_period("M")).sum()
    )
    save(monthly.rename_axis("month").reset_index(), "nasdaq_monthly.csv")
    dates = gap.index
    table = gap.copy()
    for symbol in ("QQQ", "TQQQ", "SQQQ"):
        table[symbol + "_fund_return"] = (
            prices[symbol].pct_change(fill_method=None).loc[dates]
        )
    for key in (long, slow):
        table[key + "_return"] = daily.loc[key].daily_return.loc[dates]
    table["log_gap"] = daily_gap
    for key in (long, slow):
        w = weight_frames[key][["QQQ", "TQQQ", "SQQQ"]]
        exposure = w.abs().idxmax(axis=1).where(w.abs().max(axis=1) > 0.005, "cash")
        table[key + "_prior_dominant_holding"] = exposure
        for symbol in w:
            table[key + "_prior_weight_" + symbol] = w[symbol]
        # The latest executed change before t, including small rebalances.
        f = fills.loc[fills.strategy == key].groupby("date").signal_date.last()
        loc = f.index.searchsorted(dates, side="left") - 1
        eligible = loc >= 0
        table[key + "_last_prior_fill"] = pd.Series(
            f.index[loc.clip(min=0)], index=dates
        ).where(eligible)
        table[key + "_last_prior_signal"] = pd.Series(
            f.iloc[loc.clip(min=0)].to_numpy(), index=dates
        ).where(eligible)
    table["abs_gap_rank"] = (
        daily_gap.abs().rank(method="first", ascending=False).astype(int)
    )
    save(table.reset_index(), "nasdaq_daily.csv")
    ranked = table.sort_values("abs_gap_rank")
    rank_rows = []
    for count in [1, 5, 10, 20, len(ranked)]:
        top = ranked.head(count).log_gap
        rank_rows.append(
            dict(
                top_abs_days=count,
                total_sessions=len(ranked),
                sum_signed_log_gap=top.sum(),
                share_of_total_absolute_log_gap=top.abs().sum() / daily_gap.abs().sum(),
                share_of_full_net_log_gap=top.sum() / daily_gap.sum(),
            )
        )
    save(pd.DataFrame(rank_rows), "nasdaq_concentration.csv")
    print(
        f"Reconciled {len(KEYS)} accounts and {sum(map(len, detail))} daily NAV changes."
    )


if __name__ == "__main__":
    main()
