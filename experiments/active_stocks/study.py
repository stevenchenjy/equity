"""Replay the locked research specification and write the ledgers and comparisons."""

import json
import numpy as np
import pandas as pd
from market import OUT, HERE, END, file_for, digest
from signals import HOLDS, SHORT, INTRA, panel, daily_signals, intraday
from engine import Market, simulate

CAPITAL = (290, 1000, 5000, 25000)


def dump(df, name):
    compress = {"method": "gzip", "mtime": 0} if name.endswith(".gz") else None
    df.to_csv(OUT / name, index=False, compression=compress, float_format="%.10g")


def summary(df, t, capital):
    r = df.net_return
    ts = t[t.basket_net.notna()] if len(t) else pd.DataFrame()
    pn = ts.basket_net if len(ts) else pd.Series(dtype=float)
    years = len(r) / 252
    eq = np.r_[capital, df.nav]
    below = np.minimum(r, 0)
    return dict(
        end_nav=eq[-1],
        net_profit=eq[-1] - capital,
        total=eq[-1] / capital - 1,
        cagr=(eq[-1] / capital) ** (1 / years) - 1 if eq[-1] > 0 else np.nan,
        max_drawdown=-min(eq / np.maximum.accumulate(eq) - 1),
        sharpe=np.sqrt(252) * r.mean() / r.std() if r.std() > 0 else np.nan,
        sortino=np.sqrt(252) * r.mean() / np.sqrt((below**2).mean())
        if (below**2).sum() > 0
        else np.nan,
        profit_factor=pn[pn > 0].sum() / -pn[pn < 0].sum()
        if (pn < 0).any()
        else np.nan,
        win_rate=(pn > 0).mean(),
        profit_per_trade=pn.mean(),
        hold_days=ts.days.mean() if len(ts) else np.nan,
        round_trips=len(pn),
        trades_per_year=len(pn) / years,
        execution_cost=df.cost.sum(),
        carry=t.carry.sum() if len(t) else 0,
        mean_gross=df.gross_exposure.mean(),
        profit_per_dollar_traded=(eq[-1] - capital) / df.turnover.sum()
        if df.turnover.sum()
        else np.nan,
        matched_spy=(1 + df.exposure_matched_spy).prod() - 1,
    )


