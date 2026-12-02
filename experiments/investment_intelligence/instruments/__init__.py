"""Owner-only live instrument economics and a separately bounded retained report."""

import json
import math
import re
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlparse

from experiments.operational_integration.broker.transport import BrokerError, CodexMCP
from experiments.phase_vi.execution.calendar_clock import stamp
from experiments.phase_vi.execution.comparison import euro

from .display import render as render
from .economics import (
    IDS,
    PRODUCTS,
    RESEARCH_DOLLARS,
    SHOCKS,
    equity_route,
    money,
    number,
    option_package,
    recovery,
    route_template,
)
from .market import clock, collect, session_label
from .market_hours import ROLES, net_debit, validation

HERE = Path(__file__).resolve().parent
RISK = HERE.parents[1] / "operational_integration/strategy/results/risk.json"
PUBLIC = HERE / "reference.json"
COMMAND = "python3 -B -m experiments.investment_intelligence.instruments --symbols {names} --live --portfolio"


def risk_profiles():
    data = json.loads(RISK.read_bytes())
    result = []
    for row in data["profiles"]:
        loss = 0.30 * float(row["leverage"])
        result.append(
            {
                "profile": row["profile"],
                "policy": row["policy"],
                "target_leverage": row["leverage"],
                "historical_max_drawdown": row["max_drawdown"],
                "registered_drawdown_threshold": row["threshold"],
                "historical_drawdown_threshold_breached": row["breached"],
                "instantaneous_underlying_minus_30pct_at_full_target": -loss,
                "recovery_required_from_scenario": recovery(loss),
            }
        )
    return result


def public_example(sym, at, supplied):
    values = json.loads(PUBLIC.read_bytes())
    ref = supplied.get(sym) or values.get(sym)
    if not isinstance(ref, dict):
        return None
    if sym in supplied:
        source_url = urlparse(str(ref.get("source", "")))
        if (
            source_url.scheme != "https"
            or source_url.hostname != "query1.finance.yahoo.com"
            or source_url.path != f"/v8/finance/chart/{sym}"
            or ref.get("symbol") != sym
            or ref.get("currency") != "USD"
            or not ref.get("retrieved_at")
        ):
            return None
    price = number(ref.get("price"))
    when = ref.get("as_of")
    source = ref.get("source")
    if (
        not price
        or price <= 0
        or not isinstance(when, str)
        or not isinstance(source, str)
        or not source
        or "moomoo" in source.lower()
    ):
        return None
    try:
        received = ref.get("retrieved_at") or ref.get("available_in_research_from")
        if stamp(when) > stamp(received) or stamp(received) > stamp(at):
            return None
    except (ValueError, TypeError):
        return None
    strike = round(price, 2)
    days = 30
    iv = 0.30
    rate = 0.04
    m = 100
    put = euro("put", price, strike, days, iv, rate)[0]
    call = euro("call", price, strike, days, iv, rate)[0]
    return {
        "symbol": sym,
        "reference_price": price,
        "reference_date": when,
        "source": source,
        "reference_available_at": received,
        "basis": ref.get("basis", "independently sourced close"),
        "model": "Hypothetical European 30-day ATM strikes, 30% IV, 4% annual rate, zero cash dividends and no fees; prices are modeled, with no quoted contract or executable bid/ask.",
        "strike": strike,
        "long_call_premium_usd": money(call * m),
        "illustrative_shares_for_reference": math.floor(RESEARCH_DOLLARS / price),
        "illustrative_reference_share_gap_loss_usd": money(
            -0.30 * price * math.floor(RESEARCH_DOLLARS / price)
        ),
        "illustrative_cash_collateral_at_50pct_usd": money(
            0.5 * price * math.floor(RESEARCH_DOLLARS / price)
        ),
        "illustrative_margin_interest_30d_at_6_5pct_usd": money(
            0.5 * price * math.floor(RESEARCH_DOLLARS / price) * 0.065 * 30 / 365
        ),
        "illustrative_bull_call_spread": public_vertical(
            price, call, strike, days, iv, rate
        ),
        "long_put_premium_usd": money(put * m),
        "call_expiry_breakeven": money(strike + call),
        "put_expiry_breakeven": money(strike - put),
        "call_one_day_decay_usd": money(
            m * (euro("call", price, strike, 29, iv, rate)[0] - call)
        ),
        "call_plus_10_vol_points_usd": money(
            m * (euro("call", price, strike, 30, 0.40, rate)[0] - call)
        ),
        "long_put_down_30pct_expiry_pnl_usd": money(
            m * (max(strike - 0.7 * price, 0) - put)
        ),
    }


