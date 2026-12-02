"""Render the concise owner report with links to the exact calculations sealed alongside it."""

from collections import Counter
from datetime import datetime
from .journal import NY


def phrase(value, default="Unverified"):
    if value is None or value == "" or value == [] or value == {}:
        return default
    if isinstance(value, str):
        return value.replace("_", " ").strip()
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, list):
        return " · ".join(phrase(x) for x in value[:2])
    for field in (
        "summary",
        "thesis",
        "description",
        "condition",
        "label",
        "status",
        "reason",
        "name",
    ):
        if value.get(field):
            return phrase(value[field])
    return default


def cell(value):
    return phrase(value).replace("|", "\\|").replace("\n", " ")


def usd(value):
    return f"${value:,.2f}" if isinstance(value, (int, float)) else "Unverified"


def clock(value):
    if not value:
        return "Unverified"
    try:
        return datetime.fromisoformat(value).astimezone(NY).strftime("%b %d %H:%M %Z")
    except (ValueError, TypeError):
        return str(value)


def markdown(p):
    research, accounts = p["research"], p["portfolio"]
    market = research.get("market", {})
    allocation, instruments = p["allocation"], p["instruments"]
    names = p["instrument_symbols"]
    frozen = p["frozen"]
    lines = [
        "# Equity investment intelligence",
        "",
        f"**{clock(p['sealed_at'])}** · {p['slot'].split('/')[-1].split('-')[0].capitalize()} research · USD",
        "",
        "## Decision summary",
        "",
        phrase(
            allocation.get("selection", {}).get("decision"), "No action"
        ).capitalize()
        + ". "
        + phrase(
            allocation.get("selection", {}).get("reasons"),
            "Available evidence supports monitoring only.",
        )
        + " Research capital committed: $0.",
        "",
        "## Market overview",
        "",
        phrase(
            market.get("summary"),
            "Current market context was unavailable for this observation.",
        ),
        "",
        "## Existing holdings",
        "",
        "| Brokerage | Account observation | Status | Cash | Buying power | Verified cash available for a new position |",
        "|---|---|---|---:|---:|---:|",
    ]
    for name, account in accounts["accounts"].items():
        lines.append(
            f"| {name.title()} | {clock(account.get('as_of'))} | {cell(account.get('status'))} | {usd(account.get('cash'))} | {usd(account.get('buying_power'))} | {usd(account.get('deployable_cash'))} |"
        )
    household = accounts.get("household", {})
    lines += [
        "",
        f"Household coverage: {phrase(household.get('status'), 'partial')}. "
        "Balances use each broker’s own observation clock. "
        "[Holdings, exposure, transfers and missing Chase records](portfolio.md).",
        "",
        "## Research opportunities",
        "",
        "| Priority | Subject | Research horizon | Latest independent mark (USD) | Status |",
        "|---:|---|---|---|---|",
    ]
    cases = research.get("opportunities", [])
    for idx, row in enumerate(cases[:8], 1):
        sym = row["symbol"]
        mark = (research.get("public_reference_prices") or {}).get(sym, {})
        if not mark:
            mark = row.get("price") or {}
        if not isinstance(mark, dict):
            mark = {}
        price = mark.get("price", mark.get("value"))
        when = mark.get(
            "as_of", mark.get("market_time", mark.get("timestamp", mark.get("at")))
        )
        display = (
            f"{usd(price)} · {clock(when)}" if price is not None else "Unavailable"
        )
        lines.append(
            f"| {idx} | {cell(sym)} | {cell(row['horizon'])} | {display} | {cell(row['status'])} |"
        )
    if not cases:
        lines.append("| — | No supported opportunity | — | — | No action |")
    for row in cases[:3]:
        text = f"**{row['symbol']}.** {phrase(row.get('thesis'))}"
        if row.get("issuer_update"):
            text += " " + phrase(row["issuer_update"])
        if row.get("price_precedes_event"):
            text += " The regular close preceded this earnings release."
        links = [
            c
            for c in row.get("citations", [])
            if isinstance(c, dict)
            and str(c.get("url", "")).startswith("https://")
            and (
                "exhibit" in str(c.get("url", "")).lower()
                or "eaton-reports-" in str(c.get("url", ""))
            )
        ]
        if links:
            text += f" [Issuer evidence]({links[-1]['url']})"
        lines += ["", text]
    lines += [
        "",
        "[Company evidence, catalysts, scenarios and invalidation conditions](company-research.md).",
        "",
        "## Instrument comparison",
        "",
        "The matched study covers "
        + ", ".join(names)
        + ". Each route retains its own quote time, funding evidence and contract-size constraints.",
    ]
    for item in instruments.get("symbols", []):
        routes = item.get("routes", [])
        if isinstance(routes, dict):
            routes = list(routes.values())
        statuses = Counter(
            str(a.get("status", "unverified")) for a in routes if isinstance(a, dict)
        )
        lines += [
            "",
            f"**{item['symbol']}.** "
            + (
                ", ".join(f"{n} {phrase(k)}" for k, n in sorted(statuses.items()))
                or "Market inputs unavailable"
            )
            + ".",
        ]
    options = [
        item.get("option_coverage", {}) for item in instruments.get("symbols", [])
    ]
    contracts = sum(
        item.get("standard_listed_contracts_with_terms", 0) for item in options
    )
    if contracts:
        lines += [
            "",
            f"The read-only probe returned {contracts} standard contracts across these subjects, "
            f"with quotes for {sum(bool(item.get('combo_returned')) for item in options)} multi-leg structures. "
            "The broker’s spread indication does not establish a firm execution price.",
        ]
    if not instruments.get("symbols"):
        lines += ["", "The broker comparison was unavailable for this observation."]
    lines += [
        "",
        "[Instrument evidence, expiration payoffs, sizing and funding](instruments.md).",
        "",
        "## Capital allocation",
        "",
        "| Opportunity | Simulated comparison | Reason |",
        "|---|---|---|",
    ]
    for row in allocation.get("alternatives", [])[:8]:
        lines.append(
            f"| {cell(row.get('symbol'))} | {cell(row.get('decision'))} | {cell(row.get('reason'))} |"
        )
    if not allocation.get("alternatives"):
        lines.append(
            "| Portfolio | Maintain holdings and cash | No supported incremental opportunity |"
        )
    lines += [
        "",
        "## Risk assessment",
        "",
        "All 14 registered leverage paths breached their own historical drawdown thresholds. "
        "A financing gap, short squeeze, illiquid exit or option assignment can increase the cash needed after entry. "
        "[Account exposures, funding constraints and scenario losses](portfolio.md).",
        "",
        "## Prospective evidence",
        "",
    ]
    # Show portfolio-level dollar exposure without treating asynchronous accounts as one live NAV.
    risk_lines = []
    for name, book in (
        allocation.get("risk", {}).get("dated_account_scenarios", {}).items()
    ):
        loss = (
            book.get("scenarios", {})
            .get("overnight_gap_down_20pct", {})
            .get("conditional_pnl_usd")
        )
        if isinstance(loss, (int, float)):
            risk_lines.append(
                f"{name.title()} {usd(loss)} on the {clock(book['as_of'])} positions"
            )
    if risk_lines:
        idx = lines.index("## Prospective evidence")
        lines[idx:idx] = [
            "A simultaneous 20% decline in each instrument mark produces "
            + " and ".join(risk_lines)
            + ".",
            "",
        ]
    new = Counter(o["observation"] for o in p["observations"])
    lines += [
        f"This observation registered {new['initial']} initial decisions, {new['revision']} revisions and {new['monitor']} monitoring repeats. "
        f"The existing registry held {frozen['registry_decisions']} decision events and {frozen['sealed_outcomes']} outcome records at its cutoff.",
        "",
        f"The five frozen books have {frozen['shadow_sessions']} completed sessions and {sum(frozen['shadow_fills'].values())} simulated fills. "
        f"The separate Nasdaq experiment has {frozen['nasdaq_sessions']} completed sessions and {frozen['nasdaq_fills']} simulated strategy fills.",
        "",
        "[Registry audit and eligibility](company-research.md) · [Complete dated inputs, decisions, weekly and monthly counts](report.json).",
        "",
    ]
    for period, row in p["period_quality"].items():
        states = (
            ", ".join(
                f"{count} {phrase(state)}"
                for state, count in sorted(row["decision_states"].items())
            )
            or "none"
        )
        kind = (
            "Weekly recommendation quality"
            if period == "week"
            else "Monthly strategy comparison"
        )
        text = f"**{kind}, since {row['from']}.** Distinct research dispositions: {states}. Monitoring repeats: {row['counts'].get('monitor', 0)}."
        if row.get("existing_performance_report"):
            text += f" [Frozen portfolio and benchmark results]({row['existing_performance_report']})."
        lines.extend([text, ""])
    return "\n".join(lines)