def inference(excess):
    # One-sided centered circular block bootstrap of the maximum studentized mean.
    arr = pd.DataFrame(excess).to_numpy()
    n, k = arr.shape
    size = 20
    rng = np.random.default_rng(61203)
    mu = arr.mean(0)
    null = arr - mu
    draws = np.empty((1999, k))
    for i in range(len(draws)):
        starts = rng.integers(n, size=int(np.ceil(n / size)))
        ids = ((starts[:, None] + np.arange(size)) % n).ravel()[:n]
        draws[i] = null[ids].mean(0)
    se = draws.std(0, ddof=1)
    z = np.divide(mu, se, out=np.zeros(k), where=se > 0)
    z0 = np.divide(draws, se, out=np.zeros_like(draws), where=se > 0)
    return pd.DataFrame(
        dict(
            rule=list(excess),
            observations=n,
            excess_mean_annual=252 * mu,
            se_annual=252 * se,
            corrected_p=(1 + (z0.max(1)[:, None] >= z).sum(0)) / 2000,
            low_95=252 * (mu - np.quantile(draws, 0.975, axis=0)),
            high_95=252 * (mu - np.quantile(draws, 0.025, axis=0)),
        )
    )


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    for source in json.loads((HERE / "sources.json").read_text()):
        if digest(file_for(source["symbol"], source["interval"])) != source["sha256"]:
            raise ValueError(source["symbol"])
    stocks, feat = panel()
    market = Market(stocks)
    daily, el = daily_signals(stocks, feat)
    themed, _ = daily_signals(stocks, feat, True)
    intr, fail, bars = intraday(stocks, el)
    mask = pd.MultiIndex.from_tuples([(d, s) for d, names in el.items() for s in names])
    ff = feat.set_index(["date", "symbol"]).loc[mask].reset_index()
    dump(
        ff[
            [
                "date",
                "symbol",
                "raw",
                "vol",
                "atr_pct",
                "rvol",
                "liquidity",
                "beta",
                "momentum",
                "gap",
            ]
        ],
        "universe.csv.gz",
    )
    dump(
        pd.DataFrame(
            daily + themed, columns=["signal_date", "rule", "first", "second"]
        ).assign(universe=["dow"] * len(daily) + ["thematic"] * len(themed)),
        "daily_signals.csv.gz",
    )
    dump(
        pd.DataFrame(
            [(d, r, v[0], v[2], v[3], v[4]) for (d, r), v in intr.items()],
            columns=[
                "date",
                "rule",
                "entry_time",
                "symbol",
                "entry_open",
                "exit_close",
            ],
        ),
        "intraday_signals.csv",
    )
    dump(
        pd.DataFrame(fail, columns=["date", "symbol", "rule", "reason"]),
        "intraday_missing.csv",
    )
    rows = []
    curves = []
    logs = []
    excess = {}
    fee_excess = {}
    comparisons = []
    holdings = []
    for universe, stream in [("dow", daily), ("thematic", themed)]:
        mapping = {(d, r): (a, b) for d, r, a, b in stream}
        for rule in HOLDS:
            if universe == "thematic" and rule in INTRA | {
                "earnings",
                "deterioration_short",
                "sector_pair",
            }:
                continue
            for cap in CAPITAL:
                modes = [
                    "cash",
                    "low_fee",
                    "fractional",
                    "fractional_low_fee",
                    "model_1x",
                    "model_1.5x",
                    "model_2x",
                    "low_fee_1.5x",
                    "low_fee_2x",
                ]
                if rule in SHORT:
                    modes += ["borrow_50pct"]
                for mode in modes:
                    if mode == "model_1x" and rule not in SHORT:
                        continue
                    lev = {
                        "model_1.5x": 1.5,
                        "model_2x": 2.0,
                        "low_fee_1.5x": 1.5,
                        "low_fee_2x": 2.0,
                    }.get(mode, 1.0)
                    for window in (
                        ["full", "holdout"] if rule not in INTRA else ["intraday"]
                    ):
                        start = (
                            "2024-01-01"
                            if window == "holdout"
                            else (
                                "2023-01-01" if universe == "thematic" else "2021-01-01"
                            )
                        )
                        if rule in INTRA:
                            start = str(min(bars["SPY"].index).date())
                        d, t, rej = simulate(
                            market,
                            mapping,
                            intr,
                            rule,
                            cap,
                            start,
                            END,
                            leverage=lev,
                            frac=mode.startswith("fractional"),
                            low_fee="low_fee" in mode,
                            unavailable=mode == "cash",
                            borrow_rate=0.5 if mode == "borrow_50pct" else 0.10,
                        )
                        keys = dict(
                            universe=universe,
                            rule=rule,
                            capital=cap,
                            mode=mode,
                            window=window,
                        )
                        met = summary(d, t, cap)
                        rows.append(
                            dict(
                                **keys,
                                **met,
                                rejections=json.dumps(rej, sort_keys=True),
                            )
                        )
                        if (
                            len(t)
                            and abs(t.basket_net.sum() - met["net_profit"]) > 1e-6
                        ):
                            raise ValueError(("funding mismatch", keys))
                        # Keep every account path and every fill leg. The keyed CSVs permit exact replay.
                        curves.append(d.assign(**keys))
                        if len(t):
                            logs.append(t.assign(**keys))
                        primary = "model_1x" if rule in SHORT else "cash"
                        if mode in (primary, "low_fee"):
                            first, last = d.date.iloc[[0, -1]]
                            base = {}
                            for s in ["SPY", "QQQ"]:
                                table = stocks[s].loc[first:last]
                                base[s] = table.close.iloc[-1] / table.open.iloc[0] - 1
                            symbols = sorted(t.symbol.unique()) if len(t) else []
                            same = []
                            for s in symbols:
                                ref = stocks[s].loc[first:last].dropna(subset=["close"])
                                if ref.empty:
                                    continue
                                ret = ref.close.iloc[-1] / ref.open.iloc[0] - 1
                                full = ref.index[-1] == last and ref.index[0] == first
                                cash_merger = False
                                if (
                                    s == "WBA"
                                    and ref.index[-1] == pd.Timestamp("2025-08-27")
                                    and last > ref.index[-1]
                                    and ref.index[0] == first
                                ):
                                    ret = (1 + ret) * 11.45 / ref.raw_close.iloc[-1] - 1
                                    full = True
                                    cash_merger = True
                                holdings.append(
                                    dict(
                                        **keys,
                                        cash_merger_floor=cash_merger,
                                        symbol=s,
                                        start=ref.index[0],
                                        end=ref.index[-1],
                                        buy_hold=ret,
                                        complete=full,
                                    )
                                )
                                if full:
                                    same.append(ret)
                            comparisons.append(
                                dict(
                                    **keys,
                                    **base,
                                    cash=0,
                                    same_names_equal_weight=np.mean(same)
                                    if same and len(same) == len(symbols)
                                    else np.nan,
                                    same_names_count=len(symbols),
                                    complete_histories=len(same),
                                    matched_spy=met["matched_spy"],
                                    active=met["total"],
                                )
                            )
                        if (
                            window == "holdout"
                            and universe == "dow"
                            and cap == 290
                            and mode == "low_fee"
                        ):
                            fee_excess[rule] = (
                                d.net_return - d.exposure_matched_spy
                            ).values
                        if (
                            window == "holdout"
                            and universe == "dow"
                            and cap == 290
                            and mode == primary
                        ):
                            excess[rule] = (
                                d.net_return - d.exposure_matched_spy
                            ).values
    results = pd.DataFrame(rows)
    dump(results, "leaderboard.csv")
    dump(pd.DataFrame(comparisons), "benchmarks.csv")
    dump(pd.DataFrame(holdings), "underlying_buy_hold.csv")
    p = inference(excess)
    dump(p, "inference.csv")
    dump(inference(fee_excess), "inference_low_fee.csv")
    allc = pd.concat(curves, ignore_index=True)
    dump(allc, "equity_curves.csv.gz")
    tl = pd.concat(logs, ignore_index=True)
    dump(tl, "trades.csv.gz")
    for freq, fn in [("Y", "annual.csv"), ("M", "monthly.csv")]:
        labels = ["universe", "rule", "capital", "mode", "window"]
        perf = allc.assign(
            period=allc.date.dt.to_period(freq).astype(str), factor=1 + allc.net_return
        )
        g = perf.groupby(labels + ["period"], as_index=False).agg(
            end_nav=("nav", "last"),
            factor=("factor", "prod"),
            sessions=("date", "size"),
            cost=("cost", "sum"),
        )
        g["net_return"] = g.pop("factor") - 1
        dump(g, fn)
    chosen = results[
        ((results.window == "holdout") | (results.window == "intraday"))
        & (results.universe == "dow")
    ].copy()
    chosen = chosen[
        chosen.apply(
            lambda x: x["mode"] == ("model_1x" if x.rule in SHORT else "cash"), axis=1
        )
    ]
    chosen["clock"] = np.where(chosen.rule.isin(INTRA), "intraday", "daily")
    chosen["feasibility"] = np.where(
        chosen.rule.isin(SHORT),
        "synthetic; no verified locate",
        "cash whole-share bar simulation",
    )
    chosen = chosen.merge(p[["rule", "corrected_p"]], how="left")
    for k in (
        "net_profit",
        "total",
        "max_drawdown",
        "profit_per_trade",
        "profit_factor",
        "win_rate",
        "trades_per_year",
        "profit_per_dollar_traded",
        "corrected_p",
    ):
        chosen["rank_" + k] = chosen.groupby(["capital", "clock"])[k].rank(
            ascending=k in ("max_drawdown", "corrected_p"), method="min"
        )
    dump(
        chosen.sort_values(
            ["clock", "capital", "net_profit"], ascending=[True, True, False]
        ),
        "rankings.csv",
    )
    print(
        len(results),
        "portfolios",
        len(tl),
        "leg records",
        len(allc),
        "daily records",
        len(intr),
        "intraday candidates",
    )


if __name__ == "__main__":
    main()
