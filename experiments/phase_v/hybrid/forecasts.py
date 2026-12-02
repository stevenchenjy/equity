"""Fixed expanding forecast comparisons, horizon labels and block uncertainty."""

import numpy as np
import pandas as pd
from panel import BASE, FEATURES, HORIZONS

MODELS = {"base": [], "fund": ["fund"], "quant": ["quant"], "both": ["fund", "quant"]}


def net_return(gross, cost):
    return (1 + gross) * (1 - cost) / (1 + cost) - 1


def blocks(x, length=12, sided="positive", dates=None, draws=3999):
    x = np.asarray(x, dtype=float)
    if dates is not None and len(x):
        chronological = pd.Series(x, index=pd.DatetimeIndex(dates).to_period("M"))
        x = chronological.reindex(
            pd.period_range(
                chronological.index.min(), chronological.index.max(), freq="M"
            )
        ).to_numpy()
    if np.isfinite(x).sum() < max(8, length + 1):
        return np.nan, np.nan, np.nan
    rng = np.random.default_rng(51202)
    starts = rng.integers(0, len(x), size=(draws, int(np.ceil(len(x) / length))))
    ix = ((starts[:, :, None] + np.arange(length)) % len(x)).reshape(draws, -1)[
        :, : len(x)
    ]
    vals = x[ix]
    num_valid = np.isfinite(vals).sum(axis=1)
    boot = np.nansum(vals, axis=1)[num_valid > 0] / num_valid[num_valid > 0]
    observed = np.nanmean(x)
    centered = boot - observed
    count = (
        (centered >= observed).sum()
        if sided == "positive"
        else (abs(centered) >= abs(observed)).sum()
    )
    return *np.quantile(boot, [0.025, 0.975]), (1 + count) / (len(boot) + 1)


def weighted_loss_blocks(delta, dates):
    """Moving calendar-month blocks retain each accession's unit weight inside each draw."""
    if delta.empty:
        return np.nan, np.nan, np.nan
    months = dates.dt.to_period("M")
    grouped = delta.groupby(months).agg(["sum", "count"])
    grouped = grouped.reindex(
        pd.period_range(months.min(), months.max(), freq="M"), fill_value=0
    )
    n = len(grouped)
    if n <= 12 or (grouped["count"] > 0).sum() < 8:
        return np.nan, np.nan, np.nan
    rng = np.random.default_rng(51202)
    starts = rng.integers(0, n, size=(3999, int(np.ceil(n / 12))))
    ix = ((starts[:, :, None] + np.arange(12)) % n).reshape(3999, -1)[:, :n]
    count = grouped["count"].to_numpy()[ix].sum(axis=1)
    total = grouped["sum"].to_numpy()[ix].sum(axis=1)
    boot = total[count > 0] / count[count > 0]
    obs = delta.mean()
    return *np.quantile(boot, [0.025, 0.975]), (1 + ((boot - obs) >= obs).sum()) / (
        1 + len(boot)
    )


def holm(p):
    vals = pd.Series(p, dtype=float)
    v = vals.dropna().sort_values()
    out = pd.Series(np.nan, index=vals.index)
    out.loc[v.index] = (v * np.arange(len(v), 0, -1)).cummax().clip(upper=1)
    return out


def design(f, extra):
    feats = BASE + extra
    ranked = f.groupby("decision")[feats].rank(pct=True) - 0.5
    return np.column_stack(
        [
            np.ones(len(f)),
            pd.get_dummies(f.sector, dtype=float, drop_first=True).values,
            ranked.fillna(0).values,
            ranked.isna().astype(float).values,
        ]
    )


def finite_dot(left, right):
    """Multiply bounded forecast arrays and fail closed on invalid inputs or output."""
    if not np.isfinite(left).all() or not np.isfinite(right).all():
        raise ValueError("Nonfinite forecast operand")
    # NumPy 1.26's matmul ufunc on Apple Accelerate raises invalid floating-point
    # flags even for small finite arrays. dot computes the same BLAS contraction.
    product = np.dot(left, right)
    if not np.isfinite(product).all():
        raise FloatingPointError("Nonfinite forecast dot product")
    return product


def fit(x, y, weights):
    if not np.isfinite(weights).all() or not (weights > 0).all():
        raise ValueError("Forecast training weights must be finite and positive")
    penalty = np.eye(x.shape[1])
    penalty[0, 0] = 0
    with np.errstate(over="raise", invalid="raise"):
        weighted_transpose = (x * weights[:, None]).T
        gram = finite_dot(weighted_transpose, x) + penalty
        target = finite_dot(weighted_transpose, y)
    coefficients = np.linalg.solve(gram, target)
    if not np.isfinite(coefficients).all():
        raise FloatingPointError("Nonfinite forecast coefficients")
    return coefficients


def fold_plan(f, field, when, year):
    start = f.loc[f.decision.dt.year.eq(year), "decision"].min()
    train = f.decision.lt(start) & pd.to_datetime(f[when]).lt(start) & f[field].notna()
    test = f.decision.dt.year.eq(year) & f[field].notna()
    return start, train, test


