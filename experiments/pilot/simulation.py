"""Owner-private $290 cash-start alternative portfolios. This module has no order interface."""

import argparse
from datetime import UTC, datetime
from decimal import Decimal as D, ROUND_CEILING, ROUND_FLOOR
import itertools
from math import prod
import re
import json
from pathlib import Path

from experiments.investment_intelligence.instruments.economics import (
    payoff,
    reset_return,
)
from experiments.phase_vi.shadow.common import NY, stamp
from experiments.phase_vi_hardening.reporting import custody

BUDGET = D("290")
SHOCKS = {"down_10pct": D("-.1"), "flat": D(0), "up_10pct": D(".1")}
SYMBOLS = ("BRBR", "CRM", "SCHB", "QQQ", "TQQQ", "SQQQ")
MULTIPLE = {"TQQQ": 3, "SQQQ": -3}
SLIP = D(".0005")
HOME = Path.home() / "Library/Application Support/EquityLivePilot/simulations"


def num(x):
    value = D(str(x))
    if not value.is_finite():
        raise ValueError("nonfinite scenario input")
    return value


def money(x):
    return float(num(x).quantize(D(".01")))


def charge(q):
    """Conservative rounded per-side model, separate from the actual fee schedule and broker fills."""
    return (
        D("2.02") + D(".05") * abs(q).to_integral_value(rounding=ROUND_CEILING)
        if q
        else D(0)
    )


def equity_cost(q, p):
    return abs(q) * p * (1 + SLIP) + charge(q)


def largest_qty(budget, p, fractional):
    if p <= 0 or budget < 0:
        raise ValueError("invalid stock price or portfolio capital")
    tick = D(".0001") if fractional else D(1)
    lo, hi = 0, int(budget / p / tick)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if equity_cost(mid * tick, p) <= budget:
            lo = mid
        else:
            hi = mid - 1
    q = lo * tick
    return D(0) if fractional and 0 < q * p < 5 else q


def best_integer_lots(prices):
    """Maximize invested ordinary-share/ETF mark value, within cash after costs."""
    names = sorted(
        (k for k in ("BRBR", "CRM", "SCHB") if k in prices),
        key=prices.get,
        reverse=True,
    )
    if not names:
        return {}
    others, remainder = names[:-1], names[-1]
    best, result = (D(0), D(0)), {}
    sizes_by_symbol = [
        range(int(largest_qty(BUDGET, prices[k], False)) + 1) for k in others
    ]
    if prod(r.stop for r in sizes_by_symbol) > 50000:
        raise ValueError("integer allocation exceeds bounded scenario search")
    for sizes in itertools.product(*sizes_by_symbol):
        lots = {k: D(q) for k, q in zip(others, sizes) if q}
        cost = sum(equity_cost(q, prices[k]) for k, q in lots.items())
        if cost > BUDGET:
            continue
        last = largest_qty(BUDGET - cost, prices[remainder], False)
        if last:
            lots[remainder] = last
            cost += equity_cost(last, prices[remainder])
        mark = sum(q * prices[k] for k, q in lots.items())
        if (mark, -cost) > best:
            best, result = (mark, -cost), lots
    return result


def stock_case(name, lots, prices, *, mechanics="cash", carry_apr=D(".08")):
    """Liquidation P&L after modeled entry/exit costs. Short proceeds are restricted."""
    lots = {s: num(q) for s, q in lots.items() if q}
    notion = sum(abs(q) * prices[s] for s, q in lots.items())
    fees = sum(charge(q) + abs(q) * prices[s] * SLIP for s, q in lots.items())
    required = notion + fees
    debit = D(0)
    if mechanics == "margin":
        debit = max(D(0), required - BUDGET)
        required -= debit
    elif mechanics == "short":
        required = notion * D(".5") + fees
    if required > BUDGET or required < 0:
        raise ValueError("scenario exceeds simulation capital")
    carry_base = (
        debit if mechanics == "margin" else notion if mechanics == "short" else D(0)
    )
    carry_day = carry_base * carry_apr / 365
    result = {}
    for key, changes in [(k, [float(x)]) for k, x in SHOCKS.items()] + [
        ("two_day_reversal", [0.10, 1 / 1.10 - 1])
    ]:
        gross, exit_cost = D(0), D(0)
        for sym, q in lots.items():
            change = num(reset_return(MULTIPLE.get(sym, 1), changes))
            after = prices[sym] * (1 + change)
            gross += q * (after - prices[sym])
            exit_cost += charge(q) + abs(q) * after * SLIP
        result[key] = money(gross - fees - exit_cost - carry_day * len(changes))
    return dict(
        route=name,
        holdings={s: str(q) for s, q in lots.items()},
        exposure_usd=money(notion),
        committed_usd=money(required),
        cash_left_usd=money(BUDGET - required),
        entry_cost_usd=money(fees),
        debit_usd=money(debit),
        scenario_pnl_usd=result,
        pnl_basis="one-session underlying shock with modeled exit costs",
        modeled_carry_30d_usd=money(carry_day * 30),
        maximum_loss="unbounded" if mechanics == "short" else None,
    )


