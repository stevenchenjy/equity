"""Original-Dow attribution, declaration coverage, construction controls and concentration."""

import argparse
from common import restore_or_verify
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

import numpy as np
import pandas as pd
from common import (
    CACHE,
    DATA,
    P3,
    RESULTS,
    monthly,
    panel,
    save,
    sha,
    trial,
    read_manifest,
)

sys.path.insert(0, str(P3))
from accounts import metrics, simulate_weights
from selection import inputs

YIELD = "stock_distribution_yield"


def fetch_symbol(s):
    from curl_cffi import requests

    if s == "WBA":
        import requests as plain

        u = "https://api.stockanalysis.com/api/symbol/s/WBA/dividend"
        res = plain.get(u, timeout=25, headers={"User-Agent": "Mozilla/5.0"})
        res.raise_for_status()
        raw = res.content
        rows = [
            (s, r["dt"], r["amt"], r["dec"], "Cash", r["pay"])
            for r in json.loads(raw)["data"]["history"]
        ]
    else:
        u = f"https://api.nasdaq.com/api/quote/{s}/dividends?assetclass=stocks"
        res = requests.get(
            u,
            impersonate="chrome",
            timeout=25,
            headers={
                "Accept": "application/json, text/plain, */*",
                "Origin": "https://www.nasdaq.com",
                "Referer": "https://www.nasdaq.com/",
            },
        )
        res.raise_for_status()
        raw = res.content
        data = json.loads(raw)["data"] or {}
        rows = [
            (
                s,
                r["exOrEffDate"],
                r["amount"],
                r["declarationDate"],
                r["type"],
                r["paymentDate"],
            )
            for r in (data.get("dividends") or {}).get("rows") or []
        ]
    return rows, {"url": u, "sha256": sha(raw), "rows": len(rows)}


def pin():
    names = pd.read_csv(P3 / "results/signals.csv.gz").symbol.unique()
    allrows = []
    proof = {}
    with ThreadPoolExecutor(max_workers=3) as pool:
        for s, (rows, h) in zip(names, pool.map(fetch_symbol, names)):
            allrows += rows
            proof[s] = h
    df = pd.DataFrame(
        allrows, columns=["symbol", "ex", "cash", "declared", "type", "paid"]
    )
    for k in ["ex", "declared", "paid"]:
        df[k] = pd.to_datetime(df[k], format="mixed", errors="coerce")
    df["cash"] = pd.to_numeric(
        df.cash.str.replace("$", "", regex=False), errors="coerce"
    )
    file = "distribution_dates.csv.gz"
    save(df.sort_values(["symbol", "ex"]), CACHE / file)
    (DATA / "dividends_manifest.json").write_text(
        json.dumps(
            {
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "receipts": proof,
                "files": {file: sha((CACHE / file).read_bytes())},
            },
            indent=2,
        )
        + "\n"
    )


def breakdown(out):
    pos = pd.read_csv(P3 / "results/positions.csv.gz", parse_dates=["date"])
    raw = pd.read_csv(P3 / "results/daily.csv.gz", parse_dates=["date"])
    a, c, _, rates = inputs()
    asset_returns = a.pct_change(fill_method=None)
    price_only = c.pct_change(fill_method=None)
    total = {}
    sector_names = (
        pd.read_csv(P3 / "results/signals.csv.gz").groupby("symbol").sector.last()
    )
    for name in [YIELD, "stock_equal"]:
        d = raw[raw.strategy == name].set_index("date")
        p = pos[pos.strategy == name].set_index("date").filter(like="weight_")
        p.columns = p.columns.str.removeprefix("weight_")
        held = p.shift(1).multiply(d.nav.shift(1), axis=0)
        gain = (held * asset_returns.reindex_like(held)).fillna(0)
        capital = (held * price_only.reindex_like(held)).fillna(0)
        bridge = pd.DataFrame(
            {
                "capital": capital.sum(axis=1),
                "distribution": (gain - capital).sum(axis=1),
                "carry": d.cash_interest - d.financing_cost - d.borrow_cost,
                "fees": -d.transaction_cost,
                "delta_nav": d.nav.diff().fillna(0),
            }
        )
        if (bridge.iloc[:, :4].sum(axis=1) - bridge.delta_nav).abs().max() > 2e-5:
            raise ValueError("unreconciled stock NAV")
        total[name] = (gain, capital, bridge, d)
    sg, sc, sb, sd = total[YIELD]
    eg, ec, eb, ed = total["stock_equal"]
    long = pd.DataFrame(
        {
            "stock_pnl": sg.sum(),
            "equal_pnl": eg.sum(),
            "active_pnl": (sg - eg).sum(),
            "active_price": (sc - ec).sum(),
            "active_distributions": ((sg - sc) - (eg - ec)).sum(),
        }
    )
    long["sector_latest"] = long.index.map(sector_names)
    save(
        long.sort_values("active_pnl", ascending=False).rename_axis("symbol"),
        out / "dow_security_contributions.csv",
        True,
    )
    b = sb - eb
    save(b.rename_axis("date"), out / "dow_active_nav_bridge.csv.gz", True)
    # Arithmetic stock attribution per unit of contemporaneous NAV avoids conflating initial and later wealth.
    active = sg.div(sd.nav.shift(1), axis=0) - eg.div(ed.nav.shift(1), axis=0)
    days = active.sum(axis=1)
    size = days.abs().nlargest(10).index
    save(
        pd.DataFrame(
            {
                "active_security_return": days.loc[size],
                "largest_abs_name": active.loc[size].abs().idxmax(axis=1),
                "its_signed_return": active.loc[size].apply(
                    lambda row: row.loc[row.abs().idxmax()], axis=1
                ),
            }
        ).rename_axis("date"),
        out / "dow_exceptional_days.csv",
        True,
    )


