"""Private Markdown sections for the investment decision report."""


def fmt(x, percent=False):
    if x is None:
        return "unverified"
    return f"{x:.2%}" if percent else f"{x:,.2f}"


def label(text):
    return str(text).replace("_", " ").replace("|", "\\|").replace("\n", " ")


def render(portfolio, allocations):
    p = portfolio
    house = p["household"]
    lines = [
        "## Household and brokerage evidence",
        "",
        "| Brokerage | Mark or receipt | Coverage | NAV (USD) | Cash | Buying power | Verified settled cash | Verified deployable cash |",
        "|---|---|---|---:|---:|---:|---:|---:|",
    ]
    for k, a in p["accounts"].items():
        lines.append(
            f"| {k.title()} | {a['as_of'] or 'unavailable'} | {a['status']} | {fmt(a.get('nav'))} | {fmt(a.get('cash'))} | {fmt(a.get('buying_power'))} | {fmt(a.get('settled_cash'))} | {fmt(a.get('deployable_cash'))} |"
        )
    if house["current_nav"] is None:
        lines += [
            "",
            "A current household total is withheld because "
            + ", ".join(house["withheld_reasons"])
            + ".",
        ]
    else:
        lines += [
            "",
            f"Reconciled household NAV was USD {fmt(house['current_nav'])} at {house['as_of']}.",
        ]
    last = p["last_common_mark"]
    if last.get("close"):
        lines += [
            "",
            f"The last supported common close was {last['close']}. Mixed-basis household NAV was USD {fmt(last['gross_accrual_nav'])}, with gross exposure of {fmt(last['gross_exposure'], True)} and net exposure of {fmt(last['net_exposure'], True)}.",
        ]
    lines += [
        "",
        "| Brokerage | Dated holding | Signed units | Marked USD exposure |",
        "|---|---|---:|---:|",
    ]
    for k, a in p["accounts"].items():
        for h in a["holdings"]:
            lines.append(
                f"| {k.title()} | {label(h['symbol'])} | {fmt(h['units'])} | {fmt(h['market_value'])} |"
            )
    duplicates = ", ".join(e["symbol"] for e in house["duplicate_positions"])
    lines += [
        "",
        f"Common symbols across the dated inventories: {duplicates or 'none observed'}. Transfer coverage is {label(p['transfers']['coverage'])}. Linked postings are counted once. Unpaired bank postings lack an identified brokerage counterparty.",
        "",
        "### Settlement and brokerage constraints",
        "",
    ]
    for k, a in p["accounts"].items():
        lines.append(
            f"- **{k.title()}**. {label(a['settlement_status'])}. Open orders: {label(a['open_orders_status'])}. "
            + " ".join(a["constraints"])
        )
    for k, a in p["accounts"].items():
        latest = a.get("last_observed_order")
        if latest:
            lines.append(
                f"- {k.title()} last showed a {label(latest['status'])} {label(latest['side'])} order on {label(latest['ticker'])} at {latest['observed_at_et']}. Its current disposition is unverified."
            )
        if a.get("dated_settlement_estimates"):
            lines.append(
                f"- {k.title()} has {len(a['dated_settlement_estimates'])} recent fills with modeled settlement on or after the report date. Their proceeds are excluded from the cash budget."
            )
    periods = p["performance"]["household_windows"]
    if periods:
        lines += [
            "",
            "| Reconstructed household period | Sessions | Growth / period MWR | SPY | Active (pp) |",
            "|---|---:|---:|---:|---:|",
        ]
        for r in periods:
            lines.append(
                f"| {r['start']} to {r['end']} | {r['elapsed_sessions']} | {fmt(r['twr'], True)} | {fmt(r['spy_total_return'], True)} | {fmt(r['active_return'] * 100 if r['active_return'] is not None else None)} |"
            )
    lines += ["", "### Outstanding Chase evidence", ""] + [
        "- " + r for r in p["missing_chase_records"]
    ]
    lines += [
        "",
        "## Capital comparison",
        "",
        f"Simulated decision: **{label(allocations['selection']['decision'])}**. The comparison uses a separate USD 1,000 hypothetical sleeve. Existing holdings and marginal cash each have zero incremental turnover. The equal-notional control divides that sleeve among unique securities. Estimated stock costs per side use 5 bp half-spread, 2 bp adverse slippage and 1 bp commission with a one-cent minimum.",
        "",
        "| Candidate | Decision | Equal notional (USD) | Entry cost (USD) | Two-leg switch cost (USD) | Reason |",
        "|---|---|---:|---:|---:|---|",
    ]
    for r in allocations["alternatives"]:
        lines.append(
            f"| {label(r['symbol'])} | {label(r['decision'])} | {fmt(r['equal_notional_usd'])} | {fmt(r['modes']['use_cash']['modeled_entry_cost_usd'])} | {fmt(r['modes']['reallocate']['modeled_switch_cost_usd'])} | {r['reason']} |"
        )
    proposed = [
        r for r in allocations["alternatives"] if r["paper"]["conditional_units"]
    ]
    if proposed:
        lines += [
            "",
            "| Independently funded paper alternative | Shares | Source limit (USD) | Cash reserved (USD) |",
            "|---|---:|---:|---:|",
        ]
        for r in proposed:
            paper = r["paper"]
            lines.append(
                f"| {label(r['symbol'])} · {label(paper['decision'])} | {paper['conditional_units']} | {fmt(paper['limit_price_usd'])} | {fmt(paper['cash_reserved_usd'])} |"
            )
        lines += [
            "",
            "Paper proposals await their original triggers. Broker-specific deployability remains a separate observation.",
        ]
    if allocations["selection"].get("reallocation_comparisons"):
        for s in allocations["selection"]["reallocation_comparisons"]:
            lines += [
                "",
                f"Conditional paper reallocation from {s['from_symbol']} to {s['to_symbol']} supports {s['conditional_reinvestment_units']} shares after modeled costs, subject to the sale settling and the original buy terms remaining eligible.",
            ]
    scenarios = [
        (r["symbol"], s, z)
        for r in allocations["alternatives"]
        for s, z in r["scenarios"].items()
    ]
    if scenarios:
        lines += [
            "",
            "| Candidate | Adopted scenario | Conditional return | Difference from zero-carry cash after modeled round trip (USD) |",
            "|---|---|---:|---:|",
        ]
        for sym, s, z in scenarios:
            lines.append(
                f"| {label(sym)} | {label(s)} | {fmt(z['conditional_return'], True)} | {fmt(z['increment_vs_marginal_cash_after_exit_costs_usd'])} |"
            )
    else:
        lines += [
            "",
            "No adopted, comparable target with a supported horizon quantified incremental payoff relative to cash.",
        ]
    lines += [
        "",
        "### Portfolio risk at the dated marks",
        "",
        "| Brokerage | Dated gross exposure (USD) | All instrument marks −10% (USD) | Overnight gap −20% (USD) | Recovery after gap |",
        "|---|---:|---:|---:|---:|",
    ]
    for k, z in allocations["risk"]["dated_account_scenarios"].items():
        loss = z["scenarios"].get("overnight_gap_down_20pct", {})
        decline = z["scenarios"].get("correlated_decline_10pct", {})
        lines.append(
            f"| {k.title()} | {fmt(p['accounts'][k].get('gross_exposure_usd'))} | {fmt(decline.get('conditional_pnl_usd'))} | {fmt(loss.get('conditional_pnl_usd'))} | {fmt(loss.get('recovery_gain_required'), True)} |"
        )
    n = sum(
        z["pearson"] is not None
        for r in allocations["alternatives"]
        for z in r["correlation"].values()
    )
    lines += [
        "",
        f"The pinned price panels support {n} candidate–holding correlation estimates using 20–63 aligned sessions. Other pairs retain unmeasured correlation. All seven historical leverage/drawdown profiles breached their registered diagnostic thresholds with both fixed and adaptive sizing. Total household losses, financing, liquidation and close-out costs depend on unverified positions, product permissions, execution terms and settlement.",
    ]
    return "\n".join(lines) + "\n"
