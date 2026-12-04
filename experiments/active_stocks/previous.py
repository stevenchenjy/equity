"""Consolidate archived result rows, identifiers and provenance without cross-period ranking."""

import csv
import gzip
import hashlib
import json
import numpy as np
import pandas as pd
from market import EX
from archive_metrics import enrich_common
from study import dump

PHASES = dict(
    multi_strategy="I",
    phase_ii="II",
    phase_iii="III",
    phase_iv="IV",
    phase_v="V",
    phase_vi="VI",
)
IDS = (
    "strategy",
    "id",
    "method",
    "portfolio",
    "series",
    "profile",
    "rule",
    "signal",
    "winner",
    "identifier",
    "product",
    "book",
    "model",
    "architecture",
    "instrument",
    "package",
    "feature",
    "hypothesis",
    "state",
    "opportunity_id",
    "construction",
    "name",
    "cohort",
    "portfolio_id",
    "series",
)
CONTEXT = (
    "start",
    "end",
    "period",
    "case",
    "window",
    "capital",
    "units",
    "bps",
    "profile",
    "policy",
    "path",
    "basis",
    "exposure_case",
    "implementation",
    "cohort",
    "rule",
    "scale",
    "scenario",
    "band",
    "excluded",
    "regime",
    "mode",
    "year",
    "outer_year",
    "horizon",
    "allocation",
    "selection_group",
    "start_date",
    "test",
    "cost_case",
    "instrument",
    "target",
    "hypothesis",
    "underlying_shock",
    "spot_shock",
    "iv_assumption",
    "elapsed_days",
    "direction",
    "symbol",
    "opportunity_id",
    "fractional",
    "first",
    "last",
    "term",
    "variant",
    "form",
    "scope",
)


def get(r, *cols):
    return next((r[c] for c in cols if c in r and pd.notna(r[c])), None)


def label(path):
    if any(
        k in path
        for k in [
            "shadow_demo",
            "fixture",
            "stress",
            "scenarios",
            "path_comparisons",
            "synthetic",
            "theoretical",
        ]
    ):
        return "scenario or stress"
    if "reserved" in path:
        return "previously reserved, now examined"
    if (
        "/test/" in path
        or "/validation/" in path
        or "nested/" in path
        or "walk_forward" in path
    ):
        return "archived temporal test or validation"
    return "reused historical or descriptive window"