def predict(f):
    pred = []
    info = []
    for h in list(HORIZONS) + ["quarter", "annual"]:
        corporate = h in ["quarter", "annual"]
        label = h + "_target" if corporate else "ret_" + h
        known = h + "_public_session" if corporate else "exit_" + h
        y = (
            f[label]
            if corporate
            else f[label] - f.groupby("decision")[label].transform("mean")
        )
        for year in [2024, 2025, 2026]:
            start, tr, te = fold_plan(f, label, known, year)
            if not tr.any() or not te.any():
                continue
            data = (
                f.loc[te, ["symbol", "decision", "sector", "quality", label, known]]
                .rename(columns={label: "actual", known: "label_known"})
                .copy()
            )
            data["horizon"] = h
            data["fold"] = year
            if corporate:
                acc = h + "_target_accession"
                data["accession"] = f.loc[te, acc]
                weights = 1 / f[tr].groupby(["symbol", acc])[acc].transform("size")
            else:
                data["sector_return"] = f.loc[te, "sector_ret_" + h]
                data["cash_return"] = f.loc[te, "cash_" + h]
                weights = 30 / f[tr].groupby("decision").decision.transform("size")
            for model, extra in MODELS.items():
                x = design(f, extra)
                coef = fit(x[tr], y[tr].to_numpy(), weights.to_numpy())
                data[model] = finite_dot(x[te], coef)
            pred.append(data)
            info.append(
                dict(
                    horizon=h,
                    fold=year,
                    train_start=f.loc[tr, "decision"].min(),
                    last_training_label=pd.to_datetime(f.loc[tr, known]).max(),
                    test_start=start,
                    train_rows=tr.sum(),
                    train_decisions=f.loc[tr, "decision"].nunique(),
                    test_rows=te.sum(),
                    test_decisions=data.decision.nunique(),
                    unique_train_targets=f.loc[tr, h + "_target_accession"].nunique()
                    if corporate
                    else np.nan,
                )
            )
    return pd.concat(pred, ignore_index=True), pd.DataFrame(info)


def returns_tables(p):
    dates = []
    for (day, h), g in p[p.horizon.isin(HORIZONS)].groupby(
        ["decision", "horizon"], sort=True
    ):
        if len(g) != 30:
            raise ValueError((day, h, len(g)))
        for model in MODELS:
            chosen = g.sort_values([model, "symbol"], ascending=[False, True]).head(6)
            gross = chosen.actual.mean()
            control = net_return(g.actual.mean(), 0.0005)
            sec = net_return(chosen.sector_return.mean(), 0.0005)
            dates.append(
                dict(
                    decision=day,
                    horizon=h,
                    model=model,
                    selected=" ".join(chosen.symbol),
                    top6_gross=gross,
                    top6_net=net_return(gross, 0.0005),
                    top6_stress=net_return(gross, 0.002),
                    universe_net=control,
                    sector_net=sec,
                    cash=g.cash_return.mean(),
                    rank_ic=g[model].rank().corr(g.actual.rank()),
                    top6_vs_universe=net_return(gross, 0.0005) - control,
                    top6_vs_sector=net_return(gross, 0.0005) - sec,
                    top6_vs_cash=net_return(gross, 0.0005) - g.cash_return.mean(),
                )
            )
    z = pd.DataFrame(dates)
    baseline = z[z.model.eq("base")][["decision", "horizon", "top6_net"]].rename(
        columns={"top6_net": "base_net"}
    )
    z = z.merge(baseline, on=["decision", "horizon"], validate="m:1")
    z["top6_vs_base"] = z.top6_net - z.base_net
    out = []
    for (h, model), g in z.groupby(["horizon", "model"]):
        row = g.select_dtypes("number").mean().to_dict()
        for var in [
            "top6_vs_base",
            "top6_vs_sector",
            "top6_vs_universe",
            "top6_vs_cash",
        ]:
            row[var + "_lo"], row[var + "_hi"], row[var + "_descriptive_p"] = blocks(
                g[var], 12
            )
        out.append(
            dict(
                horizon=h,
                model=model,
                decisions=len(g),
                start=g.decision.min(),
                finish=g.decision.max(),
                **row,
            )
        )
    return z, pd.DataFrame(out)


