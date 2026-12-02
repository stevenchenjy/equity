"""Independent historical thirty-company Japanese cohort fixed from the 2020 EWJ disclosure."""

import argparse
from common import restore_or_verify
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import io
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from common import CACHE, DATA, HERE, P1, RESULTS, monthly, read_manifest, save, sha

sys.path.insert(0, str(P1))
from engine import simulate

ROSTER = "https://www.blackrock.com/varnish-api/blk-one01-product-data/product-data/api/v1/get-fund-document?appType=PRODUCT_PAGE&appSubType=ISHARES&targetSite=us-ishares&locale=en_US&portfolioId=239665&userType=individual&asOfDate=20201231&component=holdings"
FIRST = pd.Timestamp("2021-02-01")
END = pd.Timestamp("2026-11-30")


def get(url):
    from curl_cffi import requests

    r = requests.get(url, impersonate="chrome", timeout=35)
    r.raise_for_status()
    return r.content


def cohort(raw):
    if (
        'Fund Holdings as of,"Dec 31, 2020"'
        not in raw.decode("utf-8-sig").splitlines()[:3]
    ):
        raise ValueError("wrong roster vintage")
    h = pd.read_csv(io.BytesIO(raw), skiprows=9, dtype={"Ticker": str})
    equities = h[(h["Asset Class"] == "Equity") & (h.Location == "Japan")].copy()
    equities["usd_value"] = equities["Market Value"].str.replace(",", "").astype(float)
    equities = equities.sort_values(["usd_value", "Ticker"], ascending=[False, True])
    if equities.Ticker.duplicated().any():
        raise ValueError("duplicate instrument")
    return equities[["Ticker", "Name", "Sector", "Weight (%)", "usd_value"]].rename(
        columns={
            "Ticker": "symbol",
            "Name": "name",
            "Sector": "sector",
            "Weight (%)": "weight_pct",
        }
    )


def quote(symbol):
    ticker = symbol + ".T" if symbol.isdigit() else symbol
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{ticker}?period1=1546300800&period2=1796083200&interval=1d&events=div%2Csplits%2CcapitalGains"
    raw = get(url)
    b = json.loads(raw)["chart"]["result"][0]
    meta = b["meta"]
    if meta["symbol"] != ticker and not (
        ticker == "JPY=X" and meta.get("shortName") == "USD/JPY"
    ):
        raise ValueError((ticker, meta["symbol"], meta.get("shortName")))
    dates = (
        pd.to_datetime(b["timestamp"], unit="s", utc=True)
        .tz_convert(meta["exchangeTimezoneName"])
        .tz_localize(None)
        .normalize()
    )
    q = b["indicators"]["quote"][0]
    df = pd.DataFrame(
        {
            "date": dates,
            "symbol": symbol,
            "close": q["close"],
            "adjusted": b["indicators"]["adjclose"][0]["adjclose"],
            "volume": q["volume"],
        }
    )
    df = df[df.date <= END]
    events = []
    for kind, records in b.get("events", {}).items():
        for rec in records.values():
            date = (
                pd.Timestamp(rec["date"], unit="s", tz="UTC")
                .tz_convert(meta["exchangeTimezoneName"])
                .date()
                .isoformat()
            )
            events.append(
                [symbol, date, kind, rec.get("amount"), rec.get("splitRatio")]
            )
    return (
        df,
        events,
        {
            "url": url,
            "currency": meta["currency"],
            "exchange": meta["exchangeName"],
            "raw_sha256": sha(raw),
            "first": str(df.date.min().date()),
            "last": str(df.date.max().date()),
        },
    )


def pin():
    CACHE.mkdir(parents=True, exist_ok=True)
    raw = get(ROSTER)
    all_names = cohort(raw)
    names = list(all_names.head(30).symbol)
    (CACHE / "ewj_20201231.csv").write_bytes(raw)
    save(all_names, CACHE / "japan_roster.csv")
    rows = []
    events = []
    receipts = {}
    with ThreadPoolExecutor(max_workers=4) as pool:
        for name, (df, ev, rcpt) in zip(
            names + ["JPY=X", "1306.T"], pool.map(quote, names + ["JPY=X", "1306.T"])
        ):
            rows.append(df)
            events.extend(ev)
            receipts[name] = rcpt
    save(pd.concat(rows), CACHE / "japan_quotes.csv.gz")
    save(
        pd.DataFrame(
            events, columns=["symbol", "date", "kind", "amount", "split_ratio"]
        ),
        CACHE / "japan_events.csv.gz",
    )
    issuer_url = "https://www.nomura-am.co.jp/fund/etf/history/ETF_1306.csv"
    issuer = get(issuer_url)
    (CACHE / "nomura_1306.csv").write_bytes(issuer)
    receipts["nomura"] = {"url": issuer_url, "raw_sha256": sha(issuer)}
    files = [
        "nomura_1306.csv",
        "ewj_20201231.csv",
        "japan_roster.csv",
        "japan_quotes.csv.gz",
        "japan_events.csv.gz",
    ]
    (DATA / "japan_manifest.json").write_text(
        json.dumps(
            {
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "roster_url": ROSTER,
                "receipts": receipts,
                "files": {n: sha((CACHE / n).read_bytes()) for n in files},
            },
            indent=2,
        )
        + "\n"
    )