def run(out):
    read_manifest("dividends_manifest.json")
    breakdown(out)
    a, c, _, rates = inputs()
    r = panel(P3 / "results/returns.csv.gz")
    signals = pd.read_csv(P3 / "results/signals.csv.gz", parse_dates=["decision"])
    vp = pd.read_csv(P3 / "results/valuation_signals.csv.gz", parse_dates=["decision"])[
        ["decision", "symbol", "earnings_yield"]
    ]
    signals = signals.merge(vp, on=["decision", "symbol"], validate="one_to_one")
    action = pd.read_csv(P3 / "data/corporate_actions.csv.gz", parse_dates=["date"])
    ev = action[action.kind.isin(["dividends", "capitalGains"])][
        ["symbol", "date", "amount", "kind"]
    ].copy()
    decl = pd.read_csv(
        CACHE / "distribution_dates.csv.gz", parse_dates=["ex", "declared", "paid"]
    )
    read_manifest("issuer_dates_manifest.json")
    issuer = pd.read_csv(
        CACHE / "issuer_declared.csv.gz", parse_dates=["ex", "declared", "paid"]
    )
    decl = pd.concat([decl, issuer], ignore_index=True)
    w = (
        decl[decl.symbol == "WBA"]
        .rename(columns={"ex": "date", "cash": "amount"})
        .assign(kind="dividends")
    )
    ev = pd.concat([ev, w[ev.columns]], ignore_index=True).sort_values(
        ["symbol", "date"]
    )
    # Proxy flags only large jumps against earlier per-share payments. A regular increase can also trigger the flag.
    ev["previous_four_median"] = ev.groupby("symbol").amount.transform(
        lambda x: x.shift().rolling(4, min_periods=2).median()
    )
    ev["exceptional"] = ev.amount > 2 * ev.previous_four_median

    def cash_frame(frame):
        return (
            frame.pivot_table(
                index="date", columns="symbol", values="amount", aggfunc="sum"
            )
            .reindex(index=c.index, columns=c.columns)
            .fillna(0.0)
        )

    cash = cash_frame(ev)
    regular = cash_frame(ev[~ev.exceptional])
    raw_div = cash.rolling(252).sum() / c
    loggross = -np.log1p(-regular / c.shift())
    reg = np.expm1(loggross.rolling(252).sum())
    ret = a.pct_change(fill_method=None)
    trailing = a / a.shift(252) - 1
    price_return = c / c.shift(252) - 1
    dd = a / a.rolling(252).max() - 1
    buy = pd.read_csv(P3 / "results/targets.csv.gz", parse_dates=["decision"])
    buy = buy[buy.strategy == YIELD]
    target = []
    char = []
    composition = []
    checks = []
    included = set()
    excluded = set()
    raw_yield = (a / a.shift(252)) / (c / c.shift(252)) - 1
    for day, df in signals.groupby("decision"):
        ss = df.set_index("symbol").sort_index()
        ns = ss.index
        leaders = buy[buy.decision == day].symbol.tolist()
        prev = a.index[a.index.get_loc(day) - 252]
        div_only = np.expm1(
            (-np.log1p(-cash / c.shift()))
            .loc[(c.index > prev) & (c.index <= day), ns]
            .sum()
        )
        ranked = div_only.sort_values(ascending=False, kind="stable").head(6).index
        for s in leaders:
            local = ev[(ev.symbol == s) & ev.date.between(prev, day, inclusive="right")]
            included.update(zip(local.symbol, local.date))
            excluded.update(
                zip(local[local.exceptional].symbol, local[local.exceptional].date)
            )
        checks.append(
            (
                day,
                len(set(leaders) & set(ranked)),
                float(
                    (div_only - ss.distribution_yield).loc[leaders].abs().max() * 1e4
                ),
            )
        )
        flags = {
            "dow_current_price": raw_div.loc[day, ns],
            "dow_regular_proxy": reg.loc[day, ns],
            "dow_extra_lag": raw_yield.shift(1).loc[day, ns],
            "dow_price_decliners": -price_return.loc[day, ns],
        }
        for name, score in flags.items():
            ordered = score.dropna().sort_values(ascending=False, kind="stable").head(6)
            if len(ordered) != 6:
                raise ValueError("insufficient observations")
            target.extend((day, name, s, 1 / 6) for s in ordered.index)
        sw = ss.loc[leaders].sector.value_counts() / 6
        for sec, g in ss.groupby("sector"):
            sec_weight = sw.get(sec, 0)
            equal_weight = len(g) / len(ns)
            composition.append([day, sec, sec_weight, equal_weight])
            target.extend(
                (day, "dow_sector_match", s, sec_weight / len(g)) for s in g.index
            )
        ss = ss.assign(
            drawdown=dd.loc[day, ns],
            trailing_return=trailing.loc[day, ns],
            price_declined=price_return.loc[day, ns] < 0,
        )
        for x in [
            "earnings_yield",
            "quality",
            "improvement",
            "momentum",
            "trailing_return",
            "drawdown",
            "price_declined",
        ]:
            sample = ss[x].astype(float)
            selected = sample.loc[leaders]
            sector_bench = sum(
                sw.get(k, 0) * sample.loc[g.index].mean()
                for k, g in ss.groupby("sector")
                if sw.get(k, 0) > 0
            )
            char.append(
                (
                    day,
                    x,
                    selected.mean(),
                    sample.mean(),
                    sector_bench,
                    selected.count(),
                    sample.count(),
                )
            )
    pdchar = pd.DataFrame(
        char,
        columns=[
            "date",
            "characteristic",
            "selected",
            "universe",
            "sector_control",
            "selected_count",
            "universe_count",
        ],
    )
    save(pdchar, out / "dow_formation_characteristics.csv")
    save(
        pdchar.groupby("characteristic", as_index=False).mean(numeric_only=True),
        out / "dow_mean_characteristics.csv",
    )
    sect = pd.DataFrame(composition, columns=["date", "sector", "selected", "universe"])
    save(sect, out / "dow_sector_weights.csv")
    save(
        pd.DataFrame(
            checks,
            columns=["decision", "selected_overlap_6", "max_selected_yield_gap_bps"],
        ),
        out / "dow_cash_reconstruction.csv",
    )
    dates = pd.DataFrame(sorted(included), columns=["symbol", "ex"])
    dated = decl.sort_values(["symbol", "ex", "declared"]).drop_duplicates(
        ["symbol", "ex"]
    )
    dates = dates.merge(
        dated[["symbol", "ex", "declared", "type"]],
        on=["symbol", "ex"],
        how="left",
        validate="one_to_one",
    )
    delays = (dates.ex - dates.declared).dt.days
    # Export counts only; source-level histories remain in the owner's local source cache.
    coverage = {
        "unique_selected_cash_events": len(dates),
        "matched_declaration_dates": int(delays.count()),
        "declared_before_or_on_ex": int((delays >= 0).sum()),
        "same_day": int((delays == 0).sum()),
        "median_calendar_days": float(delays.median()),
        "min_days": float(delays.min()),
        "max_days": float(delays.max()),
        "no_independent_declaration": int(delays.isna().sum()),
        "exceptional_proxy_events_in_selected_windows": len(excluded),
        "all_proxy_events": int(ev.exceptional.sum()),
        "cash_kind_values": sorted(dates.type.dropna().unique().tolist()),
    }
    (out / "dow_declarations.json").write_text(json.dumps(coverage, indent=2) + "\n")
    weights = pd.DataFrame(target, columns=["decision", "strategy", "symbol", "weight"])
    sims = simulate_weights(weights, a, rates)
    rr = pd.DataFrame({k: sim[0].daily_return.iloc[1:] for k, sim in sims.items()})
    rr["original"] = r[YIELD]
    rr["equal"] = r.stock_equal
    save(rr, out / "dow_diagnostic_returns.csv.gz", True)
    tab = []
    wsets = {
        n: {d: set(g[g.weight > 0].symbol) for d, g in f.groupby("decision")}
        for n, f in weights.groupby("strategy")
    }
    for n, x in rr.items():
        met = metrics(x, r.stock_cash)
        overlap = (
            np.mean(
                [
                    len(wsets[n][day] & set(g.symbol)) / 6
                    for day, g in buy.groupby("decision")
                ]
            )
            if n in flags
            else np.nan
        )
        tab.append(dict(strategy=n, **met, overlap_with_original=overlap))
    save(pd.DataFrame(tab), out / "dow_construction.csv")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--download", action="store_true")
    p.add_argument("--output", type=Path, default=RESULTS)
    args = p.parse_args()
    if args.download:
        restore_or_verify("dividends_manifest.json", pin, globals())
    else:
        run(args.output)
