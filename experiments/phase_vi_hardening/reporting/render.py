"""Human-readable companion to the machine-readable private period report."""


def num(value):
    return "—" if value is None else f"{value:,.2f}"


def pct(value):
    return "—" if value is None else f"{value * 100:,.2f}%"


def plain(value):
    return str(value).replace("|", "\\|").replace("\n", " ")


def table(lines, cols, rows):
    lines.extend(
        ["", "| " + " | ".join(cols) + " |", "|" + "|".join("---" for _ in cols) + "|"]
    )
    lines.extend("| " + " | ".join(plain(v) for v in row) + " |" for row in rows)
    lines.append("")


def aggregate(r):
    return dict(
        schema_version=r["schema_version"],
        frequency=r["frequency"],
        start=r["start"],
        end=r["end"],
        effective_cutoff=r["effective_cutoff"],
        evidence_class=r["evidence_class"],
        registered_at=r["registered_at"],
        period_status=r["period_status"],
        sample=r["sample"],
        registered_books=(len(r["books"]) if r["registered_at"] else 0),
        sealed_events=r["sealed_prefix"]["event_count"],
        simulated_fills=len(r["simulated_fills"]),
        unresolved_fills=r["unresolved_fills"],
        missed_close_count=len(r["coverage"]["missed_sessions"]),
        late_close_count=len(r["coverage"]["late_sessions"]),
        checked_health_at=r["collector_health"]["checked_at"],
        health_status=r["collector_health"]["status"],
        requested_checkpoint=r["requested_checkpoint"],
        checkpoint_status=r["checkpoint_status"],
    )


