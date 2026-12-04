"""Annual expanding folds, past out-of-fold calibration, and fixed action masks."""

from collections import defaultdict
import numpy as np
import pandas as pd
from paths import CACHE, HERE, csv
from panel import HORIZONS, bars


def inputs():
    f = pd.read_csv(CACHE / "panel.csv.gz").merge(
        pd.read_csv(CACHE / "financials.csv.gz"),
        on=["accession", "symbol"],
        how="left",
        validate="one_to_one",
    )
    t = pd.read_csv(CACHE / "disclosures.csv.gz")
    f = f.merge(
        t[["accession", "organic_growth", "guidance"]],
        on="accession",
        how="left",
        validate="many_to_one",
    )
    if (CACHE / "consensus.csv.gz").exists():
        f = f.merge(
            pd.read_csv(CACHE / "consensus.csv.gz"),
            on=["accession", "symbol"],
            how="left",
            validate="one_to_one",
        )
    f["report_day"] = (
        pd.to_datetime(f.accepted, utc=True)
        .dt.tz_convert("America/New_York")
        .dt.strftime("%Y-%m-%d")
    )
    rev = pd.read_csv(HERE / "revenue_sample.csv")
    rev["report_day"] = pd.to_datetime(rev.report_day).dt.strftime("%Y-%m-%d")
    f = f.merge(
        rev[["symbol", "report_day", "revenue_surprise"]],
        on=["symbol", "report_day"],
        validate="many_to_one",
        how="left",
    )
    return f


def actions(f):
    return {
        "earnings": (1, (f.move > 0) & (f.rvol > 1)),
        "relative_volume": (1, (f.rvol > 2) & (f.move > 0)),
        "gap_continuation": (1, (f.gap > 0.02) & (f.move > f.gap)),
        "gap_reversal": (1, (f.gap < -0.02) & (f.move > f.gap)),
        "breakout": (1, f.breakout > 0),
        "momentum": (1, (f.pre > 0.05) & (f.relative > 0)),
        "stat_reversal": (1, f.relative < -2 * f.vol),
        "bearish": (-1, (f.move < 0) & (f.relative < 0) & (f.rvol > 1)),
    }


def design(f):
    vs = {
        "reaction": f.move / f.vol.clip(lower=0.005),
        "sector_excess": f.relative / f.vol.clip(lower=0.005),
        "gap": f.gap,
        "rvol": np.log1p(f.rvol),
        "pre": f.pre,
        "market": f.market,
        "vol": f.vol,
        "liquidity": np.log(f.adv),
        "valuation": f.earnings_yield,
        "eps": f.eps_seasonal,
        "sales": f.sales_seasonal,
        "cash": f.cash_seasonal,
        # Selectively recovered issuer text and vendor consensus are diagnostics only.
        "high_volume_reaction": (f.rvol >= 2) * f.relative,
        "bear_market_reaction": (f.market < 0) * f.relative,
    }
    return pd.DataFrame(vs)


def train_predict(x, train, test, y):
    xt = x[train]
    valid = np.isfinite(xt)
    cnt = valid.sum(axis=0)
    m = np.divide(
        np.where(valid, xt, 0).sum(axis=0), cnt, out=np.zeros(x.shape[1]), where=cnt > 0
    )
    std = np.sqrt(
        np.divide(
            np.where(valid, (xt - m) ** 2, 0).sum(axis=0),
            cnt,
            out=np.ones(x.shape[1]),
            where=cnt > 0,
        )
    )

    def matrix(arr):
        v = np.isfinite(arr)
        return np.c_[
            np.ones(len(arr)),
            np.where(v, np.clip((arr - m) / np.maximum(0.0001, std), -4, 4), 0),
            ~v,
        ]

    xx = matrix(xt)
    zz = matrix(x[test])
    reg = np.eye(xx.shape[1]) * max(40, len(xt) * 0.04)
    reg[0, 0] = 0
    yy = np.c_[np.clip(y, -0.5, 0.5), y > 0]
    co = np.linalg.solve(
        np.einsum("ni,nj->ij", xx, xx) + reg, np.einsum("ni,nj->ij", xx, yy)
    )
    pred = np.einsum("ni,ij->nj", zz, co)
    res = y - np.einsum("ni,i->n", xx, co[:, 0])
    if not np.isfinite(pred).all() or not np.isfinite(res).all():
        raise ValueError("nonfinite fit or forecast")
    return pred[:, 0], np.clip(pred[:, 1], 0.01, 0.99), np.quantile(res, 0.05)


