"""Out-of-year calibration and descriptive return contrasts with clustered uncertainty."""

import numpy as np
import pandas as pd
from model import actions, inputs
from paths import csv, OUT

FEATURES = {
    "move": "zero",
    "relative": "zero",
    "gap": "zero",
    "rvol": "median",
    "market": "zero",
    "vol": "median",
    "adv": "median",
    "pre": "zero",
    "earnings_yield": "median",
    "vintage_eps_surprise": "zero",
    "retrospective_eps_surprise": "zero",
    "revenue_surprise": "zero",
    "estimate": "zero",
    "eps_release_innovation": "zero",
    "sales_release_innovation": "zero",
    "cash_release_innovation": "zero",
    "guidance": "zero",
    "organic_growth": "zero",
}


def error_metrics(g):
    y = g.actual
    win = (y > 0).astype(float)
    return dict(
        n=len(g),
        actual_net=y.mean(),
        predicted_net=g["mean"].mean(),
        raw_net=g.raw.mean(),
        predicted_win=g.prob.mean(),
        actual_win=win.mean(),
        raw_win=g.prob_raw.mean(),
        brier=((g.prob - win) ** 2).mean(),
        brier_raw=((g.prob_raw - win) ** 2).mean(),
        brier_prior=((g.base_win - win) ** 2).mean(),
        q05=g.downside.mean(),
        q05_breach=(y < g.downside).mean(),
        raw_rmse=np.sqrt(((g.raw - y) ** 2).mean()),
        calibrated_rmse=np.sqrt(((g["mean"] - y) ** 2).mean()),
        prior_rmse=np.sqrt(((g.base_mean - y) ** 2).mean()),
        cost_model=g.cost_pred.mean(),
        cost_from_realized_exit_value=g.cost_realized.mean(),
    )


def feature_results(f, p):
    years = pd.to_datetime(f.entry).dt.year
    returns = p[(p.hold == 5) & (p.side == 1)].set_index("idx").actual
    data = f.loc[returns.index].copy()
    data["net"] = returns
    out = []
    for field, method in FEATURES.items():
        data["high"] = np.nan
        for year in sorted(years.unique()):
            mask = years.loc[data.index] == year
            threshold = 0 if method == "zero" else f.loc[years < year, field].median()
            x = data.loc[mask, field].dropna()
            x = x[x != threshold]
            data.loc[x.index, "high"] = (x > threshold).astype(float)
        g = data.dropna(subset=["high", "net"])
        a = g[g.high == 1]
        b = g[g.high == 0]
        # Resample consecutive twenty-session blocks, preserving all simultaneous issuer events.
        grouped = g.groupby(["i", "high"]).net.agg(["sum", "count"])
        days = np.arange(data.i.min(), data.i.max() + 1)
        v = np.zeros((len(days), 4))
        for (i, k), r in grouped.iterrows():
            v[i - days[0], 2 * int(k) : 2 * int(k) + 2] = r
        delta = a.net.mean() - b.net.mean()
        lo = hi = pval = np.nan
        if min(len(a), len(b)) >= 10 and min(a.i.nunique(), b.i.nunique()) >= 8:
            rng = np.random.default_rng(6203)
            draw = []
            for _ in range(999):
                ix = (
                    rng.integers(len(days), size=(int(np.ceil(len(days) / 20)), 1))
                    + np.arange(20)
                ) % len(days)
                s = v[ix.ravel()[: len(days)]].sum(axis=0)
                if min(s[1], s[3]) > 0:
                    draw.append(s[2] / s[3] - s[0] / s[1])
            if draw:
                lo, hi = np.quantile(draw, [0.025, 0.975])
                pval = (1 + sum(abs(z - delta) >= abs(delta) for z in draw)) / (
                    len(draw) + 1
                )
        out.append(
            dict(
                feature=field,
                high=len(a),
                low=len(b),
                high_mean=a.net.mean(),
                low_mean=b.net.mean(),
                high_minus_low=delta,
                lower95=lo,
                upper95=hi,
                p=pval,
                high_win=(a.net > 0).mean(),
                low_win=(b.net > 0).mean(),
            )
        )
    df = pd.DataFrame(out)
    pvals = df.p.dropna().sort_values()
    df.loc[pvals.index, "holm_p"] = np.minimum(
        1, np.maximum.accumulate(pvals.to_numpy() * np.arange(len(pvals), 0, -1))
    )
    return df


