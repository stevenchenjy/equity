"""Same-capital scenario controls for decision support. No connection to a trading API."""

import csv
import gzip
import json
from pathlib import Path
from statistics import correlation, stdev, StatisticsError
from .ledger import clock, number, symbol

ROOT = Path(__file__).resolve().parents[3]
CONTROL = 1000.0  # Lowest funded comparison in the registered Phase VI capital grid.
HALF_SPREAD_BPS = 5
SLIPPAGE_BPS = 2
COMMISSION_BPS = 1
MODES = (
    "maintain_holdings",
    "use_cash",
    "reduce_existing_position",
    "reallocate",
    "change_instrument",
    "add_protection",
    "no_action",
)


def one_side(notional):
    return (
        notional * (HALF_SPREAD_BPS + SLIPPAGE_BPS) / 10000
        + max(0.01, notional * COMMISSION_BPS / 10000)
        if notional
        else 0.0
    )


def load_history(day):
    ret = {}
    sources = {}
    for sub in ("data", "equities/data"):
        path = ROOT / "experiments/phase_ii" / sub / "prices.csv.gz"
        with gzip.open(path, "rt") as f:
            reader = csv.DictReader(f)
            prior = {}
            for r in reader:
                d = r.pop("date")
                if d > day:
                    break
                for k, v in r.items():
                    px = number(v)
                    if not px or px <= 0:
                        prior.pop(k, None)
                        continue
                    if k in prior:
                        ret.setdefault(k, {})[d] = px / prior[k] - 1
                    prior[k] = px
                    sources[k] = str(path.relative_to(ROOT))
    return ret, sources


def correlation_rows(candidate, positions, history, paths):
    result = {}
    for existing in sorted({p["symbol"] for p in positions}):
        x, y = history.get(candidate, {}), history.get(existing, {})
        days = sorted(x.keys() & y.keys())[-63:]
        v = None
        if len(days) >= 20:
            try:
                v = correlation([x[d] for d in days], [y[d] for d in days])
            except StatisticsError:
                pass
        spread_risk = (
            (stdev([x[d] - y[d] for d in days]) * (252**0.5))
            if len(days) >= 20
            else None
        )
        result[existing] = dict(
            annualized_historical_volatility_of_switch_minus_incumbent=spread_risk,
            pearson=v,
            sessions=len(days),
            last_session=days[-1] if days else None,
            status="historical_adjusted_price_estimate"
            if v is not None
            else "fewer_than_20_joint_returns_or_zero_variance",
            source_files=sorted(
                {paths[k] for k in (candidate, existing) if k in paths}
            ),
        )
    return result


def account_stress(account):
    p = account["holdings"]
    out = {
        "as_of": account["as_of"],
        "account_status": account["status"],
        "basis": "Locked positions, unchanged cash and simultaneous changes to each instrument's own marked price.",
    }
    if not p or any(h["market_value"] is None for h in p):
        return {**out, "status": "insufficient_positions", "scenarios": {}}
    long = sum(max(0, h["market_value"]) for h in p)
    short = sum(abs(min(0, h["market_value"])) for h in p)
    detail = {}
    for name, change in {
        "correlated_decline_10pct": (-0.1, -0.1),
        "overnight_gap_down_20pct": (-0.2, -0.2),
        "long_decline_short_squeeze": (-0.1, 0.3),
    }.items():
        pnl = long * change[0] - short * change[1]
        nav = account["nav"]
        loss = -pnl / nav if nav and nav > 0 and pnl < 0 else None
        detail[name] = {
            "conditional_pnl_usd": pnl,
            "loss_fraction_of_dated_nav": loss,
            "recovery_gain_required": loss / (1 - loss)
            if loss is not None and loss < 1
            else None,
            "insolvent_at_mark": nav + pnl <= 0 if nav is not None else None,
        }
    return {
        **out,
        "status": "conditional_repricing_of_dated_book",
        "scenarios": detail,
        "largest_position_weight_of_dated_nav": max(abs(h["market_value"]) for h in p)
        / account["nav"]
        if account["nav"] and account["nav"] > 0
        else None,
        "liquidity": "Sellable units are broker-specific. Displayed depth, spread, settlement, withdrawal and real-time exit prices require independent evidence.",
    }


