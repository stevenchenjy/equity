"""Synthetic, non-personal fixtures for deterministic engine and integration checks."""

from datetime import date

from .schema import digest, move

DAY = "2026-12-02"
CLOSE = "2026-12-02T23:00:00+00:00"
INTRADAY = "2026-12-02T17:00:00+00:00"
SOURCE_TIME = "2026-12-02T15:30:00+00:00"
SEAL = "2026-12-02T15:45:00+00:00"
START = "2026-12-02T14:30:00+00:00"
EXPIRY = "2026-12-02T21:00:00+00:00"
GENDIGEST = digest("synthetic canonical capital generation")


def market(slope=1):
    last = date.fromisoformat(DAY)
    days = [last]
    for _ in range(62):
        days.append(move(days[-1], -1))
    book = {}
    for symbol in ["SPY", "QQQ", "SH"]:
        bars = [
            {"date": d.isoformat(), "close": 100.0 + slope * i * 0.2}
            for i, d in enumerate(reversed(days))
        ]
        book[symbol] = dict(
            bars=bars,
            available_at=CLOSE,
            sha256=digest([symbol, bars]),
            basis="adjusted_close",
        )
    return book


def event(origin, identity, action, raw, ticker=None, fields=None):
    return dict(
        id=digest([origin, identity]),
        sha256=digest([origin, identity, raw]),
        sealed_at=SEAL,
        source_time=SOURCE_TIME,
        origin=origin,
        source_id=identity,
        ticker=ticker,
        action=action,
        capture_cohort="timely",
        fields=fields or {},
        raw=raw,
    )


def sample_registry(action="ACTIONABLE_BUY"):
    sell = action in {"EXIT_REVIEW", "REDUCE_REVIEW"}
    side = "sell" if sell else "buy"
    raw = dict(
        ticker="EXM",
        decision=action,
        member_sha256=GENDIGEST,
        shares=2,
        key_evidence=["synthetic receipt"],
        thesis_summary="Synthetic annual company thesis.",
        strategy_source={
            "strategy_id": "fixture",
            "version": 1,
            "adapter": "reviewed_company",
        },
        position_purpose={"strategy_horizon": "long_term_growth"},
        reasons=["synthetic test"],
        blockers=[],
        order_draft=dict(
            side=side,
            entry_order_type="LIMIT",
            time_in_force="DAY",
            entry_limit=50,
            exit_price=45,
            entry_window={"session": DAY, "starts_at": START, "ends_at": EXPIRY},
            trigger_rule="Sell at or above the original limit"
            if sell
            else "Buy at or below the original limit",
            invalidation_rule="Review after a synthetic change in the cash-flow assumption.",
            cancel_conditions=["Cancel on altered source."],
        ),
    )
    gen = event(
        "capital_generation",
        GENDIGEST,
        "NO_NEW_POSITION" if sell else "ACTIONABLE_BUY",
        {"generation": "fixture"},
    )
    stock = event(
        "capital_opportunity",
        GENDIGEST + "/0",
        action,
        raw,
        "EXM",
        {
            "thesis": "Synthetic thesis",
            "return_scenarios": {"bear": -0.20, "base": 0.04, "bull": 0.18},
            "catalysts": [{"type": "synthetic earnings review", "date": None}],
        },
    )
    rejected = event(
        "assessment",
        "fixture-assessment",
        "rejected",
        {},
        "EXR",
        {"thesis": "Synthetic rejected assessment."},
    )
    return dict(
        status="ok",
        registered_at="2026-12-02T14:00:00+00:00",
        cutoff=INTRADAY,
        head=digest("fixture-chain-head"),
        events=[gen, stock, rejected],
    )


def profile():
    return dict(
        allow_hedge=True,
        portfolio_beta=1.2,
        hedge_trigger_beta=1.0,
        beta_sha256=digest("synthetic beta"),
        beta_available_at=CLOSE,
    )