def option_case(name, spot, legs, *, protected=False):
    """Same-date listed contract economics using independent public last trades with modeled widths."""
    if not legs:
        raise ValueError("missing option legs")
    m = legs[0][0]["multiplier"]
    if m != 100 or any(
        l["multiplier"] != m
        or l["expiry"] != legs[0][0]["expiry"]
        or l["underlying"] != legs[0][0]["underlying"]
        for l, _ in legs
    ):
        raise ValueError("inconsistent package")
    typed = [(l["kind"], float(l["strike"]), side) for l, side in legs]
    premiums = [(num(l["public_price"]), side) for l, side in legs]
    if any(p <= 0 for p, _ in premiums):
        raise ValueError("invalid public premium")
    debit = sum(p * side for p, side in premiums)
    width = (
        num(legs[1][0]["strike"]) - num(legs[0][0]["strike"]) if len(legs) > 1 else None
    )
    if debit <= 0 or width is not None and (width <= 0 or debit >= width):
        raise ValueError("independent trades do not form a valid debit")
    fees = sum(max(D(".05"), p * D(".03")) * m + 1 for p, _ in premiums)
    if protected:
        fees += charge(D(m)) + SLIP * spot * m
    one = debit * m + fees + (spot * m if protected else 0)
    quantity = int(BUDGET / one)
    required = quantity * one
    one_pnl = {}
    for k, shock in SHOCKS.items():
        expiration = num(payoff(float(spot * (1 + shock)), typed, float(debit), m))
        expiration += spot * shock * m if protected else 0
        one_pnl[k] = expiration - fees
    return dict(
        route=name,
        holdings={"packages": str(quantity)},
        one_package_entry_usd=money(one),
        committed_usd=money(required),
        cash_left_usd=money(BUDGET - required),
        entry_cost_usd=money(fees * quantity),
        scenario_pnl_usd={k: money(v * quantity) for k, v in one_pnl.items()},
        one_package_pnl_usd={k: money(v) for k, v in one_pnl.items()},
        one_package_max_loss_usd=money(
            max(D(0), one - m * num(legs[0][0]["strike"])) if protected else one
        ),
        expiry=legs[0][0]["expiry"],
        pnl_basis="expiry intrinsic value; assumed cash equivalent, no early assignment or exercise fees",
    )


def calculate(evidence):
    prices = {s: num(q["price"]) for s, q in evidence["public_equities"].items()}
    cases = [stock_case("cash", {}, prices)]
    for symbol, tag in (
        ("BRBR", "ordinary_stock"),
        ("CRM", "ordinary_stock"),
        ("SCHB", "unleveraged_etf"),
        ("QQQ", "unleveraged_etf"),
        ("TQQQ", "leveraged_etf"),
        ("SQQQ", "inverse_etf"),
    ):
        if symbol in prices:
            cases.append(
                stock_case(
                    tag + "/" + symbol,
                    {symbol: largest_qty(BUDGET, prices[symbol], False)},
                    prices,
                )
            )
    cases.append(
        stock_case("whole_share_utilization", best_integer_lots(prices), prices)
    )
    if "QQQ" in prices:
        cases.append(
            stock_case(
                "fractional/QQQ",
                {"QQQ": largest_qty(BUDGET, prices["QQQ"], True)},
                prices,
            )
        )
    if "QQQ" in prices and "SQQQ" in prices:
        hedge = largest_qty(BUDGET / 4, prices["SQQQ"], True)
        residual = BUDGET - equity_cost(hedge, prices["SQQQ"])
        q = largest_qty(min(residual, hedge * prices["SQQQ"] * 3), prices["QQQ"], True)
        cases.append(
            stock_case(
                "fractional_index_and_inverse_hedge", {"QQQ": q, "SQQQ": hedge}, prices
            )
        )
    if "BRBR" in prices:
        shares = largest_qty(BUDGET * D("1.25"), prices["BRBR"], False)
        cases.append(
            stock_case(
                "hypothetical_margin_1.25x",
                {"BRBR": shares},
                prices,
                mechanics="margin",
            )
        )
        shares = (BUDGET * D(".5") / prices["BRBR"]).to_integral_value(
            rounding=ROUND_FLOOR
        )
        cases.append(
            stock_case(
                "hypothetical_short_half_equity",
                {"BRBR": -shares},
                prices,
                mechanics="short",
            )
        )
    gaps = []
    for symbol, o in evidence["public_options"].items():
        for route, group, protect in (
            ("call", ["call"], False),
            ("put", ["put"], False),
            ("vertical", ["call", "higher_call"], False),
            ("protective_put", ["put"], True),
        ):
            try:
                legs = [(o[k], 1 if i == 0 else -1) for i, k in enumerate(group)]
                cases.append(
                    option_case(
                        route + "/" + symbol, prices[symbol], legs, protected=protect
                    )
                )
            except (KeyError, ValueError) as exc:
                gaps.append({"route": route + "/" + symbol, "reason": str(exc)})
    return {"scenarios": cases, "unpriced_routes": gaps}


