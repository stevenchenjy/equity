"""Pure, versioned engine decisions. All execution belongs to an independent funded simulator."""

from datetime import date, datetime, time
from math import fsum

from .active import active_records
from .review import attach_reviews
from .schema import (
    NY,
    SPEC,
    close_at,
    digest,
    move,
    number,
    opportunity,
    source,
    source_hash,
    stamp,
    timestamp,
)
from .schema import (
    session as is_session,
)
from .source_adapter import read_registry as read_registry


def _bars(book, symbol, day, cutoff, count):
    packet = book.get(symbol)
    if not isinstance(packet, dict):
        raise ValueError("missing_" + symbol + "_marks")
    if packet.get("basis", "adjusted_close") not in {
        "adjusted_close",
        "total_return_adjusted_close",
    }:
        raise ValueError("unsupported_" + symbol + "_price_basis")
    available = timestamp(packet["available_at"])
    if available > cutoff or available < close_at(day):
        raise ValueError("stale_or_future_" + symbol + "_mark_receipt")
    if not source_hash(packet.get("sha256")):
        raise ValueError("missing_" + symbol + "_source_hash")
    bars = packet["bars"]
    if not isinstance(bars, list) or not len(bars) >= count:
        raise ValueError("incomplete_" + symbol + "_history")
    dates = [date.fromisoformat(b["date"]) for b in bars]
    if dates != sorted(set(dates)) or dates[-1] != day:
        raise ValueError("unsorted_duplicate_or_stale_" + symbol + "_history")
    required = [day]
    for _ in range(1, count):
        required.append(move(required[-1], -1))
    if dates[-count:] != list(reversed(required)):
        raise ValueError("missing_required_" + symbol + "_session")
    values = [b["close"] for b in bars[-count:]]
    if not all(number(v) and v > 0 for v in values):
        raise ValueError("invalid_" + symbol + "_closing_prices")
    receipt = source(
        "provider_adjusted_closes",
        packet["sha256"],
        packet["available_at"],
        symbol=symbol,
        first=dates[-count].isoformat(),
        last=day.isoformat(),
        count=count,
        used_observations_sha256=digest(bars[-count:]),
    )
    return values, receipt


