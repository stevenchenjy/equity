"""Frozen Nasdaq replica, influence, execution and implementation tests on observed data."""

import argparse
from collections import deque
from pathlib import Path
import sys

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from shared import (
    CFG,
    PHASE2,
    PROTOCOL,
    SCALE,
    Market,
    block_test,
    build_signals,
    metrics,
    read_dates,
    references,
    return_panel,
    save,
    selection_risk,
    settings,
    simulate,
    targets_for_period,
)

SPEC = PROTOCOL["rotation"]
MAIN = SPEC["windows"]
ALL = sorted(MAIN + SPEC["nearby_windows"])


def account(
    market,
    index,
    window,
    fraction,
    implementation="actual_funds",
    delay=0,
    adverse=False,
    prices=None,
):
    spec = {**market.specs["nasdaq_126"], "lookback": window}
    panel = market.prices if prices is None else prices
    signals = build_signals(panel, spec)
    targets = targets_for_period(signals, spec, index) * fraction
    if implementation == "directional_qqq":
        targets = (targets.QQQ + targets.TQQQ).to_frame("QQQ")
    elif implementation == "inverse_disabled":
        targets = targets.drop(columns="SQQQ")
    elif implementation in (
        "matched_weekly_direct",
        "matched_daily_reset_direct",
        "no_locates",
    ):
        targets = (targets.QQQ + 3 * targets.TQQQ - 3 * targets.SQQQ).to_frame("QQQ")
        if implementation == "matched_daily_reset_direct":
            targets = targets.ffill()
    elif implementation != "actual_funds":
        raise ValueError(implementation)
    terms = settings(spec, CFG["adverse_cost"] if adverse else {})
    if implementation in (
        "matched_weekly_direct",
        "matched_daily_reset_direct",
        "no_locates",
    ):
        if fraction * 3 > 2:
            terms.update(CFG["three_x"])
        terms["shortable"] = [] if implementation == "no_locates" else ["QQQ"]
    if delay:
        targets = targets.shift(delay)
    return simulate(
        panel.loc[index, targets.columns], targets, market.rates.loc[index], terms
    ), terms


def constant(market, index, exposure):
    t = build_signals(market.prices, market.specs["nasdaq_126"]).loc[index, ["QQQ"]]
    t = t.where(t.isna(), exposure)
    t.iloc[0] = exposure
    return simulate(
        market.prices.loc[index, ["QQQ"]], t, market.rates.loc[index], CFG["engine"]
    )


def influence(r, ref):
    base_log = np.log1p(r).sum()
    base_ref = np.log1p(ref).sum()
    loo = pd.DataFrame(
        {
            "actual_day_return": r,
            "control_day_return": ref,
            "remove_day_total": np.expm1(base_log - np.log1p(r)),
            "remove_same_day_control_total": np.expm1(base_ref - np.log1p(ref)),
        }
    )
    loo["remaining_excess_total"] = (
        loo.remove_day_total - loo.remove_same_day_control_total
    )
    best = []
    for count in SPEC["best_days"]:
        days = r.nlargest(count).index
        out = np.expm1(base_log - np.log1p(r.loc[days]).sum())
        ref_out = np.expm1(base_ref - np.log1p(ref.loc[days]).sum())
        best.append(
            dict(
                removed=count,
                dates="|".join(str(x.date()) for x in days),
                remaining_total=out,
                paired_control_total=ref_out,
                excess=out - ref_out,
            )
        )
    return loo, pd.DataFrame(best)


def attribution(acc):
    daily, fills, closed = acc
    initial, final = daily.equity.iloc[[0, -1]]
    # Reconstruct surviving long lots from the ticket tape, separate paid opening fees,
    # and mark each remainder at its terminal quote. Closed matches already include both fees.
    opens = {}
    for row in fills.itertuples():
        q = opens.setdefault(row.symbol, deque())
        if row.side == "buy":
            q.append([row.date, row.units, row.mark, row.transaction_cost / row.units])
        else:
            remaining = row.units
            while remaining > 1e-10 and q:
                lot = q[0]
                used = min(lot[1], remaining)
                lot[1] -= used
                remaining -= used
                if lot[1] <= 1e-10:
                    q.popleft()
            if remaining > 1e-7:
                raise ValueError("unmatched long sale")
    return opens, closed, daily, initial, final


