"""Generate synthetic contract-test inputs by reading the Phase VI mock portfolio."""

import json
from dataclasses import replace

from experiments.phase_vi.execution.adapters import MockAdapter
from experiments.phase_vi.execution.fixtures import q, spec
from experiments.phase_vi.execution.simulator import advance, fingerprint, initial_state

from .readiness import MockEvidence, Observation, Request, assess

AT = "2026-12-02T14:30:00-05:00"
UNTIL = "2026-12-02T14:30:05-05:00"
CONTEXT = "synthetic-us-regular-usd"
BASE = Request("synthetic-decision", CONTEXT, "margin", "QQQ", "QQQ", 10, AT)
EXAMPLES = [
    BASE,
    replace(BASE, route="leveraged_etf", symbol="TQQQ"),
    replace(BASE, route="inverse_etf", symbol="SQQQ"),
    replace(BASE, route="short"),
    replace(
        BASE, route="defined_risk_option", quantity=1, legs=(("C100", 1), ("C110", -1))
    ),
    replace(BASE, route="hedge", quantity=1, legs=(("P95", 1),)),
]


def observations(request):
    options = {"C100": spec(100), "C110": spec(110), "P95": spec(95, "put")}
    options = {s: {**v, "underlying": "QQQ"} for s, v in options.items()}
    quotes = {
        "QQQ": q(AT, 100, borrow_available=1000, borrow_rate=0.02),
        "TQQQ": q(AT, 50, spot=100, delta=1.5),
        "SQQQ": q(AT, 50, spot=100, delta=-1.5),
    }
    for s, price, delta in (("C100", 5, 0.5), ("C110", 1.25, 0.2), ("P95", 2, -0.3)):
        quotes[s] = q(
            AT, price, spot=100, delta=delta, theta=-0.02, gamma=0.01, vega=0.1
        )
    mock = MockAdapter(
        advance(
            initial_state(25000, margin=True), at=AT, quotes=quotes, instruments=options
        )
    )
    rows = []

    def add(subject, **fields):
        for field, v in fields.items():
            receipt = fingerprint(["synthetic", request.context, subject, field, v, AT])
            rows.append(
                Observation(
                    request.context,
                    subject,
                    field,
                    v,
                    AT,
                    AT,
                    UNTIL,
                    receipt,
                    "fixture",
                )
            )

    add(
        "account",
        read_only_grant=True,
        research_use_and_retention=True,
        us_regular_usd=True,
        available_cash_usd=mock.balances()["spendable"],
        available_buying_power_usd=mock.buying_power()["modeled_stock_usd"],
        available_margin_collateral_usd=25000,
        liquidation_terms="synthetic marked deficit and next tick reduction",
        debit_apr=0.065,
        debit_day_count=365,
        **{"permission_" + request.route: True},
    )
    order_ref = fingerprint(
        [
            request.route,
            request.symbol,
            request.underlying,
            request.quantity,
            request.legs,
        ]
    )
    add(order_ref, fee_usd=2.5, regular_limit_size_permitted=True)
    add(
        "QQQ",
        issuer_benchmark="NDX",
        underlying_mark=100,
        held_shares=200,
        portfolio_beta_exposure_usd=20000,
    )
    for sym in quotes:
        qte = mock.market_data(sym)
        opt = sym in options
        add(
            sym,
            trade_status="regular_open",
            real_time_data_entitled=True,
            permitted_buy=True,
            bid=qte["mark"] * 0.9995,
            ask=qte["mark"] * 1.0005,
            bid_size=qte["depth"],
            ask_size=qte["depth"],
            quote_basis="real_time_opra_nbbo" if opt else "real_time_firm_us_book",
        )
        if opt:
            add(
                sym,
                permitted_sell=True,
                iv_decimal=0.2,
                greek_units="delta/share; gamma/USD; theta/day; vega/vol-point",
                deliverable="QQQ",
                **{k: qte[k] for k in ("delta", "theta", "vega", "gamma")},
                **{
                    k: options[sym][k]
                    for k in (
                        "kind",
                        "strike",
                        "underlying",
                        "multiplier",
                        "settlement",
                        "expiry",
                        "exercise_style",
                    )
                },
            )
        else:
            margin = mock.margin_requirements(sym)
            add(
                sym,
                quantity_step=0.001,
                fractional_eligible=mock.eligibility(sym)["fractional"],
                permitted_short=True,
                initial_margin=margin["initial"],
                maintenance_margin=margin["maintenance"],
            )
    borrow = mock.short_availability("QQQ")
    add(
        "QQQ",
        confirmed_locate_units=borrow["locate_units"],
        stock_loan_apr=borrow["annual_fee"],
        borrow_day_count=365,
        recall_status="clear",
        recall_buyin_terms="fixture next observed regular tick",
        short_dividend_terms="fixture signed payable",
    )
    for sym, m in [("TQQQ", 3), ("SQQQ", -3)]:
        add(sym, issuer_benchmark="NDX", reset_period="daily", signed_multiple=m)
    if len(request.legs) == 2:
        add(
            fingerprint(request.legs),
            atomic_combo_permitted=True,
            combo_source="firm_atomic_complex_book",
            combo_ask_debit=3.8,
            combo_ask_size=10,
        )
    return rows


def main():
    summary = []
    for r in EXAMPLES:
        record = assess(r, MockEvidence(observations(r)))
        record["receipt_count"] = len(record.pop("used_receipts"))
        summary.append(record)
    print(json.dumps(summary, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
