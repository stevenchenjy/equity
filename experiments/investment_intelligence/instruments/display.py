"""Plain Markdown for terminal display or the separately sanitized owner report."""


def fmt(value, places=2):
    return "unknown" if value is None else f"{value:,.{places}f}"


def observed_fields(row, keys):
    return " / ".join(
        str(row[k]) if row.get(k) is not None else "unavailable" for k in keys
    )


def render(report):
    retained = report["scope"] == "private_retained"
    out = [
        "## Instrument alternatives",
        "",
        f"{report['session'].replace('_', ' ')}. Observations completed {report['completed_at']}. The reference is ${report['research_reference_usd']:,} of hypothetical exposure. All routes are research scenarios.",
        "",
    ]
    validation = report.get("market_hours_validation", {})
    if validation:
        status = validation["status"]
        if status == "pending_regular_session":
            out.append(
                f"The sample finished outside regular hours. The next eligible regular session opens at {validation['next_regular_open']}. The scheduled callback will record its own observation time."
            )
        elif status == "regular_sample_unavailable":
            out.append(
                "The callback could not verify a complete regular-session collection window. The next regular callback will retry."
            )
        else:
            basis = (
                "Fixture"
                if status == "fixture_regular_sample"
                else "Authenticated callback in scheduled regular hours"
            )
            out.append(
                f"{basis} sample. {validation['synchronized_vertical_count']} of {len(validation['subjects'])} subjects had a current underlying and both call-leg provider books at completion. The broker confirmed regular sessions and usable security states for {validation['provider_confirmed_synchronized_vertical_count']} of those sets. No independently timestamped firm complex quote was available."
            )
        out.append("")
    by_symbol = {x["symbol"]: x for x in validation.get("subjects", [])}
    for item in report["symbols"]:
        out.extend([f"### {item['symbol']}", ""])
        check = by_symbol.get(item["symbol"])
        if check:
            session_info = check["provider_sessions"].get("underlying", {})
            session_name = (
                (session_info.get("provider_state") or "unavailable")
                .replace("_", " ")
                .lower()
            )
            states = ", ".join(
                f"{k.replace('_', ' ')} {v['status'].replace('_', ' ')}"
                for k, v in check["leg_books"].items()
            )
            out.append(
                f"The broker reported {session_name} for the underlying. At the sample cutoff its provider book was {check['underlying_book']['status'].replace('_', ' ')}. Option book checks returned {states}. Vertical pricing used {check['vertical_price_evidence'].replace('_', ' ')}."
            )
            missing = check.get("missing_fields_by_leg") or {}
            for role, fields in missing.items():
                if fields:
                    out.append(
                        f"Missing {role.replace('_', ' ')} fields include {', '.join(name.replace('_', ' ') for name in fields)}."
                    )
            out.append("")
        public = item.get("public_illustration")
        if retained:
            routes = [
                r["id"].replace("_", " ")
                for r in item["routes"]
                if r["status"] == "indicative"
            ]
            option = item["option_coverage"]
            out.append(
                f"Indicative comparisons cover {', '.join(routes) or 'no priced alternative'}. The option check had {option['standard_listed_contracts_with_terms']} standard contracts with terms. Complete Greeks, IV, volume and open interest = {option['greeks_iv_volume_oi_available']}. All leg books within five seconds = {option['current_5s_leg_books']}. No portfolio or order has been approved."
            )
            out.append("")
            if public:
                out.append(
                    f"Illustrative 30-day option stress uses the independent underlying reference of ${fmt(public['reference_price'])} at {public['reference_date']}, a ${fmt(public['strike'])} hypothetical strike, 30% IV and a 100-share multiplier. The modeled call costs ${fmt(public['long_call_premium_usd'])}. One day of decay changes its value by ${fmt(public['call_one_day_decay_usd'])}. A ten-point IV increase changes it by ${fmt(public['call_plus_10_vol_points_usd'])}. The modeled put's expiry P&L after a 30% decline is ${fmt(public['long_put_down_30pct_expiry_pnl_usd'])}. This is a model, with no observed option premium. Source [{item['symbol']} reference]({public['source']})."
                )
                vertical = public["illustrative_bull_call_spread"]
                out.append(
                    f"The illustrative call spread uses strikes ${fmt(vertical['lower_strike'])}/${fmt(vertical['upper_strike'])}, breaks even at ${fmt(vertical['modeled_breakeven'])}, and has a maximum gain of ${fmt(vertical['modeled_max_lot_gain_usd'])} and maximum loss of ${fmt(vertical['modeled_max_lot_loss_usd'])} at expiry before costs. On the same reference, {public['illustrative_shares_for_reference']} shares lose ${fmt(-public['illustrative_reference_share_gap_loss_usd'])} on a 30% overnight decline. Financing half the share cost at an assumed 6.5% costs ${fmt(public['illustrative_margin_interest_30d_at_6_5pct_usd'])} over 30 days."
                )
                out.append("")
            continue
        underlying = item["observations"]["underlying"]
        close = underlying.get("regular_close") or {}
        book = underlying.get("book") or {}
        out.append(
            f"Last reported mark ${fmt(underlying.get('mark'))} at {underlying.get('asof') or 'unavailable'}, received {underlying.get('received_at') or 'unavailable'}. Regular-session close ${fmt(close.get('price'))} at {close.get('asof') or 'unavailable'}. One venue {book.get('venue', 'unavailable')}, bid ${fmt(book.get('bid'))} × {fmt(book.get('bid_size'), 0)}, ask ${fmt(book.get('ask'))} × {fmt(book.get('ask_size'), 0)}, exchange time {book.get('asof') or 'unavailable'}. Annualized volatility from recent regular closes: {fmt(close.get('annualized_realized_vol'))} as a decimal."
        )
        out.append("")
        out.extend(
            [
                "| Alternative | Status | Research units | Capital $ | Entry cost $ | Delta exposure $ | −30% scenario P&L $ | +15% scenario P&L $ |",
                "|---|---|---:|---:|---:|---:|---:|---:|",
            ]
        )
        for r in item["routes"]:
            label = r["id"].replace("_", " ") + (
                " (" + r["instrument"] + ")" if r.get("instrument") else ""
            )
            out.append(
                f"| {label} | {r['status']} | {fmt(r['quantity'], 0)} | {fmt(r['capital_required_usd'])} | {fmt(r['estimated_execution_cost_usd'])} | {fmt(r['initial_delta_dollars'])} | {fmt(r['scenario_pnl_usd'].get('-0.3'))} | {fmt(r['scenario_pnl_usd'].get('0.15'))} |"
            )
        out.extend(
            [
                "",
                "Stock/fund outcomes are immediate shocks at the modeled entry spread, slippage and fee. Option dollar columns show one whole package at expiry. A zero research-sized quantity can still have a nonzero per-package payoff. Protective economics include a hypothetical covered share lot when actual full-lot ownership is unverified. Cash and maintain are incremental controls on the common existing book.",
                "",
            ]
        )
        opts = item["options"]
        legs = opts.get("legs", {})
        if legs:
            out.extend(
                [
                    "| Contract | Strike | Bid/ask | Size bid/ask | Volume/OI | IV % | Δ / Γ / Θ / V | Quote as of |",
                    "|---|---:|---:|---:|---:|---:|---|---|",
                ]
            )
        for leg in legs.values():
            out.append(
                f"| {leg['code']} ({leg['style']}, {leg['expiry']}, ×{leg['multiplier']}) | {leg['strike']} "
                f"| {observed_fields(leg, ('bid', 'ask'))} | {observed_fields(leg, ('bid_size', 'ask_size'))} "
                f"| {observed_fields(leg, ('volume', 'open_interest'))} | {observed_fields(leg, ('option_implied_volatility',))} "
                f"| {observed_fields(leg, ('delta', 'gamma', 'theta', 'vega'))} | {leg['asof']} ({leg['venue']}) |"
            )
        out.append("")
        combo = opts.get("combo")
        if combo:
            out.append(
                f"Provider vertical indication for one long call and one higher-strike short call. "
                f"Bid / ask {observed_fields(combo, ('bid', 'ask'))} and displayed sizes "
                f"{observed_fields(combo, ('bid_size', 'ask_size'))}. Received {combo.get('received_at') or 'at an unavailable time'}. "
                "The provider supplies no exchange timestamp or verified firm atomic quote for this package."
            )
            out.append("")
        byid = {r["id"]: r for r in item["routes"]}
        packages = [
            *byid["long_options"].get("alternatives", {}).items(),
            ("bull_call_vertical", byid["defined_risk_spread"]),
            ("protective_put_with_share_lot", byid["protective_put"]),
        ]
        for name, p in packages:
            if not p.get("indicative"):
                continue
            sens = p["sensitivity"]
            gain = (
                "unbounded"
                if p["gain_unbounded"]
                else "$" + fmt(p["maximum_theoretical_gain_usd"])
            )
            gap = p.get("overnight_gap", {})
            out.append(
                f"- **{name.replace('_', ' ')}.** Indicative premium ${fmt(p['premium_per_share'])}/share, breakeven ${fmt(p['break_even_underlying'])}. One-package maximum theoretical gain {gain}, maximum loss ${fmt(p['maximum_theoretical_loss_usd'])}. A ten-point IV increase changes modeled value by ${fmt(sens.get('plus_10_vol_points_usd'))}. One day passing changes it by ${fmt(sens.get('one_day_time_change_usd'))}. A separate 30% overnight gap produces modeled package P&L of ${fmt(gap.get('one_package_iv_unchanged_usd'))} at unchanged IV or ${fmt(gap.get('one_package_iv_plus_10_points_usd'))} after a ten-point IV rise. {p.get('owned_lot_feasibility', '').replace('_', ' ')}"
            )
        out.append("")
        for r in item["routes"]:
            if r.get("funding"):
                f = r["funding"]
                out.append(
                    f"- **{r['id'].replace('_', ' ')}.** Indicative initial/maintenance fractions {fmt(f['observed_initial_ratio'], 3)} / {fmt(f['observed_maintenance_ratio'], 3)}. Assumed 30-day carry at 3%, 6.5%, and 12%: {', '.join('$' + fmt(i) for i in f['carry_cost_30d_by_assumed_apr'].values())}. Stress maintenance deficit ${fmt(f.get('stress_margin_deficit_usd'))}. Indicative short reference rate {fmt(f.get('provider_reference_short_rate'), 5)} as a decimal. Committed financing, short locate, recall terms and account permission remain unresolved."
                )
            if r.get("reset"):
                out.append(
                    f"- **{r['instrument']} daily reset.** A +10% move followed by the exact reversal produces a modeled ETF change of {r['reset']['modeled_round_trip_fund_return']:.2%} before tracking and fees."
                )
        protection = byid["protective_put"]
        for broker, stress in item["portfolio_stress"].items():
            coverage = protection["account_feasibility"].get(broker, {})
            lot_count = coverage.get("covered_contracts_verified_from_fresh_lots")
            covered_pnl = protection.get("post_gap_issuer_pnl_by_account", {}).get(
                broker
            )
            out.append(
                f"- **{broker.title()} ({stress['coverage']}).** A parallel 20% decline in each reported instrument’s own mark changes the book by ${fmt(stress['correlated_loss_usd'])}. A separate 30% issuer gap changes existing issuer exposure by ${fmt(stress['existing_issuer_gap_pnl_usd'])}. Verified full lots for protection are {fmt(lot_count, 0)}. Modeled issuer gap P&L with one owned lot protected is ${fmt(covered_pnl)}."
            )
        out.extend(
            [
                "",
                "Exercise and assignment can create stock and settlement obligations. An American short call can be assigned early. Actual deliverables, account permissions and complex-book size still need verification.",
                "",
            ]
        )
    out.extend(
        [
            "All fourteen previously tested fixed/adaptive profile paths breached their registered drawdown thresholds. Immediate shocks and recovery calculations are stress cases, with no assigned probabilities."
            if report["risk_profiles"]
            else "Historical profile evidence was unavailable at the requested cutoff.",
            "",
        ]
    )
    out.extend(
        [
            "| Historical profile | Drawdown threshold | Fixed drawdown | Adaptive drawdown | Full-target −30% loss | Gain to recover |",
            "|---|---:|---:|---:|---:|---:|",
        ]
    )
    fixed = {r["profile"]: r for r in report["risk_profiles"] if r["policy"] == "fixed"}
    for row in report["risk_profiles"]:
        if row["policy"] != "adaptive":
            continue
        prior = fixed[row["profile"]]
        recovery = row["recovery_required_from_scenario"]
        gain = f"{recovery:.1%}" if recovery is not None else "capital exhausted"
        out.append(
            f"| {row['profile']} | {row['registered_drawdown_threshold']:.1%} | {prior['historical_max_drawdown']:.1%} | {row['historical_max_drawdown']:.1%} | {-row['instantaneous_underlying_minus_30pct_at_full_target']:.0%} | {gain} |"
        )
    out.extend(
        [
            "",
            "Each shock assumes the profile starts at its full target leverage. The table applies no liquidation or adaptive de-risking during an overnight gap. Owner risk tolerance and leverage approval remain undecided.",
            "",
        ]
    )
    if retained:
        out.append(
            "Inspect actual contract identities, prices, payoffs and source clocks in the on-demand owner viewer. `"
            + report["owner_live_command"]
            + "`"
        )
    return "\n".join(out)