def public_vertical(spot, call, lower_strike, days, iv, rate):
    upper_strike = max(lower_strike + 0.01, round(1.05 * spot, 2))
    short_call = euro("call", spot, upper_strike, days, iv, rate)[0]
    debit = call - short_call
    width = upper_strike - lower_strike
    return {
        "lower_strike": lower_strike,
        "upper_strike": upper_strike,
        "modeled_max_lot_loss_usd": money(100 * debit),
        "modeled_max_lot_gain_usd": money(100 * (width - debit)),
        "modeled_breakeven": money(lower_strike + debit),
    }


def holdings_for(portfolio, sym, at):
    accounts = portfolio.get("accounts") or {}
    result = {}
    for broker in ("chase", "moomoo"):
        acct = accounts.get(broker, {})
        status = acct.get("status", "unavailable")
        try:
            if stamp(acct.get("as_of")) > stamp(at):
                status = "unavailable"
        except (TypeError, ValueError, AttributeError):
            status = "unavailable"
        positions = acct.get("holdings", [])
        matches = [
            h for h in positions if str(h.get("symbol", "")).removeprefix("US.") == sym
        ]
        qtys = [number(h.get("units")) for h in matches]
        qty = (
            sum(qtys)
            if all(q is not None for q in qtys) and status != "unavailable"
            else None
        )
        result[broker] = {
            "account_status": status,
            "position_clock": acct.get("as_of"),
            "reported_underlying_shares": qty,
            "deployable_cash": number(acct.get("deployable_cash")),
            "position_value": sum(number(h.get("market_value")) or 0 for h in matches)
            if qty is not None
            else None,
        }
    return result


def stress_accounts(portfolio, holding, spot):
    result = {}
    for broker, a in (portfolio.get("accounts") or {}).items():
        if broker not in holding:
            continue
        vals = [number(h.get("market_value")) for h in a.get("holdings", [])]
        nav = number(a.get("nav"))
        net = (
            sum(vals)
            if all(v is not None for v in vals)
            and holding[broker]["account_status"] != "unavailable"
            else None
        )
        pnl = None if net is None else -0.2 * net
        loss = max(0, -pnl / nav) if pnl is not None and nav and nav > 0 else None
        qty = holding[broker]["reported_underlying_shares"]
        result[broker] = {
            "coverage": holding[broker]["account_status"],
            "as_of": a.get("as_of"),
            "parallel_own_price_shock": -0.2,
            "correlated_loss_usd": money(pnl),
            "correlated_recovery_required": recovery(loss)
            if loss is not None
            else None,
            "issuer_gap_shock": -0.3,
            "existing_issuer_gap_pnl_usd": money(-0.3 * qty * spot)
            if qty is not None and spot
            else None,
            "scope": "Each reported instrument’s own marked price falls 20% together, cash constant. Separate issuer gap holds other assets flat. A stale/partial clock yields a sensitivity on the covered book only.",
        }
    return result


def account_checks(row, held, limits):
    out = {}
    protect = row["id"] == "protective_put"
    m = row.get("contract_multiplier")
    required = row.get(
        "research_sized_capital_required_usd", row.get("capital_required_usd")
    )
    for broker, a in held.items():
        size = row.get("quantity")
        fresh = a["account_status"] == "fresh"
        units = a["reported_underlying_shares"]
        cash = a["deployable_cash"]
        terms = limits.get("data", {}) if broker == "moomoo" else {}
        cap_key = {
            "ordinary_shares": "max_cash_buy",
            "margin_shares": "max_cash_and_margin_buy",
            "direct_short": "max_sell_short",
        }.get(row["id"])
        limit = terms.get(cap_key) if cap_key else None
        covered = (
            math.floor(max(0, units) / m)
            if fresh and units is not None and m and protect
            else None
        )
        out[broker] = {
            "account_status": a["account_status"],
            "position_clock": a["position_clock"],
            "reference_cash_sufficient": cash >= required
            if cash is not None and required is not None and fresh and size
            else None,
            "minimum_option_package_within_reported_deployable_cash": cash
            >= row["capital_per_package_usd"]
            if fresh
            and cash is not None
            and row.get("capital_per_package_usd") is not None
            else None,
            "account_size_query_sufficient": abs(size) <= limit
            if size is not None and limit is not None and fresh
            else None,
            "covered_contracts_verified_from_fresh_lots": covered,
            "account_executable_verified": False,
        }
    return out


