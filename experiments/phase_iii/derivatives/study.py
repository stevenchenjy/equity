"""Compare published option indexes and evaluate bounded, theoretical directional spreads."""

import argparse
import json
import math
from pathlib import Path
import sys

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from shared import (
    CFG,
    PHASE1,
    SCALE,
    Market,
    fit_factors,
    metrics,
    references,
    return_panel,
    save,
    simulate,
)
from sources import load
from run import dates_for

sys.path.insert(0, str(PHASE1 / "options_model"))
from model import put, quote

PROTOCOL = json.loads(Path(__file__).with_name("protocol.json").read_text())


def spreads():
    rows = []
    for kind, signed, short_strike in [("call", 3 * SCALE, 110), ("put", -SCALE, 90)]:
        legs = []
        for strike in (100, short_strike):
            mid, greeks = put(100, strike, 30, 0.25, 0.03, 0)
            delta = greeks[0]
            if kind == "call":
                mid += 100 - strike * math.exp(-0.03 * 30 / 365)
                delta += 1
            bid, ask = quote(
                mid, {"min_half_spread_points": 0.05, "half_spread_fraction": 0.01}
            )
            legs.append((delta, bid, ask))
        sensitivity = (legs[0][0] - legs[1][0]) * 100
        lots = math.floor(abs(signed * 100000 / (100 * sensitivity)))
        debit = lots * ((legs[0][2] - legs[1][1]) * 100 + 2)
        if debit > 100000:
            raise ValueError("spread collateral unavailable")
        for shock in (-0.30, -0.1, 0.0, 0.1, 0.30):
            spot = round(100 * (1 + shock), 8)
            sign = 1 if kind == "call" else -1
            payoff = (
                lots
                * 100
                * (max(0, sign * (spot - 100)) - max(0, sign * (spot - short_strike)))
            )
            rows.append(
                dict(
                    state=kind,
                    initial_target_delta_exposure=signed,
                    contracts=lots,
                    days=30,
                    entered_delta_exposure=lots * sensitivity * 100 / 100000,
                    entry_debit=debit,
                    underlying_shock=shock,
                    terminal_payout=payoff,
                    pnl=payoff - debit,
                    simple_delta_equivalent_pnl=lots * sensitivity * 100 * shock,
                )
            )
    return pd.DataFrame(rows)


def run(out):
    market = Market(CFG["reserved"][1])
    levels = load().join(market.prices.SPY, how="inner").dropna()
    realized = market.prices.SPY.pct_change(fill_method=None).rolling(21).var() * 252
    spread = (levels.VIX / 100) ** 2 - realized.reindex(levels.index)
    weeks = levels.index.to_series().dt.to_period("W-FRI")
    weekly = weeks.ne(weeks.shift())
    signal = spread.gt(0).astype(float).where(weekly & spread.notna())
    rows = []
    tapes = []
    scores = []
    coverage = []
    for period, (start, end) in PROTOCOL["samples"].items():
        ix = dates_for(levels, start, end)
        expected = market.index(start, end)
        missing = expected.difference(ix)
        coverage.append(
            dict(
                period=period,
                first=ix[1],
                last=ix[-1],
                sessions=len(ix) - 1,
                omitted_market_sessions="|".join(str(d.date()) for d in missing),
            )
        )
        rates = market.rates.loc[ix]
        mark = levels.loc[ix]
        accounts = {}
        for name, underlying, weight in [
            ("spy", "SPY", 1),
            ("cash", "SPY", 0),
            ("put_reference", "PUT", 1),
            ("bxm_reference", "BXM", 1),
        ]:
            targets = pd.DataFrame(np.nan, index=ix, columns=[underlying])
            targets.iloc[0] = weight
            accounts[name] = simulate(mark[[underlying]], targets, rates, CFG["engine"])
        for tag, cost in [
            ("put_vix_filter", CFG["engine"]),
            ("put_vix_filter_adverse", {**CFG["engine"], **CFG["adverse_cost"]}),
        ]:
            targets = signal.loc[ix].to_frame("PUT")
            targets.iloc[0] = signal.loc[: ix[0]].dropna().iloc[-1]
            accounts[tag] = simulate(mark[["PUT"]], targets, rates, cost)
        panel = return_panel(accounts)
        for key, a in accounts.items():
            row = metrics(a, references(panel), CFG["engine"])
            if key not in ("spy", "cash"):
                for field in (
                    "worst_static_shock",
                    "avg_static_shock",
                    "static_shock_margin_days",
                    "worst_short_squeeze",
                ):
                    row[field] = np.nan
            rows.append(dict(period=period, strategy=key, **row))
            if len(a[1]):
                tapes.append(a[1].assign(period=period, strategy=key))
        save(panel, out / f"{period}_returns.csv.gz", index=True)
        # Match single-session factor and index returns, excluding any interval spanning a skipped exchange session.
        positions = market.prices.index.get_indexer(ix)
        eligible = panel.index[np.diff(positions) == 1]
        scores.append(fit_factors(panel.loc[eligible]).assign(period=period))
    save(pd.DataFrame(rows), out / "historical_index_metrics.csv")
    save(pd.concat(tapes), out / "index_unit_simulations.csv.gz")
    save(pd.concat(scores), out / "factor_attribution.csv")
    save(pd.DataFrame(coverage), out / "coverage.csv")
    save(spreads(), out / "theoretical_spreads.csv")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--out", type=Path, default=Path(__file__).resolve().parent / "results"
    )
    run(parser.parse_args().out)