def display(evidence, result):
    r = evidence["decision"]
    profile = evidence["broker"]
    acc = profile["account"]
    asof = evidence["completed_at"]
    entitlements = {
        k: profile["us_quote_entitlements"][k]
        for k in ("stock", "option")
        if k in profile["us_quote_entitlements"]
    }
    lines = [
        "# $290 cash-start portfolio simulation",
        "",
        f"Observed {asof}. All alternatives start with $290 cash and zero shares. Opening positions, new deposits and actual orders in the simulation are zero.",
        "",
        f"Decision packet `{r['slot']}` contained {r['cases']} opportunity records and {len(r['eligible_entries'])} simulated-entry candidates. {r['status']}",
        "",
        "## Allocation and stress",
        "",
        "| Independent scenario | Holdings | Cash committed | Cash left | Modeled entry cost | −10% | Flat | +10% |",
        "|---|---|---:|---:|---:|---:|---:|---:|",
    ]
    for s in result["scenarios"]:
        a = s["scenario_pnl_usd"]
        h = ", ".join(f"{v} {k}" for k, v in sorted(s["holdings"].items())) or "Cash"
        lines.append(
            f"| {s['route']} | {h} | {s['committed_usd']:.2f} | {s['cash_left_usd']:.2f} | {s['entry_cost_usd']:.2f} | {a['down_10pct']:+.2f} | {a['flat']:+.2f} | {a['up_10pct']:+.2f} |"
        )
    lines += [
        "",
        "The whole-share allocation maximizes the independently marked market value across BRBR, CRM and SCHB after modeled trading costs. Each scenario is a separate use of the same capital. There is no probability estimate or compounded-return forecast.",
        "",
        "Equity scenarios charge $2.02 plus $0.05 per whole or partial share per side and five basis points of slippage per side. Stock stresses include a modeled exit. Leveraged and inverse fund returns approximate one day's stated Nasdaq-100 multiple. The JSON also includes a two-day +10% move followed by a full underlying reversal. Margin and short sensitivities use 8% annual financing or borrow cost and omit dividends, recalls and forced sales. A direct short has unbounded loss.",
        "",
        "Option rows use timestamped independent public last trades, including stale contracts. The assumed half-spread per leg is the larger of $0.05 and 3% of premium, plus $1 per contract at entry. The stress is terminal intrinsic value at expiry, including premium and entry costs, with no early assignment or exercise charges. A fresh Moomoo indication and an actual broker preview are separate checks. Values for one package that exceeds the budget appear in the JSON.",
        "",
        "## Actual account evidence",
        "",
        f"US account type {acc['type']}. Verified USD net assets {acc['nav']}. Cash-only power {acc['cash_power']}. Source-reported settled cash {acc['settled_field']}. Quote entitlements {entitlements}.",
        "",
        "| Security | Cash capacity | Fractional size returned | Incremental margin capacity | Short capacity | Broker book at individual receipt |",
        "|---|---|---|---|---|---|",
    ]
    for sym in SYMBOLS:
        a = profile["stocks"].get(sym, {})
        lines.append(
            f"| {sym} | {a.get('some_cash_units')} | {a.get('fractional_maximum')} | {a.get('incremental_margin_units')} | {a.get('short_units')} | {a.get('book_status', 'unverified')} |"
        )
    lines += [
        "",
        "The security-specific maximum is a pretrade estimate. Positive fractional sizing does not validate the live adapter's handling of partial shares. The original and accelerated live sleeves use their respective instrument and decision policies. A margin account below $2,000 is restricted to cash trades under the broker’s US rules.",
        "",
        "| Underlying | Call / put capacity (one contract) | Combo preview | Executable atomic quote |",
        "|---|---|---|---|",
    ]
    for sym, o in profile["options"].items():
        lines.append(
            f"| {sym} | {o.get('call_capacity', 'unknown')} / {o.get('put_capacity', 'unknown')} | {o.get('combo_status', 'unverified')} | {o.get('firm_atomic_quote_verified', False)} |"
        )
    if evidence.get("schema", 1) >= 2:
        lines += ["", "### Independent option trade clocks", ""]
        for sym, o in sorted(evidence["public_options"].items()):
            for key, term in sorted(o.items()):
                ob = term["public_observation"]
                lines.append(
                    f"- {sym} {key.replace('_', ' ')} used {ob['symbol']} at {ob['at']}, {ob['age_seconds'] / 60:.1f} minutes old at retrieval."
                )
    lines += [
        "",
        "The broker did not supply the account’s formal option-approval level. Actual contractual protection requires a matching deliverable lot. An indicative combo quote or a successful preview cannot establish atomic execution or guarantee approval. The hypothetical hedge may use fractional units that currently lack an end-to-end execution test.",
        "",
        f"Public quote and contract timestamps, funding and borrow indications, account-specific diagnostics, and package-level outcomes are in the replay JSON. Unpriced routes: {len(result['unpriced_routes'])}.",
        "",
        "[Broker account types](https://www.moomoo.com/us/support/topic4_275) · [Options permissions](https://www.moomoo.com/us/support/topic4_316) · [Fractional trading](https://www.moomoo.com/us/support/topic4_480) · [Fee schedule](https://www.moomoo.com/us/support/topic4_66)",
    ]
    return "\n".join(lines) + "\n"