def analyze(sym, market, portfolio, at):
    sources = market["assets"]
    spot_asset = sources.get(sym, {})
    spot = spot_asset.get("mark")
    options = market["options"].get(sym, {})
    legs = options.get("legs", {})
    days = options.get("days_to_expiry", 0)
    held = holdings_for(portfolio, sym, at)
    budget = RESEARCH_DOLLARS
    routes = {n: route_template(n) for n in IDS}
    m = market["margins"].get(sym, {})
    for n in ("ordinary_shares", "margin_shares", "direct_short"):
        routes[n] = equity_route(n, sym, spot_asset, 1, budget, m)
    for n in ("leveraged_etf", "inverse_etf"):
        instrument = PRODUCTS.get(sym, {}).get(n)
        if instrument:
            routes[n] = equity_route(
                n, instrument[0], sources.get(instrument[0]), instrument[1], budget
            )
        else:
            routes[n].update(
                status="not_applicable",
                blockers=[
                    "no_confirmed_same_underlying_US_product_in_reviewed_mapping"
                ],
            )

    def single(name, role, protect=False):
        leg = legs.get(role)
        if not spot or not leg:
            return route_template(name) | {
                "blockers": ["matching_contract_or_underlying_unavailable"]
            }
        return option_package(
            name, [(leg, 1)], leg.get("ask"), spot, budget, days, hedge=protect
        )

    bullish = single("long_options", "call")
    bearish = single("long_options", "put")
    routes["long_options"] = {
        **bullish,
        "alternatives": {"long_call": bullish, "long_put": bearish},
    }
    if spot and {"call", "higher_call"} <= legs.keys():
        lo, hi = legs["call"], legs["higher_call"]
        combo = options.get("combo")
        debit = net_debit(combo or {}, hi["strike"] - lo["strike"])
        method = "broker_combo_indication" if debit is not None else "unavailable"
        if debit is None and lo.get("ask") and hi.get("bid"):
            debit = lo["ask"] - hi["bid"]
            method = "non_atomic_long_ask_minus_short_bid"
        routes["defined_risk_spread"] = option_package(
            "defined_risk_spread",
            [(lo, 1), (hi, -1)],
            debit,
            spot,
            budget,
            days,
            combo=method,
        )
        vertical = routes["defined_risk_spread"]
        vertical["leg_reference_clocks"] = [lo.get("asof"), hi.get("asof")]
        vertical["reference_clock"] = None
        vertical["indication_received_at"] = (
            (combo or {}).get("received_at")
            if method == "broker_combo_indication"
            else None
        )
    else:
        routes["defined_risk_spread"]["blockers"] = [
            "matching_contract_pair_unavailable"
        ]
    protective = single("protective_put", "put", True)
    routes["protective_put"] = protective
    for name in ("maintain_holdings", "hold_cash"):
        row = routes[name]
        row.update(
            status="control",
            blockers=[],
            quantity=0,
            capital_required_usd=0,
            estimated_execution_cost_usd=0,
            initial_delta_dollars=0,
            scenario_pnl_usd={str(z): 0 for z in SHOCKS},
            scope="incremental P&L relative to keeping the original portfolio; cash has zero assumed incremental interest over the shock",
            opportunity_cost_note="Maintain existing exposures with no incremental order."
            if name == "maintain_holdings"
            else "Keep the new $10,000 research reference in cash. Existing holdings remain in the common baseline.",
        )
    for row in routes.values():
        row["account_feasibility"] = account_checks(
            row, held, market["limits"].get(sym, {})
        )
        if row["id"] == "protective_put":
            counts = [
                x["covered_contracts_verified_from_fresh_lots"]
                for x in row["account_feasibility"].values()
            ]
            row["owned_lot_feasibility"] = (
                "covered_lot_observed"
                if any(x and x > 0 for x in counts)
                else "no_verified_covered_lot"
            )
            row["hypothetical_lot_only"] = (
                row["owned_lot_feasibility"] != "covered_lot_observed"
            )
        if row.get("indicative") and market["session"] != "regular_session":
            row["blockers"].append("outside_regular_equity_session")
    stress = stress_accounts(portfolio, held, spot)
    for row in routes.values():
        incremental = row.get(
            "research_sized_scenario_pnl_usd", row["scenario_pnl_usd"]
        ).get("-0.3")
        if row["id"] in ("long_options", "defined_risk_spread", "protective_put"):
            gap = row.get("overnight_gap", {}).get("one_package_iv_unchanged_usd")
            incremental = (
                gap * row["quantity"]
                if gap is not None and row.get("quantity") is not None
                else None
            )
        is_protection = row["id"] == "protective_put"
        if is_protection:
            incremental = None
        row["incremental_gap_loss_usd"] = incremental
        row["post_gap_issuer_pnl_by_account"] = {}
        for broker, baseline in stress.items():
            pnl = baseline["existing_issuer_gap_pnl_usd"]
            addition = incremental
            if is_protection:
                # Only the incremental put modifies a lot already in the opening book.
                account = row["account_feasibility"][broker]
                verified_lots = account["covered_contracts_verified_from_fresh_lots"]
                if verified_lots and gap is not None:
                    share_leg_pnl = -0.30 * spot * row["contract_multiplier"]
                    addition = gap - share_leg_pnl
                account["one_covered_put_incremental_gap_pnl_usd"] = money(addition)
            row["post_gap_issuer_pnl_by_account"][broker] = (
                money(pnl + addition)
                if pnl is not None and addition is not None
                else None
            )
    return {
        "symbol": sym,
        "observations": {
            "underlying": spot_asset,
            "related_etfs": {
                v[0]: sources.get(v[0]) for v in PRODUCTS.get(sym, {}).values()
            },
            "account_margin_and_borrow": m,
            "account_size_query": market["limits"].get(sym),
        },
        "source_clocks": {
            "last_trade_or_proxy": spot_asset.get("asof"),
            "underlying_received": spot_asset.get("received_at"),
            "regular_close": (spot_asset.get("regular_close") or {}).get("asof"),
            "venue_exchange": (spot_asset.get("book") or {}).get("asof"),
            "venue_received": (spot_asset.get("book") or {}).get("available_at"),
            "contract_chain_received": options.get("chain_received_at"),
        },
        "options": options,
        "routes": list(routes.values()),
        "portfolio_stress": stress,
        "research_reference_usd": budget,
        "public_illustration": public_example(
            sym, at, portfolio.get("public_reference_prices", {})
        ),
        "blockers": [
            v
            for k, v in market["issues"].items()
            if k.startswith(sym + "/") or "/" not in k
        ],
    }


