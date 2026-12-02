"""Reconstruct the frozen equal-weight drawdown and check sponsor prices."""

import argparse
import gzip
import hashlib
import json
from datetime import datetime
from pathlib import Path
from urllib.request import Request, urlopen

import numpy as np
import pandas as pd
from alternatives import ASSETS, OUT, P2, save

URL = "https://api.spdrgoldshares.com/api/v1/historical-archive?product=gld&exchange=NYSE&lang=en"
START = "2026-01-29"
END = "2026-11-20"
LOCAL_BOOK = (
    P2.parents[2]
    / "phase-iii-market-source-20261201.local/GLD_US_archive_20261201.xlsx"
)


def sponsor_check(book, prices):
    from openpyxl import load_workbook

    sheet = load_workbook(book, read_only=True, data_only=True)[
        "US GLD Historical Archive"
    ]
    rows = iter(sheet.values)
    headers = next(rows)
    assert headers[0:2] == ("Date", "Closing Price") and headers[3].startswith(
        "NAV/Share"
    )
    obs = []
    for date, close, _, nav, *_ in rows:
        if isinstance(close, (float, int)):
            day = datetime.strptime(date, "%d-%b-%Y")
            if pd.Timestamp(START) <= day <= pd.Timestamp(END):
                obs.append((day, close, nav))
    frame = pd.DataFrame(obs, columns=["date", "close", "nav"]).set_index("date")
    wanted = prices.loc[START:END, "GLD"]
    pd.testing.assert_index_equal(frame.index, wanted.index, check_names=False)
    spread = (frame.close - wanted).abs()
    if spread.max() > 0.0051:
        raise ValueError(
            f"sponsor closing price difference exceeds half-cent: {spread.max()}"
        )
    return {
        "url": URL,
        "source_workbook_sha256": hashlib.sha256(book.read_bytes()).hexdigest(),
        "interval_date_close_nav_sha256": hashlib.sha256(
            frame.to_csv(float_format="%.12g", lineterminator="\n").encode()
        ).hexdigest(),
        "matched_sessions": len(wanted),
        "max_abs_close_diff_usd": spread.max(),
        "asset_endpoint_return": wanted.iloc[-1] / wanted.iloc[0] - 1,
        "sponsor_close_endpoint_return": frame.close.iloc[-1] / frame.close.iloc[0] - 1,
        "sponsor_nav_endpoint_return": frame.nav.iloc[-1] / frame.nav.iloc[0] - 1,
        "sponsor_close_nav_daily_corr": frame.pct_change().corr().loc["close", "nav"],
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--sponsor-xlsx", type=Path)
    ap.add_argument(
        "--download",
        type=Path,
        help="Download the sponsor archive to a new file outside the repository",
    )
    args = ap.parse_args()
    if args.download:
        if args.download.resolve().is_relative_to(P2.parents[1]):
            raise ValueError("use a path outside the repository")
        with urlopen(
            Request(URL, headers={"User-Agent": "Mozilla/5.0"}), timeout=40
        ) as r:
            raw = r.read()
        with args.download.open("xb") as f:
            f.write(raw)
    prices = pd.read_csv(P2 / "data/prices.csv.gz", parse_dates=True, index_col="date")[
        ASSETS
    ]
    res = P2 / "results/reserved"
    d = (
        pd.read_csv(res / "daily.csv.gz", parse_dates=["date"])
        .query("strategy == 'equal_1'")
        .set_index("date")
    )
    f = (
        pd.read_csv(res / "executions.csv.gz", parse_dates=["date", "signal_date"])
        .query("strategy == 'equal_1'")
        .copy()
    )
    actual_start = d.equity.loc[: (d.equity / d.equity.cummax()).idxmin()].idxmax()
    assert actual_start == pd.Timestamp(START) and (
        d.equity / d.equity.cummax()
    ).idxmin() == pd.Timestamp(END)
    f["signed_units"] = f.units * np.where(f.side == "buy", 1, -1)
    units = (
        f.pivot_table(
            index="date", columns="symbol", values="signed_units", aggfunc="sum"
        )
        .reindex(index=d.index, columns=ASSETS)
        .fillna(0)
        .cumsum()
    )
    weights = units * prices.loc[d.index]
    np.testing.assert_allclose(
        weights.div(d.equity, axis=0), d[["weight_" + s for s in ASSETS]], atol=2e-11
    )
    price_returns = prices.pct_change(fill_method=None)
    delta = units.shift() * prices.loc[d.index].diff()
    costs = f.groupby("date").transaction_cost.sum().reindex(d.index).fillna(0)
    delta["cash_interest"] = d.cash_interest
    delta["trading_cost"] = -costs
    delta["nav_change"] = d.equity.diff()
    delta["residual"] = delta.nav_change - delta[
        ASSETS + ["cash_interest", "trading_cost"]
    ].sum(axis=1)
    days = d.loc[START:END].index[1:]
    event = delta.loc[days].copy()
    for s in ASSETS:
        event["open_weight_" + s] = weights[s].div(d.equity).shift().loc[days]
        event["return_" + s] = price_returns[s].loc[days]
    assert event.residual.abs().max() < 1e-6
    f = f[f.date.isin(days)]
    # Phase II sizes at signal close. Market moves can cause realized closing weights to drift.
    dates = prices.index
    assert all(
        dates.get_loc(fill) - dates.get_loc(signal) == 1
        for fill, signal in zip(f.date, f.signal_date)
    )
    save(event.rename_axis("date").reset_index(), OUT / "frozen_event_daily.csv")
    save(f, OUT / "frozen_event_fills.csv")
    pairs = []
    for period, rr in [
        ("prior_126", price_returns.loc[:START].tail(126)),
        ("event", price_returns.loc[days]),
    ]:
        for i, a in enumerate(ASSETS):
            for b in ASSETS[i:]:
                pairs.append(
                    {
                        "period": period,
                        "sessions": len(rr),
                        "asset_a": a,
                        "asset_b": b,
                        "correlation": rr[a].corr(rr[b]),
                    }
                )
    save(pd.DataFrame(pairs), OUT / "event_correlations.csv")
    actions = {}
    for s in ASSETS:
        p = P2 / "data/source" / (s + ".json.gz")
        with gzip.open(p) as source:
            raw = json.load(source)
        acts = [a for a in raw["actions"] if START < a[0] <= END]
        counts = {
            kind: sum(a[1] == kind for a in acts)
            for kind in sorted({a[1] for a in acts})
        }
        prices_raw = pd.DataFrame(raw["bars"], columns=raw["bar_fields"]).set_index(
            "date"
        )
        div = pd.Series(
            {a[0]: a[2]["amount"] for a in acts if a[1] == "dividends"}, dtype=float
        )
        # Vendor convention uses the ex-distribution adjustment of the prior close.
        reconstructed = (
            prices_raw.close
            / (prices_raw.close.shift() - div.reindex(prices_raw.index).fillna(0))
            - 1
        )
        observed = prices_raw.adjclose.pct_change()
        err = (reconstructed - observed).loc[days.strftime("%Y-%m-%d")].abs().max()
        assert err < 0.00003 and not (set(counts) - {"dividends"}), s
        actions[s] = {
            "events": counts,
            "max_daily_adjusted_return_difference": float(err),
        }
    details = {
        "start": START,
        "end": END,
        "daily_intervals": len(days),
        "fills": len(f),
        "rebalance_closes": f.date.nunique(),
        "pnl": event[ASSETS + ["cash_interest", "trading_cost", "nav_change"]]
        .sum()
        .to_dict(),
        "gold_peak_weight": weights.loc[START, "GLD"] / d.loc[START, "equity"],
        "gold_min_open_weight": event.open_weight_GLD.min(),
        "gold_max_open_weight": event.open_weight_GLD.max(),
        "gold_mean_open_weight": event.open_weight_GLD.mean(),
        "max_daily_reconciliation_error_usd": event.residual.abs().max(),
        "corporate_actions": actions,
    }
    (OUT / "event.json").write_text(
        json.dumps(details, indent=2, sort_keys=True) + "\n"
    )
    book = args.sponsor_xlsx or args.download or LOCAL_BOOK
    if not book.is_file():
        raise FileNotFoundError(
            "Sponsor workbook required. Run with --download /private/path/archive.xlsx or --sponsor-xlsx /path/to/existing.xlsx"
        )
    out = sponsor_check(book, prices)
    expected = json.loads((OUT / "sponsor_check.json").read_text())
    if (
        book == LOCAL_BOOK
        and out["source_workbook_sha256"] != expected["source_workbook_sha256"]
    ):
        raise ValueError("local sponsor workbook digest changed")
    if (
        out["interval_date_close_nav_sha256"]
        != expected["interval_date_close_nav_sha256"]
    ):
        raise ValueError("sponsor has revised the frozen interval")
    for key in [
        "matched_sessions",
        "max_abs_close_diff_usd",
        "asset_endpoint_return",
        "sponsor_close_endpoint_return",
        "sponsor_nav_endpoint_return",
        "sponsor_close_nav_daily_corr",
    ]:
        if not np.isclose(out[key], expected[key], atol=1e-12, rtol=0):
            raise ValueError(f"sponsor comparison changed: {key}")
    print(
        f"Checked {len(event)} daily P&Ls and {len(f)} fills, with {details['max_daily_reconciliation_error_usd']:.2g} USD maximum daily residual."
    )


if __name__ == "__main__":
    main()
