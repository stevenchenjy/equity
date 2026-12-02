"""Match experimental account returns to private broker intervals and dated deposits."""

import argparse
from pathlib import Path

import numpy as np
import pandas as pd
from reconstruct import HERE, private_output, xirr

STRATEGIES = {
    "n126_scaled": "Frozen 126-session Nasdaq, 26% sleeve",
    "stock_distribution_yield": "Stock distribution yield",
    "stock_equal": "Equal-weight stock universe",
    "equal_weight": "Equal-weight stocks, Treasuries and gold",
    "control_scaled": "Frozen Nasdaq static exposure control",
    "spy": "SPY",
}


def funded_path(returns, flows, opening, timing):
    """Measure fund-unit returns on closed sessions. A dated transfer purchases or redeems units at NAV."""
    if timing not in {"prior_close", "same_close"}:
        raise ValueError("unknown flow timing")
    if (
        not returns.index.equals(flows.index)
        or not np.isfinite(returns).all()
        or not np.isfinite(flows).all()
    ):
        raise ValueError("missing dates, flow or returns")
    wealth = opening
    values = [wealth]
    for (_, r), f in zip(returns.items(), flows):
        if timing == "prior_close":
            wealth = (wealth + f) * (1 + r)
        else:
            wealth = wealth * (1 + r) + f
        values.append(wealth)
    return values


def period_return(investor, end, terminal, years):
    rate = xirr(investor + [(end, terminal)])
    if not np.isfinite(rate):
        raise ValueError("no unique supported MWR")
    return np.expm1(np.log1p(rate) * years)