def run(out):
    read_manifest("japan_manifest.json")
    roster = (
        pd.read_csv(CACHE / "japan_roster.csv", dtype={"symbol": str})
        .head(30)
        .set_index("symbol")
    )
    rows = pd.read_csv(
        CACHE / "japan_quotes.csv.gz", dtype={"symbol": str}, parse_dates=["date"]
    )
    fx = rows[rows.symbol == "JPY=X"].set_index("date").close
    market = rows[rows.symbol == "1306.T"].set_index("date").adjusted.dropna()
    r = rows[rows.symbol.isin(roster.index)]
    a = r.pivot(index="date", columns="symbol", values="adjusted").reindex(market.index)
    c = r.pivot(index="date", columns="symbol", values="close").reindex(market.index)
    if a.isna().any().any() or c.isna().any().any() or (a <= 0).any().any():
        raise ValueError(
            f"missing price {a.isna().sum()[a.isna().any()]} {a.index[a.isna().any(axis=1)]}"
        )
    y = (a / a.shift(252)) / (c / c.shift(252)) - 1
    dates = a.loc[FIRST:END].index
    if dates[0] != FIRST or dates[-1] != END:
        raise ValueError("incomplete window")
    decisions = dates[~dates.to_period("M").duplicated()]
    tables = {
        n: pd.DataFrame(0.0, index=decisions, columns=a.columns)
        for n in ["jp_six", "jp_equal", "jp_sector_match"]
    }
    logs = []
    for date in decisions:
        s = y.loc[date].sort_values(ascending=False, kind="stable")
        if s.isna().any():
            raise ValueError("missing candidate")
        leaders = s.head(6).index
        tables["jp_equal"].loc[date] = 1 / 30
        tables["jp_six"].loc[date, leaders] = 1 / 6
        sw = roster.loc[leaders].sector.value_counts() / 6
        for group, weight in sw.items():
            members = roster.index[roster.sector == group]
            tables["jp_sector_match"].loc[date, members] = weight / len(members)
        logs.extend(
            (date, sym, roster.at[sym, "sector"], s[sym], sym in leaders)
            for sym in s.index
        )
    cfg = {
        "commission_bps": 1,
        "half_spread_bps": 2,
        "slippage_bps": 2,
        "max_gross": 1.1,
        "financing_spread_bps": 150,
    }
    dailies = []
    fills = []
    rets = {}
    rates = pd.Series(0.0, index=dates)
    for name, target in tables.items():
        d, f, _ = simulate(a.loc[dates], target, rates, cfg)
        dailies.append(d.reset_index().assign(strategy=name))
        fills.append(f.assign(strategy=name))
        rets[name] = d.daily_return.iloc[1:]
    rr = pd.DataFrame(rets)
    issuer = pd.read_csv(CACHE / "nomura_1306.csv", encoding="cp932", skiprows=4)
    nav = (
        issuer.iloc[:, 6]
        .set_axis(pd.to_datetime(issuer.iloc[:, 0].astype(str)))
        .sort_index()
    )
    localmarket = nav.loc[dates].pct_change().iloc[1:]
    if localmarket.isna().any() or localmarket.abs().max() > 0.30:
        raise ValueError("issuer NAV discrepancy")
    save(
        pd.DataFrame(
            logs, columns=["decision", "symbol", "sector", "yield", "selected"]
        ),
        out / "japan_decisions.csv.gz",
    )
    save(pd.concat(fills), out / "japan_fills.csv.gz")
    save(pd.concat(dailies), out / "japan_daily.csv.gz")
    save(rr, out / "japan_returns.csv.gz", True)
    mr = monthly(rr)
    mr.index.name = "date"
    fx_end = fx.resample("ME").last()
    fx_change = fx_end.shift() / fx_end
    mr["jp_spread_usd"] = (mr.jp_six - mr.jp_equal) * fx_change
    mr["jp_sector_spread_usd"] = (mr.jp_six - mr.jp_sector_match) * fx_change
    save(mr, out / "japan_monthly.csv", True)
    # Monthly spreads are return DIFFERENCES. A common USD/JPY move scales the difference without adding standalone FX exposure.
    monthly_fx = fx_change.reindex(mr.index)
    if monthly_fx.isna().any():
        raise ValueError("missing conversion")
    action = pd.read_csv(
        CACHE / "japan_events.csv.gz", parse_dates=["date"], dtype={"symbol": str}
    )
    cash = (
        action[action.kind.isin(["dividends", "capitalGains"])]
        .pivot_table(index="date", columns="symbol", values="amount", aggfunc="sum")
        .reindex_like(a)
        .fillna(0.0)
    )
    reconstructed = c / (c.shift() - cash) - 1
    gap = (a.pct_change(fill_method=None) - reconstructed).abs() * 10000
    explicit = np.expm1((-np.log1p(-cash / c.shift())).rolling(252).sum())
    ck = []
    for day in decisions:
        top = tables["jp_six"].loc[day]
        selected = top[top > 0].index
        evtop = (
            explicit.loc[day].sort_values(ascending=False, kind="stable").head(6).index
        )
        ck.append(
            (
                day,
                len(set(selected) & set(evtop)),
                (explicit.loc[day, selected] - y.loc[day, selected]).abs().max() * 1e4,
            )
        )
    save(
        pd.DataFrame(
            ck, columns=["date", "selected_overlap_6", "max_selected_gap_bps"]
        ),
        out / "japan_cash_audit.csv",
    )
    issuer_gap = market.loc[dates].pct_change() - localmarket
    spikes = issuer_gap[issuer_gap.abs() > 0.5]
    audit = dict(
        roster_source_equity_count=len(pd.read_csv(CACHE / "japan_roster.csv")),
        roster_first_30_count=len(roster),
        total_security_sessions=int(a.count().sum()),
        max_adjusted_return_vs_explicit_cash_error_bp=float(gap.max().max()),
        benchmark_price_vendor_anomalous_days={
            str(k.date()): float(v) for k, v in spikes.items()
        },
        benchmark_primary="issuer reinvested NAV",
    )
    (out / "japan_quote_audit.json").write_text(json.dumps(audit, indent=2) + "\n")
    dd = {d.strategy.iloc[0]: d.set_index("date") for d in dailies}
    contrib = {}
    for name in ["jp_six", "jp_equal", "jp_sector_match"]:
        weights = dd[name].filter(like="weight_")
        weights.columns = weights.columns.str.removeprefix("weight_")
        contrib[name] = (
            (
                weights.shift().multiply(
                    a.pct_change(fill_method=None).reindex_like(weights)
                )
            ).sum()
            * 245
            / len(rr)
        )
    byname = pd.DataFrame(contrib).join(roster.sector)
    byname["annual_gross_active"] = byname.jp_six - byname.jp_equal
    byname["annual_sector_matched_active"] = byname.jp_six - byname.jp_sector_match
    byname["formation_share_selected"] = (tables["jp_six"] > 0).mean()
    save(
        byname.sort_values("annual_gross_active", ascending=False).rename_axis(
            "symbol"
        ),
        out / "japan_name_contributions.csv",
        True,
    )
    proxy = pd.DataFrame(
        {
            "selected": tables["jp_six"].mean(),
            "sector_matched": tables["jp_sector_match"].mean(),
            "equal": tables["jp_equal"].mean(),
        }
    ).join(roster.sector)
    save(proxy.groupby("sector").sum(), out / "japan_sector_allocation.csv", True)
    base = rr.index[0] - pd.Timedelta(days=1)

    def stats(series):
        wealth = (1 + series).cumprod()
        years = (series.index[-1] - base).days / 365.25
        return dict(
            cagr=wealth.iloc[-1] ** (1 / years) - 1,
            total=wealth.iloc[-1] - 1,
            vol=series.std() * np.sqrt(245),
            drawdown=(1 - wealth / wealth.cummax().clip(lower=1)).max(),
            sessions=len(series),
        )

    save(
        pd.DataFrame(
            [
                dict(strategy=n, **stats(s))
                for n, s in rr.assign(topix_etf_nav=localmarket).items()
            ]
        ),
        out / "japan_metrics.csv",
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--download", action="store_true")
    p.add_argument("--output", type=Path, default=RESULTS)
    args = p.parse_args()
    if args.download:
        restore_or_verify("japan_manifest.json", pin, globals())
    else:
        run(args.output)