def profile_results(as_of):
    risk = ROOT / "experiments/phase_vi/risk"
    spec = json.loads((risk / "protocol.json").read_bytes())
    if as_of < clock(spec["registered_at_utc"]):
        return []
    detail = {p["id"]: dict(p) for p in spec["profiles"]}
    with (risk / "results/profile_replay.csv").open() as f:
        for row in csv.DictReader(f):
            detail[row["profile"]][row["policy"]] = dict(
                historical_max_drawdown=float(row["max_drawdown"]),
                sessions_over_threshold=int(row["threshold_sessions"]),
            )
    return list(detail.values())


def compare(view, opportunities, instruments):
    rows = (
        opportunities["opportunities"]
        if isinstance(opportunities, dict)
        else opportunities
    )
    routes = {
        symbol(z["symbol"]): z.get("routes", [])
        for z in (instruments or {}).get("symbols", [])
    }
    accts = view["accounts"]
    pos = [p for a in accts.values() for p in a["holdings"]]
    symbols = {symbol(r["symbol"]) for r in rows}
    budget = CONTROL / len(symbols) if symbols else 0.0
    eqcost = len(symbols) * one_side(budget)
    as_of = clock(view["as_of"])
    history, paths = load_history(as_of.date().isoformat())
    profiles = profile_results(as_of)
    controls = [
        {
            "id": "maintain_holdings",
            "incremental_turnover_usd": 0.0,
            "incremental_cost_usd": 0.0,
            "basis": "Keep dated units and existing exposures. Unknown future holding returns remain unknown.",
        },
        {
            "id": "hold_cash",
            "incremental_turnover_usd": 0.0,
            "incremental_cost_usd": 0.0,
            "basis": "Retain a marginal USD cash sleeve. Gross carry is set to zero for the scenario comparison. Liquidating existing holdings would incur separate execution costs.",
        },
        {
            "id": "equal_notional",
            "sleeve_usd": CONTROL,
            "unique_symbols": len(symbols),
            "notional_per_symbol_usd": budget,
            "estimated_entry_cost_usd": eqcost,
            "estimated_round_trip_cost_usd": eqcost * 2,
            "basis": "Fractional notional research control before contract, cash, settlement and product constraints. Repeated theses for one symbol share a bucket.",
        },
    ]
    alternatives = []
    for op in rows:
        sym = symbol(op["symbol"])
        cut = clock(op["source_cutoff"]) if op.get("source_cutoff") else None
        eligible = bool(
            op.get("eligible_for_simulated_entry") is True and cut and cut <= as_of
        )
        sims = {}
        for state, z in (op.get("scenarios") or {}).items():
            if not isinstance(z, dict):
                continue
            r = number(z.get("return_from_source_price"))
            if not (
                cut
                and cut <= as_of
                and z.get("capital_comparison_eligible") is True
                and r is not None
            ):
                continue
            sims[state] = {
                "conditional_return": r,
                "gross_scenario_pnl_usd": budget * r,
                "increment_vs_marginal_cash_after_exit_costs_usd": budget * r
                - one_side(budget)
                - one_side(max(0, budget * (1 + r))),
                "basis": "Archival adopted scenario target at its own stated horizon.",
            }
        instruments_for_symbol = [
            {k: z.get(k) for k in ("id", "status", "blockers", "execution_verified")}
            for z in routes.get(sym, [])
        ]
        # Restrict persisted outputs to research classifications, even if an in-memory instrument report was supplied.
        funded = {
            k: (
                None
                if a.get("deployable_cash") is None
                else budget + one_side(budget) <= a["deployable_cash"]
            )
            for k, a in accts.items()
        }
        available = any(x is True for x in funded.values())
        state = str(op.get("status", "")).lower()
        if state.startswith("reject"):
            decision = "reject"
            reason = "The source thesis was rejected."
        elif not cut or cut > as_of:
            decision = "defer"
            reason = "The source has no eligible information cutoff."
        elif not eligible:
            decision = "no_action"
            reason = "The source has no approved simulated-entry signal at the cutoff."
        elif not available:
            decision = "defer"
            reason = (
                "Verified account-specific settled funding is insufficient or unknown."
            )
        elif not sims:
            decision = "defer"
            reason = "The opportunity has no adopted, quantified payoff case for this comparison."
        else:
            decision = "conditional_research_only"
            reason = "The source supports simulation. Scenario ranges alone do not identify an expected return or superiority to retaining holdings."
        incumbent = [
            {
                "account": a["broker"],
                "symbol": p["symbol"],
                "dated_units": p["units"],
                "marked_value_usd": p["market_value"],
                "marked_at": a["as_of"],
            }
            for a in accts.values()
            for p in a["holdings"]
            if p["symbol"] == sym
        ]
        alternatives.append(
            dict(
                decision_key=op.get("decision_key"),
                symbol=sym,
                decision=decision,
                reason=reason,
                control="maintain_holdings_and_uncommitted_cash",
                estimated_expected_payoff=None,
                scenarios=sims,
                equal_notional_usd=budget,
                funding_feasible_by_broker=funded,
                existing_exposure=incumbent,
                modes={
                    "maintain_holdings": {
                        "turnover_usd": 0.0,
                        "modeled_cost_usd": 0.0,
                        "status": "baseline",
                    },
                    "use_cash": {
                        "one_way_turnover_usd": budget,
                        "modeled_entry_cost_usd": one_side(budget),
                        "status": "conditional_on_verified_cash",
                    },
                    "reduce_existing_position": {
                        "one_way_turnover_usd": budget,
                        "modeled_sale_cost_usd": one_side(budget),
                        "status": "counterfactual_only",
                        "dependency": "Named transferable/sellable units, incumbent thesis, tax lots and dated marks are required before identifying a funding sale.",
                    },
                    "reallocate": {
                        "two_leg_turnover_usd": budget * 2,
                        "modeled_switch_cost_usd": 2 * one_side(budget),
                        "break_even_relative_outperformance": 2
                        * one_side(budget)
                        / budget
                        if budget
                        else None,
                        "extra_cost_of_switching_vs_holding_cash_entry_usd": one_side(
                            budget
                        ),
                        "status": "requires prospective excess payoff over the existing holding",
                    },
                    "change_instrument": {
                        "status": "compare_same_thesis_implementations",
                        "routes": instruments_for_symbol,
                    },
                    "add_protection": {
                        "status": "requires_verified_positions_contract_coverage_and_option_market"
                        if not any(
                            z["id"] == "protective_put" and z["execution_verified"]
                            for z in instruments_for_symbol
                        )
                        else "conditional_match",
                        "basis": "Per-contract protection can leave uncovered shares; premium, expiration, deliverable, assignment and basis risk require a contract-level comparison.",
                    },
                    "no_action": {
                        "turnover_usd": 0.0,
                        "modeled_cost_usd": 0.0,
                        "status": "available",
                    },
                },
                correlation=correlation_rows(sym, pos, history, paths),
                incremental_risk={
                    "cash_to_ordinary_same_mark_decline_10pct_usd": -budget * 0.1
                    - one_side(budget),
                    "cash_to_ordinary_overnight_gap_20pct_usd": -budget * 0.2
                    - one_side(budget),
                    "like_for_like_reallocation_shared_decline_market_component_usd": 0.0,
                    "scope": "Conditional marked notional model. Taxes, uncertain fill prices, funding opportunity cost and ticker-specific differences are excluded.",
                },
            )
        )
    return dict(
        as_of=view["as_of"],
        status="private_simulated_comparison",
        controls=controls,
        alternatives=alternatives,
        selection={
            "decision": "simulated_comparison_only"
            if any(r["decision"] == "conditional_research_only" for r in alternatives)
            else "no_action",
            "funded_orders": 0,
            "reasons": [
                "No owner-approved risk budget or live allocation. Conditional scenarios carry no probability weights."
            ],
        },
        risk={
            "dated_account_scenarios": {k: account_stress(a) for k, a in accts.items()},
            "historical_profiles": profiles,
            "all_historical_profiles_breached_in_both_policies": bool(profiles)
            and all(
                z[k]["sessions_over_threshold"] > 0
                for z in profiles
                for k in ("fixed", "adaptive")
            ),
            "financing_and_margin": "Actual loan balance, financing schedules, intraday liquidation, borrow and recall terms govern levered exposures. Missing terms preclude net-payoff/deterministic loss estimates.",
            "options": "Expiry, exercise, assignment and contract-size effects are instrument-specific. Use the route analysis and stress gaps outside the expiration payoff.",
        },
        cost_model={
            "half_spread_bps": HALF_SPREAD_BPS,
            "adverse_slippage_bps": SLIPPAGE_BPS,
            "commission_bps": COMMISSION_BPS,
            "minimum_commission_usd": 0.01,
            "actual_execution_cost_verified": False,
        },
        uncertainties=[
            "A dated observation can leave current holdings, settlement and total household capital unknown.",
            "Historical correlation uses up to 63 aligned adjusted daily returns, minimum 20. Missing series produce no correlation estimate. Simultaneous mark shocks are scenarios, not empirical correlations.",
            "Scenario prices and payoffs, when present, are conditional. No calibrated probabilities, expected excess returns or final risk thresholds have been established.",
        ],
    )
