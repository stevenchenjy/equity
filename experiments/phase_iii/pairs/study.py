"""Annual cross-sectional distance selection and daily bank spread convergence."""

import argparse
from itertools import combinations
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
    Market,
    block_test,
    fit_factors,
    metrics,
    read_dates,
    references,
    return_panel,
    save,
    selection_risk,
    simulate,
)

SPEC = PROTOCOL["pairs"]


def bank_prices():
    old = read_dates(PHASE2 / "equities/data/prices.csv.gz")
    new = read_dates(PHASE2 / "equities/reserved/data/price_checks.csv.gz").pivot(
        columns="symbol", values="adjclose"
    )
    if old.index[-1] != new.index[0] or set(old) != set(new):
        raise ValueError("missing bridge or bank")
    return pd.concat(
        [old, new.iloc[1:] * (old.iloc[-1] / new.iloc[0])], verify_integrity=True
    )


def select_pairs(past):
    if len(past) != SPEC["formation_sessions"] or past.isna().any().any():
        raise ValueError("invalid formation history")
    norm = past / past.iloc[0]
    pool = []
    for a, b in combinations(norm, 2):
        spread = norm[a] - norm[b]
        pool.append(
            dict(
                a=a,
                b=b,
                distance=(spread**2).mean(),
                mu=spread.mean(),
                sd=spread.std(),
                a_base=past[a].iloc[0],
                b_base=past[b].iloc[0],
            )
        )
    used = set()
    selected = []
    for row in sorted(pool, key=lambda x: (x["distance"], x["a"], x["b"])):
        names = {row["a"], row["b"]}
        if not used.intersection(names) and len(selected) < SPEC["max_disjoint_pairs"]:
            used.update(names)
            selected.append(row)
    return selected, pool


def signals(prices, threshold):
    targets = pd.DataFrame(np.nan, index=prices.index, columns=prices.columns)
    formation, events = [], []
    for year in SPEC["years"]:
        dates = prices.loc[str(year)].index
        past = prices.loc[prices.index < dates[0]].tail(SPEC["formation_sessions"])
        pairs, pool = select_pairs(past)
        selected = {(pair["a"], pair["b"]) for pair in pairs}
        formation.extend(
            dict(
                **p,
                year=year,
                formation_first=past.index[0],
                formation_last=past.index[-1],
                selected=(p["a"], p["b"]) in selected,
            )
            for p in pool
        )
        sides = [0] * len(pairs)
        for date in dates:
            old = sides.copy()
            weight = pd.Series(0.0, index=prices.columns)
            for i, p in enumerate(pairs):
                a, b = p["a"], p["b"]
                z = (
                    prices.at[date, a] / p["a_base"]
                    - prices.at[date, b] / p["b_base"]
                    - p["mu"]
                ) / p["sd"]
                side = sides[i]
                # Reset before the final close of each completed calendar year.
                if year < SPEC["years"][-1] and date >= dates[-2]:
                    side = 0
                elif side and side * z >= 0:
                    side = 0
                elif not side and abs(z) >= threshold:
                    side = -int(np.sign(z))
                if side != sides[i]:
                    events.append(
                        dict(
                            year=year,
                            date=date,
                            a=a,
                            b=b,
                            z=z,
                            new_long_a=side,
                            threshold=threshold,
                        )
                    )
                sides[i] = side
                weight[a] = side / (2 * len(pairs))
                weight[b] = -weight[a]
            if sides != old or date == dates[0]:
                targets.loc[date] = weight
    return targets, pd.DataFrame(formation), pd.DataFrame(events)


def label(z):
    return f"pairs_z{round(10 * z)}"


def terms(symbols, adverse):
    return {
        **CFG["engine"],
        "commission_bps": 2 if adverse else 1,
        "half_spread_bps": 8 if adverse else 2,
        "slippage_bps": 10 if adverse else 2,
        "short_borrow_bps": 500 if adverse else 150,
        "shortable": list(symbols),
    }