def ending_lots(acc, terminal_marks):
    opens, closed, daily, initial, final = attribution(acc)
    rows = closed.copy()
    rows["state"] = "closed"
    additional = []
    for symbol, queue in opens.items():
        mark = terminal_marks[symbol]
        for entered, units, entry, fee in queue:
            pnl = units * (mark - entry)
            additional.append(
                dict(
                    symbol=symbol,
                    direction="long",
                    entry_date=entered,
                    exit_date=daily.index[-1],
                    units=units,
                    entry_mark=entry,
                    exit_mark=mark,
                    gross_pnl=pnl,
                    transaction_cost=units * fee,
                    borrow_cost=0.0,
                    net_pnl=pnl - units * fee,
                    holding_days=(daily.index[-1] - pd.Timestamp(entered)).days,
                    state="open_mark",
                )
            )
    if additional:
        rows = pd.concat([rows, pd.DataFrame(additional)], ignore_index=True)
    carry = daily.cash_interest.sum() - daily.financing_cost.sum()
    residual = final - initial - rows.net_pnl.sum() - carry
    if abs(residual) > 1e-5:
        raise ValueError(f"lot attribution residual {residual}")
    return rows, dict(
        initial=initial,
        terminal=final,
        market_pnl=rows.gross_pnl.sum(),
        trading_costs=rows.transaction_cost.sum(),
        cash_interest=daily.cash_interest.sum(),
        financing=daily.financing_cost.sum(),
        closed_pnl=rows.loc[rows.state == "closed", "net_pnl"].sum(),
        open_pnl=rows.loc[rows.state == "open_mark", "net_pnl"].sum(),
        reconciliation_error=residual,
    )


def market_counterfactual(prices, date):
    # Remove exactly one daily total return from all three tradable funds; preserve later returns.
    out = prices.copy()
    symbols = ["QQQ", "TQQQ", "SQQQ"]
    prior = prices.index[prices.index.get_loc(date) - 1]
    out.loc[date:, symbols] = (
        prices.loc[date:, symbols]
        .div(prices.loc[date, symbols])
        .mul(prices.loc[prior, symbols])
    )
    return out