def company_tables(p, f):
    # Earliest annual-out-of-time forecast for each realized accession. Counts before dedup retained.
    groups = []
    corp = p[p.horizon.isin(["quarter", "annual"])].copy()
    exits = f[["symbol", "decision"] + ["report_due_" + h for h in HORIZONS[1:]]]
    corp = corp.merge(exits, on=["decision", "symbol"], validate="m:1")
    for kind, g in corp.groupby("horizon"):
        for arrival in ["next"] + [h for h in HORIZONS if h != "intraday"]:
            observed = (
                g
                if arrival == "next"
                else g[
                    g["report_due_" + arrival].notna()
                    & (g.label_known <= g["report_due_" + arrival])
                ]
            )
            chosen = observed.sort_values("decision").drop_duplicates(
                ["symbol", "accession"]
            )
            for model in list(MODELS) + (["prior_roa"] if kind == "annual" else []):
                view = chosen.copy()
                if model == "prior_roa":
                    view[model] = view.quality
                view = view[view[model].notna()]
                delta = (view.actual - view.base) ** 2 - (
                    view.actual - view[model]
                ) ** 2
                monthly = delta.groupby(view.decision).mean()
                lo, hi, pval = weighted_loss_blocks(delta, view.decision)
                groups.append(
                    dict(
                        target=kind,
                        within_sessions=arrival,
                        model=model,
                        eligible_predictions=len(observed),
                        unique_accessions=len(view),
                        distinct_months=view.decision.nunique(),
                        issuers=view.symbol.nunique(),
                        mse=((view[model] - view.actual) ** 2).mean(),
                        mae=(view[model] - view.actual).abs().mean(),
                        mean_bias=(view[model] - view.actual).mean(),
                        sign_accuracy=(
                            np.sign(view[model]) == np.sign(view.actual)
                        ).mean()
                        if len(view)
                        else np.nan,
                        average_paired_mse_gain=delta.mean(),
                        date_equal_mse_gain=monthly.mean(),
                        mse_gain_lo=lo,
                        mse_gain_hi=hi,
                        descriptive_p=pval,
                        rank_ic=view[model].rank().corr(view.actual.rank())
                        if len(view) >= 15
                        else np.nan,
                    )
                )
    return corp, pd.DataFrame(groups)


def partial_one(g, feature, label):
    controls = [k for k in BASE if k != feature]
    # Use raw ranks for compact evidence. A missing control is neutral with a separate flag.
    sample = g[g[[feature, label]].notna().all(axis=1)]
    if len(sample) < 15:
        return np.nan
    ranks = sample[controls].rank(pct=True)
    x = np.column_stack(
        [
            np.ones(len(sample)),
            pd.get_dummies(sample.sector, drop_first=True, dtype=float),
            ranks.fillna(0.5),
            ranks.isna().astype(float),
        ]
    )
    if len(sample) - np.linalg.matrix_rank(x) < 3:
        return np.nan
    a = sample[[feature, label]].rank(method="average").to_numpy()
    e = a - x @ np.linalg.lstsq(x, a, rcond=None)[0]
    norms = np.linalg.norm(e, axis=0)
    if np.min(norms) < 1e-7:
        return np.nan
    return e[:, 0] @ e[:, 1] / np.prod(norms)


def coarse_sign_check(observations, length):
    """Exact diagnostic under null symmetric signs of nonoverlapping complete calendar blocks."""
    if observations.empty:
        return 0, np.nan
    dated = observations.set_index(
        pd.DatetimeIndex(observations.decision).to_period("M")
    ).ic
    grid = dated.reindex(
        pd.period_range(dated.index.min(), dated.index.max(), freq="M")
    )
    chunks = []
    for i in range(0, len(grid) - length + 1, length):
        part = grid.iloc[i : i + length]
        if part.notna().sum() >= length / 2:
            chunks.append(part.mean())
    if not chunks:
        return 0, np.nan
    from itertools import product

    sums = np.array(
        [np.dot(signs, chunks) for signs in product([-1.0, 1.0], repeat=len(chunks))]
    )
    return len(chunks), np.mean(abs(sums) >= abs(sum(chunks)) - 1e-12)


def individual(f):
    f = f[f.decision.dt.year >= 2024].copy()
    dates = []
    targets = {h: "ret_" + h for h in HORIZONS}
    targets.update({"next_quarter": "quarter_target", "next_annual": "annual_target"})
    for h in HORIZONS[1:]:
        f["quarter_within_" + h] = f.quarter_target.where(
            f.quarter_public_session <= f["report_due_" + h]
        )
        targets["quarter_within_" + h] = "quarter_within_" + h
    for day, g in f.groupby("decision", sort=True):
        for target, label in targets.items():
            valid = g[label].notna()
            if valid.sum() < 15:
                continue
            for feat in FEATURES:
                ic = partial_one(g, feat, label)
                if np.isfinite(ic):
                    dates.append(dict(decision=day, target=target, feature=feat, ic=ic))
    z = pd.DataFrame(dates)
    out = []
    for target in targets:
        for feat in FEATURES:
            known = z[(z.target == target) & (z.feature == feat)]
            bl = 12 if target in ["252", "next_annual", "quarter_within_252"] else 6
            lo, hi, p = blocks(known.ic, bl, "two", dates=known.decision, draws=39999)
            count, sign_p = coarse_sign_check(known, bl)
            out.append(
                dict(
                    target=target,
                    feature=feat,
                    months=len(known),
                    mean_partial_rank_ic=known.ic.mean(),
                    lo=lo,
                    hi=hi,
                    two_sided_p=p,
                    block_months=bl,
                    nonoverlapping_blocks=count,
                    exact_block_sign_p=sign_p,
                )
            )
    t = pd.DataFrame(out)
    t["holm_all_finite"] = holm(t.two_sided_p)
    t["holm_block_sign"] = holm(t.exact_block_sign_p)
    return z, t