def bank_metrics(account, refs, fee):
    row = metrics(account, refs, fee)
    weights = account[0].iloc[1:].filter(regex="^weight_")
    shock = -0.35 * weights.sum(axis=1)
    gross_after = 0.65 * weights.abs().sum(axis=1)
    row.update(
        worst_static_shock=shock.min(),
        avg_static_shock=shock.mean(),
        static_shock_margin_days=int(
            ((1 + shock) < fee["maintenance_margin"] * gross_after).sum()
        ),
        worst_single_name_35pct_move=-0.35 * weights.abs().max(axis=1).max(),
    )
    return row


def run(out):
    market = Market(CFG["reserved"][1])
    prices = bank_prices()
    index = market.index("2017-01-01", CFG["reserved"][1])
    if not index.equals(prices.loc[index[0] :].index):
        raise ValueError("bank and market sessions differ")
    panel = return_panel(
        {k: market.account(k, index) for k in ("cash", "spy", "qqq", "tqqq")}
    )
    refs = references(panel)
    stat_rows, books, tape, event_rows, annual, targets = [], [], [], [], [], {}
    for z in SPEC["entry_z"]:
        key = label(z)
        target, formation, events = signals(prices, z)
        targets[key] = target
        event_rows.append(events)
        for case in ("base", "adverse", "unavailable_locates"):
            fee = terms(prices.columns, case == "adverse")
            target_case = target if case != "unavailable_locates" else target * 0
            a = simulate(
                prices.loc[index], target_case.loc[index], market.rates.loc[index], fee
            )
            stat_rows.append(
                dict(strategy=key, case=case, **bank_metrics(a, refs, fee))
            )
            if case == "base":
                panel[key] = a[0].daily_return.iloc[1:]
                books.append(a[0].reset_index().assign(strategy=key))
                tape.append(a[1].assign(strategy=key))
        for yr in SPEC["years"]:
            ix = market.index(f"{yr}-01-01", min(f"{yr}-12-31", CFG["reserved"][1]))
            annual_acc = simulate(
                prices.loc[ix],
                target.loc[ix],
                market.rates.loc[ix],
                terms(prices.columns, False),
            )
            r = annual_acc[0].daily_return.iloc[1:]
            excess = r - panel.cash.reindex(r.index)
            annual.append(
                dict(
                    year=yr,
                    strategy=key,
                    total_return=(1 + r).prod() - 1,
                    growth_over_cash=np.log1p(r).sum()
                    - np.log1p(panel.cash.loc[r.index]).sum(),
                    sharpe=np.sqrt(252) * excess.mean() / excess.std(),
                )
            )
    scores = pd.DataFrame(annual)
    nested = []
    for year in SPEC["years"][3:]:
        inner = scores[scores.year.between(year - 3, year - 1)]
        selected = (
            inner.groupby("strategy")
            .growth_over_cash.mean()
            .sort_values(ascending=False, kind="stable")
            .index[0]
        )
        outer = scores[(scores.year == year) & (scores.strategy == selected)].iloc[0]
        nested.append(
            dict(
                outer_year=year,
                first_inner=year - 3,
                last_inner=year - 1,
                winner=selected,
                total_return=outer.total_return,
                active_log_growth=outer.growth_over_cash,
            )
        )
    keys = list(targets)
    differences = panel[keys].sub(panel.cash, axis=0)
    dsr, pbo = selection_risk(differences, additional_counts=())
    output = {
        "metrics": pd.DataFrame(stat_rows),
        "formation": formation,
        "events": pd.concat(event_rows),
        "annual_candidates": scores,
        "walk_forward": pd.DataFrame(nested),
        "dsr": dsr,
        "pbo": pbo,
        "bootstrap": block_test(differences, 20),
        "factor_attribution": fit_factors(panel[keys]),
        "daily.csv.gz": pd.concat(books),
        "executions.csv.gz": pd.concat(tape),
    }
    for name, frame in output.items():
        save(frame, out / (name if name.endswith(".gz") else name + ".csv"))
    save(panel, out / "returns.csv.gz", index=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--out", type=Path, default=Path(__file__).resolve().parent / "results"
    )
    run(parser.parse_args().out)