def build(as_of, symbols, portfolio=None):
    at = stamp(as_of)
    symbols = list(dict.fromkeys(str(s).upper().removeprefix("US.") for s in symbols))
    if not 1 <= len(symbols) <= 3 or any(
        not re.fullmatch("[A-Z][A-Z0-9.\\-]{0,9}", s) for s in symbols
    ):
        raise ValueError("supply one to three US research symbols")
    current = datetime.now(UTC)
    market = {
        "assets": {},
        "options": {},
        "limits": {},
        "margins": {},
        "issues": {},
        "sample_started_at": None,
        "completed_at": clock(),
        "session": session_label(current),
        "auth_status": "unverified",
    }
    if not -5 <= (current - at).total_seconds() <= 900:
        market["issues"]["requested_clock"] = "live_reads_require_current_request_clock"
    else:
        try:
            with CodexMCP() as conn:
                if conn.auth_status != "authenticated":
                    raise BrokerError("authentication_required")
                market = collect(conn, symbols)
        except BrokerError as err:
            market["issues"]["transport"] = err.code
    end = market["completed_at"]
    evidence_cutoff = at.isoformat() if "requested_clock" in market["issues"] else end
    profiles = (
        risk_profiles()
        if stamp(evidence_cutoff) >= stamp("2026-12-02T16:26:09-05:00")
        else []
    )
    return {
        "schema_version": 1,
        "scope": "private_transient",
        "requested_at": at.isoformat(),
        "effective_as_of": evidence_cutoff,
        "completed_at": end,
        "sample_started_at": market["sample_started_at"],
        "session": market["session"],
        "auth_status": market["auth_status"],
        "market_hours_validation": validation(market, symbols, evidence_cutoff),
        "request_telemetry": market.get(
            "request_telemetry",
            {
                "business_tool_attempts": 0,
                "attempts_by_tool": {},
                "logical_reads": 0,
                "successful_reads": 0,
                "failed_reads_by_code": {},
                "processing_issues_by_code": {v: 1 for v in market["issues"].values()},
                "contract_snapshot_requests_saved_by_batch": 0,
                "combo_requests_saved_by_batch": 0,
                "model_calls": 0,
            },
        ),
        "symbols": [
            analyze(s, market, portfolio or {}, evidence_cutoff) for s in symbols
        ],
        "risk_profiles": profiles,
        "all_registered_profiles_previously_breached": bool(profiles)
        and all(p["historical_drawdown_threshold_breached"] for p in profiles),
        "research_reference_usd": RESEARCH_DOLLARS,
        "owner_live_command": COMMAND.format(names=" ".join(symbols)),
        "actual_orders": 0,
        "simulated_fills": 0,
    }