def main(root):
    f = inputs()
    p = pd.read_csv(root / "forecasts.csv.gz").dropna(subset=["actual"])
    csv(root / "feature_contrasts.csv", feature_results(f, p))
    cal = []
    for (h, side), g in p.groupby(["hold", "side"]):
        for label, by in [
            ("all", [(0, g)]),
            ("year", g.groupby("year")),
            ("prior_score_band", g.groupby("band")),
        ]:
            for k, v in by:
                cal.append(
                    dict(hold=h, side=side, group=label, value=k, **error_metrics(v))
                )
    csv(root / "calibration.csv", pd.DataFrame(cal))
    y = pd.to_datetime(f.entry).dt.year
    groups = {}
    for fld in ["vol", "adv"]:
        groups[fld] = np.where(
            f[fld] > y.map({k: f.loc[y < k, fld].median() for k in set(y)}),
            "above_prior_median",
            "below_prior_median",
        )
    groups.update(
        market=np.where(f.market >= 0, "positive", "negative"),
        sector=f.sector,
        catalyst=np.where(
            f.guidance > 0,
            "raised guidance",
            np.where(f.guidance < 0, "lowered guidance", "earnings release"),
        ),
    )
    rows = []
    for rule, (side, eligible) in actions(f).items():
        sub = p[(p.side == side) & p.idx.isin(f.index[eligible])].copy()
        for dim, vals in dict(all=np.full(len(f), "all"), **groups).items():
            sub["category"] = np.asarray(vals)[sub.idx]
            for (cat, h), g in sub.groupby(["category", "hold"]):
                rows.append(
                    dict(
                        rule=rule,
                        dimension=dim,
                        category=cat,
                        hold=h,
                        side=side,
                        n=len(g),
                        unique_symbols=f.loc[g.idx, "symbol"].nunique(),
                        net_mean=g.actual.mean(),
                        median=g.actual.median(),
                        win=(g.actual > 0).mean(),
                        predicted=g["mean"].mean(),
                    )
                )
    csv(root / "conditional_performance.csv", pd.DataFrame(rows))
    t = pd.read_csv(root / "trade_ledger.csv.gz")
    h = t.merge(
        f[["accession", "symbol"]].reset_index(names="idx"),
        left_on=["signal_id", "symbol"],
        right_on=["accession", "symbol"],
        validate="many_to_one",
    )
    h = h.merge(
        p[["idx", "hold", "side", "mean", "prob", "downside"]],
        left_on=["idx", "target", "side"],
        right_on=["idx", "hold", "side"],
        suffixes=("", "_model"),
        how="left",
    )
    rows = []
    for (k, mode), g in h.groupby(["strategy", "mode"]):
        valid = g.dropna(subset=["prob"])
        scores = valid if k.startswith(("adaptive", "matched")) else valid.iloc[0:0]
        rows.append(
            dict(
                strategy=k,
                mode=mode,
                planned_hold=g.target.mean(),
                actual_hold=g.hold.mean(),
                calibrated_funded_n=len(scores),
                funded_brier=(
                    (scores.prob - (scores.net > 0).astype(float)) ** 2
                ).mean(),
                funded_return_error=(scores.net / scores.stake - scores["mean"]).mean(),
                best_trade=g.net.max(),
                worst_trade=g.net.min(),
                pnl_ex_best=g.net.sum() - g.net.max(),
            )
        )
    b = pd.read_csv(root / "leaderboard.csv").merge(
        pd.DataFrame(rows), on=["strategy", "mode"], how="left"
    )
    csv(root / "profitability_leaderboard.csv", b)
    a = t.groupby(
        [
            "strategy",
            "mode",
            "rule",
            "symbol",
            "instrument",
            "target",
            "confidence_band",
        ],
        as_index=False,
    ).agg(trades=("net", "size"), net=("net", "sum"), costs=("fees", "sum"))
    a["catalyst"] = "earnings release"
    csv(root / "attribution.csv", a)


if __name__ == "__main__":
    main(OUT)