def compare(root, source):
    observed = pd.read_csv(root / "observed_intervals.csv")
    marked = pd.read_csv(root / "daily.csv", dtype={"date": str})
    snaps = pd.read_csv(root / "snapshots.csv").set_index("observed_at")
    primary = pd.read_csv(source, index_col="date")[list(STRATEGIES)]
    close = observed[
        observed.benchmark_close_alignment & observed.flow_events.eq(0)
    ].copy()
    if (
        not close.start_session.iloc[1:]
        .reset_index(drop=True)
        .equals(close.end_session.iloc[:-1].reset_index(drop=True))
    ):
        raise ValueError("broker close intervals have a gap")
    spans = [
        (
            x.start_session,
            x.end_session,
            x.actual_holding_period_twr,
            "observed_interval",
        )
        for x in close.itertuples()
    ]
    first, last = close.iloc[0], close.iloc[-1]
    total = snaps.at[last.to_observed, "nav"] / snaps.at[first.from_observed, "nav"] - 1
    if abs((1 + close.actual_holding_period_twr).prod() - 1 - total) > 1e-12:
        raise ValueError("broker NAV and chained intervals disagree")
    spans.append((first.start_session, last.end_session, total, "connected_window"))
    rows = []
    for start, end, actual, scope in spans:
        ix = primary.loc[start:end].index
        if ix[0] != start or ix[-1] != end:
            raise ValueError("missing benchmark endpoint")
        block = primary.loc[ix[1:]]
        if block.isna().any().any():
            raise ValueError("missing strategy returns")
        for name, value in ((1 + block).prod() - 1).items():
            rows.append(
                {
                    "scope": scope,
                    "from_close": start,
                    "to_close": end,
                    "sessions": len(block),
                    "strategy": name,
                    "broker_twr": actual,
                    "hypothetical_twr": value,
                    "actual_minus_strategy": actual - value,
                }
            )
    sponsored = []
    paths = []
    for window, g in marked.groupby("window", sort=False):
        a = g.set_index("date")
        dates = a.index
        if not primary.loc[dates[0] : dates[-1]].index.equals(dates):
            raise ValueError("misaligned private valuation calendar")
        eligible = dates[1:]
        flows = a.external_flow.loc[eligible]
        investor = [(dates[0], -a.marked_nav.iloc[0])] + [
            (d, -v) for d, v in flows.items() if v
        ]
        years = (pd.Timestamp(dates[-1]) - pd.Timestamp(dates[0])).days / 365

        actual_end = a.marked_nav.iloc[-1]
        actual_mwr = period_return(investor, dates[-1], actual_end, years)
        for s in STRATEGIES:
            for timing in ("prior_close", "same_close"):
                nav = funded_path(
                    primary.loc[eligible, s], flows, a.marked_nav.iloc[0], timing
                )
                for d, v in zip(dates, nav):
                    paths.append(
                        {
                            "window": window,
                            "strategy": s,
                            "flow_timing": timing,
                            "date": d,
                            "shadow_nav": v,
                            "actual_public_marked_nav": a.at[d, "marked_nav"],
                        }
                    )
                mwr = period_return(investor, dates[-1], nav[-1], years)
                sponsored.append(
                    {
                        "window": window,
                        "strategy": s,
                        "flow_timing": timing,
                        "from_close": dates[0],
                        "to_close": dates[-1],
                        "sessions": len(eligible),
                        "flow_events": int(flows.ne(0).sum()),
                        "initial_nav": nav[0],
                        "net_external_flow": flows.sum(),
                        "actual_public_marked_end_nav": actual_end,
                        "shadow_end_nav": nav[-1],
                        "actual_minus_shadow_wealth": actual_end - nav[-1],
                        "actual_public_marked_period_mwr": actual_mwr,
                        "hypothetical_period_mwr": mwr,
                        "actual_minus_shadow_mwr": actual_mwr - mwr,
                        "hypothetical_twr": (1 + primary.loc[eligible, s]).prod() - 1,
                    }
                )
    return pd.DataFrame(rows), pd.DataFrame(sponsored), pd.DataFrame(paths)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--private-output", type=Path, required=True)
    p.add_argument(
        "--returns",
        type=Path,
        default=HERE.parent / "results/observed_2026/daily_returns.csv.gz",
    )
    args = p.parse_args()
    dst = private_output(args.private_output)
    exact, funded, paths = compare(dst, args.returns)
    for name, value in (
        ("actual_vs_strategy", exact),
        ("matched_flow_strategies", funded),
        ("matched_flow_daily", paths),
    ):
        value.to_csv(dst / (name + ".csv"), index=False)
    pct = lambda x: f"{x * 100:+.2f}%"
    lines = [
        "# Private comparison with the Phase III experimental portfolios",
        "",
        "## Direct comparison across observed broker closes",
        "",
        "The actual account had no external flow across the four return sessions from the November 17 close through the November 23 close. The three consecutive broker-observed subperiods reconcile to the endpoint wealth ratio. The November 22 snapshot uses the Friday, November 20 close.",
        "",
        "| Comparator | Broker TWR | Hypothetical net TWR | Broker minus comparator |",
        "|---|---:|---:|---:|",
    ]
    for r in exact[exact.scope == "connected_window"].itertuples():
        lines.append(
            f"| {STRATEGIES[r.strategy]} | {pct(r.broker_twr)} | {pct(r.hypothetical_twr)} | {pct(r.actual_minus_strategy)} |"
        )
    lines += [
        "",
        "Every strategy uses the same published primary daily net returns as the leaderboard. Each comparison excludes the opening session's return. The sample has four daily returns; it cannot support an alpha or superiority claim. [Detailed subperiods](actual_vs_strategy.csv)",
        "",
        "## Money-weighted comparisons with the same external cash",
        "",
        "Each hypothetical account starts at the actual first public-close marked NAV. Its fund units receive every subsequent transfer from the actual account on its dated session. The two conventions expose incoming cash to either the entire close-to-close return (transfer at prior close) or none of it (transfer at same close). These are timing scenarios; an intraday entry can lie outside their range. Each case uses the actual calendar dates for its annual XIRR equation, converted to the window's holding-period equivalent. Transfers already embedded in opening NAV are excluded. Fund-unit subscriptions carry no separate fee; the underlying primary returns include their published modeled expenses.",
        "",
        "| Marked window | Comparator | Actual MWR | Shadow MWR, prior-close funding | Shadow MWR, same-close funding | Actual minus same-close shadow ending wealth |",
        "|---|---|---:|---:|---:|---:|",
    ]
    for (start, end, strategy), g in funded.groupby(
        ["from_close", "to_close", "strategy"], sort=False
    ):
        t = g.set_index("flow_timing")
        row = t.loc["same_close"]
        lines.append(
            f"| {start}–{end} | {STRATEGIES[strategy]} | {pct(row.actual_public_marked_period_mwr)} | {pct(t.loc['prior_close', 'hypothetical_period_mwr'])} | {pct(row.hypothetical_period_mwr)} | ${row.actual_minus_shadow_wealth:,.2f} |"
        )
    lines += [
        "",
        "The actual daily series in these two comparisons uses public closing marks on real shares and cash. It is distinct from the directly observed broker NAV table above. The comparator results are model portfolios, with the stock variants drawing on retrospective research. [Cash-flow comparison](matched_flow_strategies.csv) · [Daily matched cash and wealth paths](matched_flow_daily.csv)",
    ]
    (dst / "STRATEGY_COMPARISON.md").write_text("\n".join(lines) + "\n")
    print(
        f"Compared {len(exact)} close-aligned returns, {len(funded)} matched-flow cases and {len(paths)} daily scenario NAVs."
    )


if __name__ == "__main__":
    main()