def run(f, root):
    cal = bars("SPY").index
    x = design(f).to_numpy(float)
    masks = actions(f)
    ar = f[["r" + str(k) for k in range(1, 21)]].to_numpy()
    cum = np.cumprod(1 + ar, axis=1) - 1
    yr = pd.to_datetime(f.entry).dt.year.to_numpy()
    ii = f.i.to_numpy()
    px = f.entry_close.to_numpy()
    forecasts = []
    const = {}
    oof = defaultdict(list)
    book = defaultdict(dict)
    best = defaultdict(dict)
    for year in range(2022, 2027):
        cutoff = cal.searchsorted(f"{year}-01-01")
        for h in HORIZONS:
            for side in (1, -1):
                gross = cum[:, h - 1]
                cost = (
                    0.001 * (2 + np.maximum(-1, gross))
                    + 0.01 / 290
                    + 0.000006 / np.maximum(px, 0.01)
                    + (h * 7 / 5 * 0.10 / 365 if side < 0 else 0)
                )
                y = side * gross - cost
                tr = (ii + h < cutoff) & np.isfinite(y) & (px > 0)
                te = yr == year
                if tr.sum() < 100 or not te.any():
                    continue
                mu, prob, qres = train_predict(x, tr, te, y[tr])
                ids = np.flatnonzero(te)
                old = oof[h, side]
                baseline_y = y[tr].mean()
                baseline_win = (y[tr] > 0).mean()
                cm = mu.copy()
                cp = prob.copy()
                down = mu + qres
                bands = np.full(len(mu), -1)
                if old:
                    past = pd.concat(old, ignore_index=True)
                    past = past[(past.end < cutoff) & past.actual.notna()]
                    if len(past) >= 100:
                        bounds = np.quantile(past.raw, [0.2, 0.4, 0.6, 0.8])
                        bins = np.searchsorted(bounds, past.raw)
                        bands = np.searchsorted(bounds, mu)
                        for b in range(5):
                            sub = past[bins == b]
                            mask = bands == b
                            if len(sub) >= 30:
                                cm[mask] = (
                                    0.5 * mu[mask]
                                    + 0.5 * sub.actual.clip(-0.5, 0.5).mean()
                                )
                                cp[mask] = (
                                    0.5 * prob[mask] + 0.5 * (sub.actual > 0).mean()
                                )
                                down[mask] = cm[mask] + (sub.actual - sub.raw).quantile(
                                    0.05
                                )
                df = pd.DataFrame(
                    dict(
                        idx=ids,
                        i=ii[te],
                        end=ii[te] + h,
                        year=year,
                        hold=h,
                        side=side,
                        raw=mu,
                        mean=cm,
                        prob_raw=prob,
                        prob=cp,
                        downside=down,
                        band=bands,
                        base_mean=baseline_y,
                        base_win=baseline_win,
                        actual=y[te],
                        cost_pred=0.002
                        + 0.01 / 290
                        + 0.000006 / f.price.to_numpy()[te]
                        + (h * 7 / 5 * 0.10 / 365 if side < 0 else 0),
                        cost_realized=cost[te],
                    )
                )
                oof[h, side].append(df)
                if year < 2024:
                    continue
                forecasts.append(df)
                for rule, (sgn, mask) in masks.items():
                    if sgn != side:
                        continue
                    avail = mask.to_numpy()[te]
                    ruletr = tr & mask.to_numpy()
                    n = ruletr.sum()
                    if n < 50:
                        continue
                    # Conditional rule effect is an incremental residual, estimated on past data only.
                    in_mu, _, _ = train_predict(x, tr, ruletr, y[tr])
                    adjustment = (
                        np.mean(np.clip(y[ruletr] - in_mu, -0.3, 0.3)) * n / (n + 100)
                    )
                    pick = df[avail].copy()
                    pick["rule"] = rule
                    pick["score"] = (pick["mean"] + adjustment) / h
                    pick = (
                        pick[pick.score > 0]
                        .sort_values(
                            ["i", "score", "idx"], ascending=[True, False, True]
                        )
                        .drop_duplicates("i")
                    )
                    for r in pick.itertuples():
                        item = (r.score, rule, -h, -r.idx)
                        for profile in (
                            ["adaptive_cash", "adaptive_two_sided"]
                            if side == 1
                            else ["adaptive_two_sided"]
                        ):
                            if item > best[profile].get(r.i, (-np.inf, "", 0, 0)):
                                best[profile][r.i] = item
                                book[profile][r.i] = (r.idx, h, side, rule, r.band)
    allf = pd.concat(forecasts, ignore_index=True)
    csv(root / "forecasts.csv.gz", allf)
    return book, allf