def run(out):
    out.mkdir(parents=True, exist_ok=True)
    market = Market(CFG["reserved"][1])
    records, loo_rows, best_rows, books, cash, executions, stats, dsr, pbo, regimes = (
        [],
        [],
        [],
        [],
        [],
        [],
        [],
        [],
        [],
        [],
    )
    daily_books = []
    for period, (start, end) in SPEC["periods"].items():
        index = market.index(start, end)
        benchmarks = {
            k: market.account(k, index) for k in ("spy", "qqq", "cash", "tqqq")
        }
        benchmarks["equal_1"] = market.account("equal_1", index)
        benchmarks["trend_1"] = market.account("trend_1", index)
        for key, acct in benchmarks.items():
            daily_books.append(
                acct[0].iloc[1:].reset_index().assign(strategy=key, period=period)
            )
        panel = return_panel(benchmarks)
        refs = references(panel)
        start_refs = {}
        for first in SPEC["starts"]:
            if start < first < end:
                fresh_idx = market.index(first, end)
                start_refs[first] = references(
                    return_panel(
                        {
                            k: market.account(k, fresh_idx)
                            for k in ("cash", "spy", "qqq", "tqqq")
                        }
                    )
                )
        for exposure, fraction in (("scaled", SCALE), ("full", 1.0)):
            control_book = constant(market, index, fraction)[0].iloc[1:]
            control = control_book.daily_return
            daily_books.append(
                control_book.reset_index().assign(
                    strategy=f"control_{exposure}", period=period
                )
            )
            panel[f"control_{exposure}"] = control
            family = {}
            for window in ALL:
                acc, terms = account(market, index, window, fraction)
                base = f"n{window}_{exposure}"
                r = acc[0].daily_return.iloc[1:]
                panel[base] = r
                family[base] = r - control
                ident = dict(
                    period=period, strategy=base, window=window, allocation=fraction
                )
                records.append(dict(**ident, case="base", **metrics(acc, refs, terms)))
                if window not in MAIN:
                    continue
                daily_books.append(
                    acc[0].iloc[1:].reset_index().assign(strategy=base, period=period)
                )
                loo, best = influence(r, control)
                loo_rows.append(loo.reset_index().assign(**ident))
                best_rows.append(best.assign(**ident))
                lots, recon = ending_lots(acc, market.prices.loc[index[-1]])
                books.append(lots.assign(**ident))
                executions.append(acc[1].assign(**ident))
                cash.append(dict(**ident, **recon))
                for scenario, (first, last) in SPEC["events"].items():
                    sub = r.loc[first:last]
                    if len(sub):
                        wealth = np.r_[1.0, (1 + sub).cumprod()]
                        regimes.append(
                            dict(
                                **ident,
                                scenario=scenario,
                                sessions=len(sub),
                                net_return=wealth[-1] - 1,
                                max_drawdown=(
                                    1 - wealth / np.maximum.accumulate(wealth)
                                ).max(),
                                matched_control=(1 + control.loc[sub.index]).prod() - 1,
                            )
                        )
                cases = [
                    ("delay_1", dict(delay=1)),
                    ("delay_2", dict(delay=2)),
                    ("adverse", dict(adverse=True)),
                ]
                cases += [
                    (kind, dict(implementation=kind))
                    for kind in SPEC["implementations"]
                    if kind != "actual_funds"
                ]
                cases.append(
                    (
                        "direct_adverse",
                        dict(implementation="matched_weekly_direct", adverse=True),
                    )
                )
                if period == "recent":
                    event = pd.Timestamp(SPEC["neutralized_market_date"])
                    cases.append(
                        (
                            "oct30_flat_market_rerun",
                            dict(prices=market_counterfactual(market.prices, event)),
                        )
                    )
                for case, args in cases:
                    other, fees = account(market, index, window, fraction, **args)
                    records.append(
                        dict(**ident, case=case, **metrics(other, refs, fees))
                    )
                for first in SPEC["starts"]:
                    if start < first < end:
                        ix = market.index(first, end)
                        a, fees = account(market, ix, window, fraction)
                        records.append(
                            dict(
                                **ident,
                                case=f"start_{first}",
                                **metrics(a, start_refs[first], fees),
                            )
                        )
            differences = pd.DataFrame(family)
            for block in SPEC["bootstrap_blocks"]:
                stats.append(
                    block_test(differences, block).assign(
                        period=period, allocation=exposure
                    )
                )
            score, splits = selection_risk(differences)
            dsr.append(score.assign(period=period, allocation=exposure))
            pbo.append(splits.assign(period=period, allocation=exposure))
        save(panel, out / (period + "_returns.csv.gz"), index=True)
    outputs = {
        "accounts": pd.DataFrame(records),
        "leave_one_out": pd.concat(loo_rows),
        "best_days": pd.concat(best_rows),
        "trade_lots": pd.concat(books),
        "pnl_reconciliation": pd.DataFrame(cash),
        "executions": pd.concat(executions),
        "bootstrap": pd.concat(stats),
        "dsr": pd.concat(dsr),
        "pbo": pd.concat(pbo),
        "regimes": pd.DataFrame(regimes),
    }
    for key, data in outputs.items():
        save(
            data,
            out
            / (
                key
                + (
                    ".csv.gz"
                    if key in ("leave_one_out", "trade_lots", "executions")
                    else ".csv"
                )
            ),
        )
    save(pd.concat(daily_books, ignore_index=True), out / "daily.csv.gz")
    replica = read_dates(out / "recent_returns.csv.gz").n126_scaled
    original = read_dates(PHASE2 / "results/nested/2026/returns.csv.gz").nasdaq_window
    np.testing.assert_allclose(replica, original, atol=2e-12, rtol=1e-10)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--out", type=Path, default=Path(__file__).resolve().parent / "results"
    )
    run(parser.parse_args().out)