def _market_engine(code, day, cutoff, created, phase, market, profile):
    symbol = {"A": "SPY", "C": "QQQ", "D": "SH"}[code]
    checks = SPEC[code]["checkpoints"]

    def make(status, reason, **kwargs):
        return opportunity(
            code,
            day.isoformat(),
            cutoff,
            created,
            phase,
            status,
            symbol,
            reason,
            **kwargs,
        )

    if phase != "close":
        return make("NO_ACTION", "closing_signal_not_evaluated_intraday")
    now = timestamp(cutoff)
    if now < close_at(day):
        return make(
            "DEFERRED",
            "session_close_not_available",
            missing=["completed regular session"],
        )
    refs = []
    facts = {}
    estimates = {}
    if code == "D" and profile.get("allow_hedge") is not True:
        return make(
            "NO_ACTION",
            "no_registered_research_hedging_mandate",
            assumptions={"profile_allows_hedge": False},
        )
    try:
        basis = "QQQ" if code == "C" else "SPY"
        n = SPEC[code].get("lookback", 1)
        values, receipt = _bars(market, basis, day, now, n)
        refs.append(receipt)
        facts.update(
            signal_symbol=basis,
            latest_adjusted_close=values[-1],
            completed_sessions=len(values),
        )
        avg = fsum(values) / n
        if code != "A":
            estimates["simple_moving_average"] = avg
        beta = None
        if code == "D":
            if profile.get("hedge_trigger_beta", 1.0) != 1.0:
                raise ValueError("unregistered_beta_threshold")
            beta = profile.get("portfolio_beta")
            beta_time = profile.get("beta_available_at")
            if (
                not number(beta)
                or not beta_time
                or not source_hash(profile.get("beta_sha256"))
            ):
                raise ValueError("missing_predecision_portfolio_beta_receipt")
            beta_inst = timestamp(beta_time)
            if not close_at(day) <= beta_inst <= now:
                raise ValueError("stale_or_future_portfolio_beta")
            refs.append(
                source("portfolio_beta_estimate", profile["beta_sha256"], beta_time)
            )
            estimates["predecision_portfolio_beta"] = beta
            _, hedge_ref = _bars(market, "SH", day, now, 1)
            refs.append(hedge_ref)
        target = 1.0
        if code == "C":
            target = float(values[-1] > avg)
        elif code == "D":
            target = (
                SPEC["D"]["max_weight"]
                if beta > SPEC["D"]["beta_trigger"] and values[-1] < avg
                else 0.0
            )
        next_close = stamp(close_at(move(day, 1)))
        if timestamp(created) >= timestamp(next_close):
            raise ValueError("missed_next_execution_session")
    except (ValueError, KeyError, TypeError, OverflowError) as exc:
        return make(
            "DEFERRED",
            str(exc),
            sources=refs,
            observed=facts,
            estimates=estimates,
            missing=[str(exc)],
        )
    side = "buy" if target > 0 else "sell"
    intent = "target_long" if target else "close_existing_long_only"
    reason = {
        "A": "registered_strategic_spy_control",
        "C": "qqq_above_63_session_average" if target else "tactical_cash_target",
        "D": "conditional_beta_reduction" if target else "hedge_gate_off_target_zero",
    }[code]
    thesis = {
        "A": "Hold broad US equity exposure over a multi-year investment horizon.",
        "C": "Reassess a funded tactical long using a lagged, completed-session trend observation.",
        "D": "Reduce broad portfolio beta conditionally when both the portfolio and market triggers are met.",
    }[code]
    inst = {
        "A": ["ordinary_equity_etf", "cash"],
        "C": ["ordinary_equity_etf", "leveraged_etf_theoretical", "cash"],
        "D": [
            "funded_inverse_etf",
            "direct_short_theoretical",
            "protective_put_theoretical",
            "bear_put_spread_theoretical",
            "sector_hedge_theoretical",
            "cash",
        ],
    }[code]
    return make(
        "PROPOSED",
        reason,
        direction=("bearish_hedge" if code == "D" else "bullish")
        if target
        else "reduce_long",
        implementation=dict(
            symbol=symbol,
            side=side,
            target_weight=target,
            max_quantity=None,
            limit_price=None,
            starts_at=None,
            expires_at=next_close,
            order_type="target_weight",
            intent=intent,
            scope="engine_budget",
        ),
        sources=refs,
        observed=facts,
        estimates=estimates,
        assumptions={
            "policy": "exploratory registered allocation",
            "conditional_weight": target,
        },
        missing=[
            "calibrated return expectation",
            "verified future liquidity and slippage",
        ],
        thesis=thesis,
        scenarios={
            "type": "directional_sensitivities",
            "probabilities": None,
            "down_market": "funded long loses; inverse fund may offset broad equity losses",
            "up_market": "funded long participates; a funded inverse position may lose",
        },
        downside={
            "type": "contractual_holding_limit",
            "max_security_loss_fraction_of_invested_capital": 1.0,
            "probability": None,
        },
        uncertainty="Forecast reliability uncalibrated; fitted alpha unavailable.",
        invalidation="Re-evaluate the next completed market session. Missing data blocks new implementation.",
        liquidity=[
            "Synthetic account must enforce current marks, cash, unit precision and costs.",
            "No short sale from a zero target.",
        ],
        instruments=inst,
        portfolio={
            "concentration": "single ETF sleeve",
            "overlap": "QQQ and SPY share large-cap exposures",
            "correlation_estimate": None,
            "hedge_basis_risk": code == "D",
        },
        holding=dict(
            expected_sessions=SPEC[code]["holding_sessions"],
            checkpoints=checks,
            refresh="next_complete_session",
            expires_at=next_close,
        ),
    )


def evaluate_day(
    session, cutoff, created_at, market, registry=None, profile=None, phase="close"
):
    """Return every engine's verdict; a zero target closes only an existing funded long."""
    day = date.fromisoformat(session)
    if not is_session(day):
        raise ValueError("Decision requires a verified trading session")
    end = timestamp(cutoff)
    created = timestamp(created_at)
    cutoff = stamp(end)
    created_at = stamp(created)
    if created < end:
        raise ValueError("Creation precedes information cutoff")
    if phase not in {"close", "intraday"}:
        raise ValueError("Unknown shadow observation phase")
    if phase == "intraday" and end.astimezone(NY).date() != day:
        raise ValueError("Intraday cutoff belongs to a different session")
    if phase == "close":
        next_open = datetime.combine(move(day, 1), time(9, 30), NY)
        if end.astimezone(NY).date() < day or end >= next_open:
            raise ValueError("Close cutoff outside the eligible collection window")
    profile = profile or {}
    rows = [_market_engine("A", day, cutoff, created_at, phase, market, profile)]
    rows += active_records(session, cutoff, created_at, phase, registry)
    rows.extend(
        _market_engine(k, day, cutoff, created_at, phase, market, profile)
        for k in ("C", "D")
    )
    return attach_reviews(rows)