def markdown(r):
    sample = r["sample"]
    health = r["collector_health"]
    books = r["books"]
    lines = [
        f"# {r['frequency'].capitalize()} shadow portfolio report",
        "",
        f"{r['start']} through {r['end']}. Information cutoff {r['effective_cutoff']}. Window status **{r['period_status']}**.",
        "",
        f"Evidence class **{r['evidence_class'] or 'before registration'}**. The selected window contains **{sample['return_intervals']} completed return intervals**, including {sample['late_return_intervals']} late intervals. The verified journal prefix contains {r['sealed_prefix']['event_count']} event{'s' if r['sealed_prefix']['event_count'] != 1 else ''}.",
        "",
        "Descriptive results use simulated fills and costs. The registered primary comparison is evaluated only at its 756-session checkpoint.",
    ]
    if not sample["return_intervals"]:
        lines += [
            "",
            "No completed portfolio return interval was sealed for this window. Dashes mark unavailable results. The registered opening capital is $25,000 per book.",
        ]
    if r["requested_checkpoint"]:
        lines += [
            "",
            f"Registered checkpoint {r['requested_checkpoint']} is **{r['checkpoint_status']}**.",
        ]
        if r["sealed_checkpoint"]:
            table(
                lines,
                ["Registered comparison", "Status", "Mean daily log gap", "Holm p"],
                [
                    [
                        x["comparison"],
                        x["status"],
                        pct(x["mean_daily_log_difference"]),
                        num(x["holm_p"]),
                    ]
                    for x in r["sealed_checkpoint"]["payload"]["comparisons"]
                ],
            )
    lines += ["", "## Portfolio performance"]
    table(
        lines,
        [
            "Book",
            "Last mark",
            "Ending NAV ($)",
            "Period return",
            "Since inception",
            "Period max drawdown",
            "Inception max drawdown",
        ],
        [
            [
                b,
                x["closing_mark_session"] or "—",
                num(x["ending_nav"]),
                pct(x["period_return"]),
                pct(x["cumulative_return"]),
                pct(x["period_max_drawdown"]),
                pct(x["inception_max_drawdown"]),
            ]
            for b, x in books.items()
        ],
    )
    if sample["return_intervals"]:
        lines += [
            "Daily net returns by sealed close. The month table compounds all observed intervals in that calendar month through the final mark shown."
        ]
        table(
            lines,
            ["Close", *books],
            [
                [r["day"], *[pct(x["daily"][i]["daily"]) for x in books.values()]]
                for i, r in enumerate(next(iter(books.values()))["daily"])
            ],
        )
        table(
            lines,
            ["Calendar month through last mark", *books],
            [
                [
                    m,
                    *[
                        pct(x["calendar_month_to_last_mark"][m]["compounded_return"])
                        for x in books.values()
                    ],
                ]
                for m in next(iter(books.values()))["monthly_within_period"]
            ],
        )
    lines += [
        "",
        "## Benchmarks",
        "",
        "Compounded returns are paired on identical valid dates. An incomplete control has no full-period return. Each book has its own prior-beta SPY/cash control.",
    ]
    table(
        lines,
        [
            "Book",
            "Control",
            "Coverage (valid / observed)",
            "Paired control",
            "Book minus control (pp)",
        ],
        [
            [
                b,
                k,
                f"{p['paired_sessions']} / {sample['return_intervals']}",
                pct(p["paired_control_return"]),
                num(p["paired_difference_pp"]),
            ]
            for b, x in books.items()
            for k, p in x["benchmarks"].items()
        ],
    )
    lines += [
        "",
        "## Capital, turnover and costs",
        "",
        "Utilization is gross funded market value divided by NAV. Effective leverage nets underlying delta before taking absolute exposures. Signed turnover equals purchases less sales. Gross turnover divides total purchases plus sales by mean opening and daily closing NAV.",
    ]
    table(
        lines,
        [
            "Book",
            "Utilization",
            "Gross delta",
            "Net delta",
            "Effective leverage",
            "Spendable ($)",
            "Buy ($)",
            "Sell ($)",
            "Signed net ($)",
            "Gross turnover",
        ],
        [
            [
                b,
                pct(x["capital_utilization"]),
                pct((x["closing_exposure"] or {}).get("gross_leg_delta")),
                pct((x["closing_exposure"] or {}).get("net_delta")),
                pct((x["closing_exposure"] or {}).get("effective_leverage")),
                num((x["closing_exposure"] or {}).get("spendable")),
                *[
                    num(x["turnover"][k])
                    for k in ("buy_notional", "sell_notional", "signed_net_notional")
                ],
                pct(x["turnover"]["gross_traded_fraction"]),
            ]
            for b, x in books.items()
        ],
    )
    table(
        lines,
        [
            "Book",
            "Cash interest ($)",
            "Financing ($)",
            "Borrow ($)",
            "Fees ($)",
            "Spread ($)",
            "Slippage ($)",
            "Execution total ($)",
        ],
        [
            [
                b,
                *[
                    num(x["costs_usd"][k])
                    for k in (
                        "cash_interest",
                        "financing",
                        "borrow",
                        "fees",
                        "spread_cost",
                        "slippage",
                        "execution_total",
                    )
                ],
            ]
            for b, x in books.items()
        ],
    )
    lines += ["", "## Holdings and instrument use"]
    if any(x["positions"] for x in books.values()):
        table(
            lines,
            ["Book", "Symbol", "Instrument", "Closing units", "Funded weight"],
            [
                [b, s, p["instrument"], num(p["quantity"]), pct(p["funded_weight"])]
                for b, x in books.items()
                for s, p in (x["positions"] or {}).items()
            ],
        )
    else:
        lines += ["", "No marked nonzero holding in the available closing evidence."]
    if any(x["instruments"] for x in books.values()):
        table(
            lines,
            [
                "Book",
                "Instrument",
                "Fills",
                "Bought ($)",
                "Sold ($)",
                "Closing positions",
            ],
            [
                [
                    b,
                    k,
                    x["fills"],
                    num(x["buy_notional"]),
                    num(x["sell_notional"]),
                    x["ending_positions"],
                ]
                for b, book in books.items()
                for k, x in book["instruments"].items()
            ],
        )
    lines += ["", "## Attribution and decisions"]
    if sample["return_intervals"]:
        attrs = sorted({k for x in books.values() for k in x["attribution_usd"]})
        table(
            lines,
            ["P&L component ($)", *books],
            [
                [k, *[num(x["attribution_usd"].get(k)) for x in books.values()]]
                for k in attrs
            ],
        )
        table(
            lines,
            ["Sleeve P&L ($)", *books],
            [
                [k, *[num(x["engine_and_cash_pnl_usd"].get(k)) for x in books.values()]]
                for k in ("A", "B", "C", "D", "cash_and_funding", "residual")
            ],
        )
    table(
        lines,
        ["Engine", "Proposed", "Rejected", "Deferred", "No action"],
        [
            [
                e,
                *[
                    counts.get(k, 0)
                    for k in ("PROPOSED", "REJECTED", "DEFERRED", "NO_ACTION")
                ],
            ]
            for e, counts in r["recommendations"][
                "unique_opportunity_versions_by_engine"
            ].items()
        ],
    )
    reasons = r["recommendations"]["reasons"]
    if reasons:
        from collections import Counter

        total = Counter(
            (
                x["stage"],
                x["book"] or "shared",
                x["engine"] or "unknown",
                x["status"],
                x["reason"],
            )
            for x in reasons
        )
        table(
            lines,
            ["Stage", "Book", "Engine", "Status", "Reason", "Records"],
            [[*key, n] for key, n in sorted(total.items())],
        )
    lines += [
        "",
        f"Simulated fills {len(r['simulated_fills'])}. Unresolved decision or order links {r['unresolved_fills']}. Full identifiers, decision links and settlement dates are in the JSON trace.",
    ]
    if r["simulated_fills"]:
        table(
            lines,
            [
                "Date",
                "Book",
                "Engine",
                "Symbol",
                "Signed units",
                "Method",
                "Resolved",
                "Fill ID (prefix)",
            ],
            [
                [
                    f["day"],
                    f["book"],
                    f["engine"],
                    f["symbol"],
                    num(f["quantity"]),
                    f["method"],
                    f["resolved"],
                    f["fill_id"][:12],
                ]
                for f in r["simulated_fills"]
            ],
        )
    lines += [
        "",
        "## Coverage, risk and collector health",
        "",
        f"Latest eligible health receipt **{health['status']}** at {health['checked_at'] or 'unavailable'}. Recorded operating issues include {', '.join(health['issues']) or 'none in the receipt'}.",
    ]
    if health.get("stale_as_of"):
        lines += [
            "",
            "The selected health receipt was more than 90 minutes old at the reporting cutoff.",
        ]
    c = r["coverage"]
    table(
        lines,
        ["Observation", "Count or date"],
        [
            ["Observed closes, including any anchor", len(c["observed_closes"])],
            ["Missed due closes", ", ".join(c["missed_sessions"]) or "0"],
            ["Pending closes", ", ".join(c["pending_closes"]) or "0"],
            ["Late captured closes", ", ".join(c["late_sessions"]) or "0"],
            ["Incomplete source packets", len(c["missing_source_packets"])],
            ["Packets with missing optional quotes", len(c["missing_quotes"])],
            [
                "Incomplete benchmark observations",
                len(c["incomplete_benchmark_observations"]),
            ],
            ["Missing risk inputs", len(c["missing_risk_inputs"])],
            [
                "Unclassified attribution observations",
                len(c["unclassified_attribution"]),
            ],
            ["Unobserved recommendation markouts", len(c["unobserved_markouts"])],
            ["Unverified calendar from", c["unknown_calendar_from"] or "—"],
        ],
    )
    flags = [
        (e["day"], b, e["kind"]) for b, x in books.items() for e in x["risk_events"]
    ]
    if flags:
        table(lines, ["Close", "Book", "Risk event"], flags)
    else:
        lines += [
            "No risk flags among the period's observed marks or sealed reduction decisions."
        ]
    return "\n".join(lines).strip() + "\n"