def main():
    rows = []
    inventory = []
    registered = []
    for root, phase in PHASES.items():
        for f in sorted((EX / root).rglob("*")):
            if not f.is_file() or "__pycache__" in f.parts:
                continue
            rel = str(f.relative_to(EX))
            size = f.stat().st_size
            rec = dict(
                phase=phase,
                source=rel,
                bytes=size,
                sha256=hashlib.sha256(f.read_bytes()).hexdigest(),
            )
            inventory.append(rec)
            if not f.name.endswith((".csv", ".csv.gz")):
                continue
            with gzip.open(f, "rt") if f.suffix == ".gz" else f.open() as handle:
                reader = csv.reader(handle)
                fields = next(reader, [])
                rec.update(columns="|".join(fields), data_rows=sum(1 for _ in reader))
            if f.suffix == ".gz" or (
                "results" not in f.parts
                and rel != "multi_strategy/options_model/stress.csv"
            ):
                continue
            if not (
                rel == "multi_strategy/options_model/stress.csv"
                or set(fields)
                & {
                    "total_return",
                    "net_total",
                    "cagr",
                    "cagr_252",
                    "terminal_return",
                    "return_net",
                }
                or f.name
                in (
                    "entry_summary.csv",
                    "published_legs.csv",
                    "countries_regions.csv",
                    "instrument_comparisons.csv",
                    "shadow_demo_daily.csv",
                    "scenario_payoffs.csv",
                    "capital_funded.csv",
                    "primary.csv",
                    "signal_increment.csv",
                    "japan_time_sensitivity.csv",
                    "environment.csv",
                    "company_horizons.csv",
                    "sizing_fixture.csv",
                    "factor_attribution.csv",
                    "theoretical_spreads.csv",
                    "cash_hurdles.csv",
                )
            ):
                continue
            table = pd.read_csv(f)
            if f.name == "shadow_demo_daily.csv":
                for book, g in table.groupby("book"):
                    nav = g.nav.to_numpy()
                    ret = nav[-1] / nav[0] - 1
                    rows.append(
                        dict(
                            phase=phase,
                            strategy=book,
                            source=rel,
                            evidence="synthetic integration fixture",
                            starting_capital=nav[0],
                            ending_capital=nav[-1],
                            net_profit=nav[-1] - nav[0],
                            total_return=ret,
                            max_drawdown=abs(min(nav / np.maximum.accumulate(nav) - 1)),
                            source_row="group " + str(book),
                        )
                    )
                continue
            lotstats = {}
            if "phase_iii/stocks/results/" in rel and f.name.endswith("metrics.csv"):
                prefix = f.name.replace("metrics.csv", "")
                lots = pd.read_csv(f.with_name(prefix + "closed_lots.csv.gz"))
                for strategy, subset in lots.groupby("strategy"):
                    for period, block in [
                        ("full", subset),
                        *list(subset.groupby(subset.exit_date.str[:4])),
                    ]:
                        pnl = block.net_pnl
                        lotstats[strategy, str(period)] = dict(
                            trades=len(block),
                            win_rate=(pnl > 0).mean(),
                            profit_factor=pnl[pnl > 0].sum() / -pnl[pnl < 0].sum()
                            if (pnl < 0).any()
                            else np.nan,
                            average_holding_days=block.holding_days.mean(),
                        )
            for i, r in table.iterrows():
                sid = get(r, *IDS) or f.stem
                tags = {k: str(r[k]) for k in CONTEXT if k in r and pd.notna(r[k])}
                total = get(
                    r,
                    "total_return",
                    "net_total",
                    "return_net",
                    "terminal_return",
                    "total",
                )
                cap = get(r, "capital")
                # Full engine runs reset to protocol capital. Annual slices, index series,
                # normalized common-date windows and short samples use each source's basis.
                if cap is None and (
                    (
                        "closed_lots" in r
                        and f.name
                        in (
                            "metrics.csv",
                            "cost_stress.csv",
                            "no_borrow_available.csv",
                            "adverse_metrics.csv",
                        )
                        and root in ("multi_strategy", "phase_ii", "phase_iii")
                        and "/derivatives/" not in rel
                    )
                    or (
                        root == "phase_iii"
                        and "/stocks/" in rel
                        and f.name.endswith("metrics.csv")
                        and str(r.get("period", "full")) == "full"
                    )
                    or f.name == "profile_replay.csv"
                ):
                    cap = 100000.0
                if f.name == "japan_metrics.csv" and sid != "topix_etf_nav":
                    cap = 100000.0
                gross = get(
                    r,
                    "avg_funded_gross",
                    "mean_gross",
                    "avg_gross",
                    "mean_effective_exposure",
                    "mean_invested",
                )
                dd = get(r, "max_drawdown", "max_drawdown_common_closes", "drawdown")
                res = dict(
                    phase=phase,
                    strategy=sid,
                    source=rel,
                    source_row=i + 2,
                    context=json.dumps(tags, sort_keys=True),
                    evidence=label(rel),
                    starting_capital=cap,
                    ending_capital=cap * (1 + total)
                    if total is not None and cap is not None
                    else None,
                    net_profit=cap * total
                    if total is not None and cap is not None
                    else None,
                    total_return=total,
                    cagr=get(r, "cagr", "cagr_252"),
                    max_drawdown=abs(dd) if dd is not None else None,
                    sharpe=get(r, "sharpe"),
                    sortino=get(r, "sortino"),
                    trades=get(r, "closed_lots", "fills"),
                    win_rate=get(r, "lot_win_rate"),
                    profit_factor=get(r, "lot_profit_factor"),
                    average_holding_days=get(r, "lot_mean_hold_days"),
                    mean_gross=gross,
                    lookthrough_gross=get(
                        r, "mean_lookthrough_gross", "avg_lookthrough_gross"
                    ),
                    execution_cost=get(
                        r,
                        "execution_cost_usd",
                        "total_transaction_cost",
                        "transaction_cost",
                        "total_cost_dollars",
                        "trading_cost_dollars",
                        "trading_cost_usd",
                    ),
                    annual_cost_bps=get(r, "annual_cost_bps"),
                    financing=get(r, "financing_usd", "total_financing", "financing"),
                    borrow=get(
                        r, "borrow_usd", "borrow_cost", "total_borrow", "borrow"
                    ),
                    out_of_sample=label(rel)
                    if "temporal" in label(rel) or "reserved" in label(rel)
                    else None,
                    currency="JPY"
                    if "japan" in rel
                    else ("USD" if cap is not None else None),
                    source_metric=get(
                        r,
                        "mean_return",
                        "expected_net_payoff_usd",
                        "pnl_usd",
                        "pnl",
                        "mean_partial_rank_ic",
                        "mse",
                        "portfolio_vol",
                        "alpha_arithmetic_ann",
                        "estimate",
                        "annual_mean",
                        "total",
                        "terminal_return",
                    ),
                    source_metric_name=next(
                        (
                            x
                            for x in (
                                "mean_return",
                                "expected_net_payoff_usd",
                                "pnl_usd",
                                "pnl",
                                "mean_partial_rank_ic",
                                "mse",
                                "portfolio_vol",
                                "alpha_arithmetic_ann",
                                "estimate",
                                "annual_mean",
                                "total",
                                "terminal_return",
                            )
                            if x in r
                        ),
                        None,
                    ),
                )
                res.update(lotstats.get((sid, str(r.get("period", "full"))), {}))
                if f.name == "leaderboard.csv" and root == "phase_iii":
                    enrich_common(res, r["source"], r, "carry_in" in rel)
                if (
                    "selection_group" in r
                    and pd.notna(r["selection_group"])
                    and f.name == "metrics.csv"
                ):
                    rows.append(
                        {
                            **res,
                            "strategy": r.selection_group,
                            "context": json.dumps(
                                {**tags, "selected_rule": str(sid)}, sort_keys=True
                            ),
                        }
                    )
                rows.append(res)
    for f, key, phase in [
        ("phase_iv/evidence/historical_registry.csv", "identifier", None),
        ("phase_iii/hypotheses.csv", "id", "III"),
        ("phase_iv/evidence/phase_iv_registry.csv", "id", "IV"),
        ("phase_v/evidence/phase_v_registry.csv", "id", "V"),
    ]:
        for i, r in pd.read_csv(EX / f).iterrows():
            row = dict(
                phase=phase or r.origin,
                strategy=r[key],
                source=f,
                source_row=i + 2,
                evidence="registry",
                context=get(r, "study_status", "assessment", "decision", "design"),
                related_result=get(r, "evidence", "results", "source_path"),
            )
            registered.append(row)
    for b, x in json.loads((EX / "phase_vi/configs/shadow.json").read_text())[
        "portfolios"
    ].items():
        registered.append(
            dict(
                phase="VI",
                strategy=x["id"],
                source="phase_vi/configs/shadow.json",
                context=x["rule"],
                evidence="prospective registration",
            )
        )
    # Overlapping ranked stock cohorts have no standalone account capital.
    cohorts = pd.read_csv(EX / "phase_v/hybrid/results/ranked_sleeves.csv.gz")
    for (model, horizon), g in cohorts.groupby(["model", "horizon"]):
        rows.append(
            dict(
                phase="V",
                strategy=model,
                context=f"{horizon}-session forward outcome",
                evidence="overlapping dated stock cohorts",
                source="phase_v/hybrid/results/ranked_sleeves.csv.gz",
                source_row="group",
                source_metric=g.top6_net.mean(),
                source_metric_name="mean cohort net return",
            )
        )
    rows += registered
    # Audit labels independently across every archived result table, including
    # compressed daily ledgers. Published model and benchmark IDs sometimes differ
    # from their registry names or from the constituent rule chosen in a nested fold.
    keys = (
        "strategy",
        "method",
        "profile",
        "package",
        "rule",
        "portfolio",
        "series",
        "model",
        "book",
        "selection_group",
        "product",
        "implementation",
    )
    referenced = {(r["phase"], str(r["strategy"])) for r in rows}
    coverage = []
    for rec in inventory:
        source = rec["source"]
        cols = set(rec.get("columns", "").split("|")).intersection(keys)
        if "/results/" not in source or not cols:
            continue
        for k, series in pd.read_csv(EX / source, usecols=sorted(cols)).items():
            for symbol, count in series.dropna().astype(str).value_counts().items():
                coverage.append(
                    dict(
                        phase=rec["phase"],
                        identifier=symbol,
                        field=k,
                        source=source,
                        source_rows=count,
                    )
                )
                if (rec["phase"], symbol) not in referenced:
                    rows.append(
                        dict(
                            phase=rec["phase"],
                            strategy=symbol,
                            source=source,
                            source_row=f"group by {k}",
                            context="Named archive series; consult underlying observations",
                            evidence=label(source),
                        )
                    )
                    referenced.add((rec["phase"], symbol))
    dump(pd.DataFrame(coverage), "prior_label_coverage.csv")
    df = pd.DataFrame(rows)
    df["rank_in_source_context"] = df.groupby(
        ["source", df.context.fillna("")]
    ).total_return.rank(ascending=False, method="min")
    df.loc[df.starting_capital.notna() & df.currency.isna(), "currency"] = "USD"
    df["profit_per_100k_normalized"] = df.total_return * 100000
    df["out_of_sample_total_return"] = df.total_return.where(df.out_of_sample.notna())
    df["out_of_sample_cagr"] = df.cagr.where(df.out_of_sample.notna())
    df = df.sort_values(
        ["phase", "source", "rank_in_source_context", "strategy"], na_position="last"
    )
    dump(df, "prior_leaderboard.csv")
    dump(pd.DataFrame(inventory), "prior_source_inventory.csv")
    # A compact index picks one observed source row per archive label, without selecting by profit.
    order = np.select(
        [
            df.source.str.contains("observed_2026/leaderboard.csv"),
            df.source.str.contains("/reserved/results/metrics.csv"),
            df.source.str.contains("/test/metrics.csv"),
            df.source.str.endswith("/metrics.csv"),
            df.total_return.notna(),
            df.source_metric.notna(),
        ],
        [0, 1, 2, 3, 4, 5],
        default=6,
    )
    compact = (
        df.assign(priority=order)
        .sort_values(
            ["phase", "strategy", "priority", "source", "source_row"],
            key=lambda c: c.astype(str) if c.name == "source_row" else c,
        )
        .drop_duplicates(["phase", "strategy"])
        .drop(columns="priority")
    )
    dump(compact, "prior_strategy_index.csv")
    print(
        len(rows),
        "source and register rows",
        len(inventory),
        "sources",
        len(registered),
        "register rows",
    )


if __name__ == "__main__":
    main()
