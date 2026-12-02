"""Render the reconstructed account's private values from its auditable CSVs."""

import argparse
from pathlib import Path

import pandas as pd
from reconstruct import private_output


def render(dst):
    d = pd.read_csv(dst / "daily.csv")
    snaps = pd.read_csv(dst / "snapshots.csv")
    intervals = pd.read_csv(dst / "observed_intervals.csv")
    windows = pd.read_csv(dst / "marked_windows.csv")
    trips = pd.read_csv(dst / "realized_round_trips.csv")
    pct = lambda x: "—" if pd.isna(x) else f"{100 * x:,.2f}%"
    usd = lambda x: f"${x:,.2f}"
    lines = [
        "# Private account reconstruction",
        "",
        "This report covers one brokerage account on dates supported by the retained evidence. All values are USD. The consolidated household portfolio has no verified performance series.",
        "",
        "## Broker-observed performance",
        "",
        "| From (ET) | To (ET) | Opening NAV | Closing NAV | External flow | Net P&L | Time-weighted return | Money-weighted period return | SPY close return |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for r in intervals.itertuples():
        nav = snaps.set_index("observed_at").nav
        lines.append(
            f"| {r.from_observed} | {r.to_observed} | {usd(nav[r.from_observed])} | {usd(nav[r.to_observed])} | {usd(r.external_flow)} | {usd(r.observed_pnl)} | {pct(r.actual_holding_period_twr)} | {pct(r.actual_mwr_period)} | {pct(r.spy_close_to_close)} |"
        )
    close = intervals[intervals.benchmark_close_alignment]
    rr = (1 + close.actual_holding_period_twr).prod() - 1
    rb = (1 + close.spy_close_to_close).prod() - 1
    lines += [
        "",
        f"Across the three contiguous, externally flow-free November 17–23 intervals, the broker-observed account returned {pct(rr)}. The corresponding SPY close-to-close return was {pct(rb)}, a difference of {pct(rr - rb)}. The November 22 weekend observation maps to the November 20 exchange close. Brokerage marks may reflect a different pricing timestamp.",
        "",
        "The November 9–17 observation includes a dated external deposit. Its dollar P&L removes that contribution. The dated XIRR is converted to a holding-period equivalent. A pre-flow NAV would be required to calculate exact TWR. SPY is omitted when a brokerage observation used intraday, premarket or extended-hours information.",
        "",
        "## Public-close marked account windows",
        "",
        "| Window | NAV first → last close | Contributed after first close | Net P&L | Money-weighted period return | SPY total return | Closed, flat-to-flat trade P&L |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for r in windows.itertuples():
        a = d[d.window == r.window]
        traded = trips[trips.window == r.window].net_trade_pnl.sum()
        lines.append(
            f"| {r.first_date}–{r.last_date} | {usd(a.marked_nav.iloc[0])} → {usd(a.marked_nav.iloc[-1])} | {usd(a.external_flow.iloc[1:].sum())} | {usd(r.marked_pnl)} | {pct(r.public_marked_mwr_period)} | {pct(r.benchmark_total)} | {usd(traded)} |"
        )
    lines += [
        "",
        "These two noncontiguous series value recorded shares at public closing prices and bridge the observed trade-date cash including sweeps. The equity, cash-flow history and trade facts belong to the observed broker account. The daily mark is a research estimate. Deposits on the opening session are already in opening NAV. SPY is a time-weighted buy-and-hold comparison; it has a different cash-flow weighting.",
        "",
        "## Observed exposure, basis and reconciliation",
        "",
        "| Observation | Cash and sweep | Stock market value | Gross stock exposure | Broker unrealized P&L | Public close NAV minus broker |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for r in snaps.itertuples():
        lines.append(
            f"| {r.observed_at} | {usd(r.cash)} | {usd(r.holdings_value)} | {pct(r.gross_exposure)} | {usd(r.unrealized_pnl)} | {usd(r.public_close_nav_minus_observed)} |"
        )
    lines += [
        "",
        "Full round-trip proceeds less cash paid are net of fees reflected in the broker's signed amounts. That subtotal covers positions opened from zero and subsequently closed within a connected window. See observed_intervals.csv for P&L less the change in broker-reported unrealized basis. This residual combines realized results, income and basis adjustments. Individual tax lots, wash-sale adjustments and itemized trade fees require separate broker records.",
        "",
        "The private evidence manifest records hashes of the source captures. Public quote responses, supplemental split events, and their hashes are retained separately in this folder.",
    ]
    if (dst / "STRATEGY_COMPARISON.md").exists():
        lines += [
            "",
            "[Direct broker and matched-flow comparisons against six experimental portfolios](STRATEGY_COMPARISON.md)",
        ]
    (dst / "ACCOUNT_REPORT.md").write_text("\n".join(lines) + "\n")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--private-output", type=Path, required=True)
    render(private_output(p.parse_args().private_output))
