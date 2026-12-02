"""Test live venue marks in memory. The returned diagnostic contains no quote or account values."""

from math import isfinite

from experiments.operational_integration.broker.adapter import venue_books
from experiments.operational_integration.broker.transport import BrokerError
from experiments.phase_vi.execution.calendar_clock import regular
from experiments.phase_vi.execution.simulator import execution_price, transaction_fee

from .preflight import venue_quote


def classify_record(record, symbol, *, decision_at):
    """Consume the adapter's runtime receipt; a venue quote alone cannot pass route preflight."""
    try:
        regular(decision_at)
        session = "regular"
    except ValueError:
        session = "outside_regular_or_calendar_unavailable"
    result = {
        "symbol": symbol,
        "decision_at": decision_at,
        "provenance": record.get("provenance"),
        "session": session,
        "usable_venues_at_5s": 0,
        "observed_spread_model": "unavailable",
        "consolidated_nbbo_verified": False,
        "route_preflight": "blocked_additional_fields_required",
        "actual_orders": 0,
        "simulated_fills": 0,
    }
    try:
        books = venue_books(record, symbol, decision_at=decision_at, max_age_seconds=5)
        for book in books:
            q = venue_quote(book, symbol=symbol, at=decision_at)
            # Model the cost of buying one unit at the observed ask relative to its venue midpoint.
            # This diagnostic consumes the observed spread, then adds the frozen slippage and fee.
            if q["depth"] >= 1:
                assumed_fill = execution_price(q["ask"], 1)
                friction = assumed_fill - q["mark"] + transaction_fee(1, assumed_fill)
                if not isfinite(friction) or friction < 0:
                    raise ValueError("invalid modeled entry friction")
                result["usable_venues_at_5s"] += 1
        if result["usable_venues_at_5s"]:
            result["observed_spread_model"] = "computed_in_memory_one_share"
    except BrokerError as exc:
        result["quote_blocker"] = exc.code
    except (TypeError, KeyError, ValueError):
        result["quote_blocker"] = "invalid_dated_quote"
    return result