def replay(path):
    doc = json.loads(custody.read(path, private=True))
    evidence, result = doc["evidence"], doc["result"]
    if calculate(evidence) != result:
        raise ValueError("scenario replay differs")
    if display(evidence, result).encode() != custody.read(
        path.with_name("simulation.md"), private=True
    ):
        raise ValueError("rendered simulation differs")
    return evidence, result


def latest_verified(home, asof):
    """Return today's most recent complete simulation at the publisher cutoff. Never collect."""
    try:
        cutoff = stamp(asof)
        local = cutoff.astimezone(NY)
        start = local.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(UTC)
        latest = None
        # The producer names storage in UTC. An Eastern calendar day spans two UTC directories.
        for utc_day in sorted({start.date(), cutoff.date()}):
            folder = custody.private_directory(
                home, Path(home) / "simulations" / str(utc_day)
            )
            if folder is None:
                continue
            for candidate in folder.iterdir():
                if not re.fullmatch(r"\d{2}-\d{2}-\d{2}\.\d{6}", candidate.name):
                    continue
                clock = datetime.strptime(candidate.name, "%H-%M-%S.%f").time()
                instant = datetime.combine(utc_day, clock, UTC)
                if start <= instant <= cutoff and (
                    latest is None or instant > latest[0]
                ):
                    latest = instant, candidate
        if latest is None:
            return None
        instant, candidate = latest
        receipt = custody.private_directory(home, candidate)
        source = receipt / "simulation.json"
        evidence, result = replay(source)
        finished = stamp(evidence["completed_at"])
        decision = evidence["decision"]
        cash = result["scenarios"][0]
        entries = decision["eligible_entries"]
        if (
            finished != instant
            or stamp(evidence["started_at"]) > finished
            or stamp(decision["sealed_at"]) > finished
            or type(evidence["hypothetical_cash_usd"]) not in (int, float)
            or evidence["hypothetical_cash_usd"] != BUDGET
            or type(decision["cases"]) is not int
            or not isinstance(entries, list)
            or len(entries) > decision["cases"]
            or cash["route"] != "cash"
            or cash["holdings"]
            or cash["committed_usd"] != 0
            or cash["cash_left_usd"] != BUDGET
        ):
            raise ValueError("simulation cutoff or cash account mismatch")
        return dict(
            status="verified",
            report_path=str(source.with_suffix(".md")),
            completed_at=evidence["completed_at"],
            decision_entry_count=len(entries),
            cases=decision["cases"],
            hypothetical_cash_usd=int(BUDGET),
            cash_held=int(BUDGET) if not entries else None,
        )
    except (
        ValueError,
        OSError,
        UnicodeError,
        TypeError,
        KeyError,
        IndexError,
        ArithmeticError,
        AttributeError,
        OverflowError,
    ):
        return {
            "status": "unavailable",
            "reason": "local simulation evidence failed verification",
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--observe", action="store_true")
    mode.add_argument("--replay", type=Path)
    args = parser.parse_args()
    if args.observe:
        from .simulation_observation import collect

        evidence = collect()
        result = calculate(evidence)
        # Every rerun has its own immutable observation. Nothing here is an order journal.
        instant = evidence["completed_at"]
        folder = HOME / instant[:10] / instant[11:26].replace(":", "-")
        custody.private_directory(HOME.parent, folder, create=True)
        custody.publish(
            folder / "simulation.json",
            json.dumps(
                {"evidence": evidence, "result": result},
                indent=2,
                sort_keys=True,
                allow_nan=False,
            ).encode(),
            private=True,
        )
        custody.publish(
            folder / "simulation.md", display(evidence, result).encode(), private=True
        )
        print(folder)
    else:
        _, result = replay(args.replay)
        print(f"Verified {len(result['scenarios'])} portfolio scenarios.")


if __name__ == "__main__":
    main()