def persistable(report):
    if report.get("scope") == "private_retained":
        return report
    result = {
        k: report[k]
        for k in (
            "schema_version",
            "requested_at",
            "effective_as_of",
            "completed_at",
            "sample_started_at",
            "session",
            "auth_status",
            "risk_profiles",
            "all_registered_profiles_previously_breached",
            "research_reference_usd",
            "owner_live_command",
            "actual_orders",
            "simulated_fills",
            "market_hours_validation",
            "request_telemetry",
        )
    }
    result.update(
        scope="private_retained",
        symbols=[],
        retention="Session diagnostics and public-price theoretical illustrations retained. Broker quote numbers and direct numerical derivatives are available in the owner’s on-demand viewer; reuse/retention rights for this feed are unconfirmed.",
    )
    for item in report["symbols"]:
        subset = []
        for row in item["routes"]:
            pub = route_template(row["id"])
            pub.update(
                {
                    key: row[key]
                    for key in (
                        "id",
                        "status",
                        "blockers",
                        "indicative",
                        "execution_verified",
                        "opportunity_cost_note",
                    )
                }
            )
            pub.update(
                reference_clock=row["reference_clock"],
                numeric_terms="view_on_demand"
                if row["indicative"]
                else "not_calculated",
            )
            if "owned_lot_feasibility" in row:
                pub["owned_lot_feasibility"] = row["owned_lot_feasibility"]
            if "instrument" in row:
                pub["instrument"] = row["instrument"]
            subset.append(pub)
        legs = item["options"].get("legs", {})
        result["symbols"].append(
            {
                "symbol": item["symbol"],
                "source_clocks": item["source_clocks"],
                "routes": subset,
                "public_illustration": item["public_illustration"],
                "blockers": item["blockers"],
                "option_coverage": {
                    "standard_listed_contracts_with_terms": len(legs),
                    "two_sided_fields": all(
                        v.get("ask") and v.get("bid") for v in legs.values()
                    )
                    if legs
                    else False,
                    "greeks_iv_volume_oi_available": bool(legs)
                    and all(
                        all(
                            v.get(k) is not None
                            for k in (
                                "delta",
                                "gamma",
                                "theta",
                                "vega",
                                "iv_decimal",
                                "volume",
                                "open_interest",
                            )
                        )
                        for v in legs.values()
                    ),
                    "current_5s_leg_books": set(legs) == set(ROLES)
                    and all(v.get("fresh_at_completion") for v in legs.values()),
                    "combo_returned": bool(item["options"].get("combo")),
                    "atomic_execution_verified": False,
                },
                "portfolio_stress": {
                    b: {"coverage": v["coverage"], "as_of": v["as_of"]}
                    for b, v in item["portfolio_stress"].items()
                },
            }
        )
    return result
