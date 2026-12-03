"""Evaluate one existing quote sample at its original completion clock."""

from datetime import datetime, time, timedelta
import re

from experiments.phase_vi.execution.calendar_clock import NY, regular, session, stamp

from .economics import number, percent

ROLES = ("call", "higher_call", "put")
MAX_AGE_SECONDS = 5


def next_open(at):
    local = stamp(at).astimezone(NY)
    day = local.date()
    if local.time() >= time(9, 30):
        day += timedelta(days=1)
    try:
        while not session(day):
            day += timedelta(days=1)
    except ValueError:
        return None
    return datetime.combine(day, time(9, 30), NY).isoformat()


def in_session(at):
    try:
        regular(at)
    except (TypeError, ValueError, OverflowError):
        return False
    return True


def book_check(book, end, *, option=False):
    book = book or {}
    received = book.get("received_at") if option else book.get("available_at")
    source = book.get("asof")
    venue = book.get("venue") if not option or book.get("firm_size_source") else None
    venue = (
        venue
        if isinstance(venue, str) and re.fullmatch(r"[A-Z0-9_.-]{1,16}", venue)
        else None
    )
    result = dict(
        provider_at=source,
        provider_venue_label=venue,
        individual_venue_identified=bool(
            venue in {"NASDAQ", "ARCA", "NYSE", "AMEX", "IEX", "BATS"}
        ),
        received_at=received,
        age_seconds=None,
        source_to_receipt_seconds=None,
        status="missing_venue_book",
    )
    if not source or not received or (option and not book.get("firm_size_source")):
        return result
    try:
        event, receipt = stamp(source), stamp(received)
    except (TypeError, ValueError, OverflowError):
        return result | {"status": "invalid_clock"}
    age = (end - event).total_seconds()
    delay = (receipt - event).total_seconds()
    result.update(age_seconds=round(age, 4), source_to_receipt_seconds=round(delay, 4))
    bid, ask, bid_size, ask_size = (
        number(book.get(k)) for k in ("bid", "ask", "bid_size", "ask_size")
    )
    if not event <= receipt <= end:
        status = "clock_order_failed"
    elif any(v is None or v <= 0 for v in (bid, ask, bid_size, ask_size)) or bid > ask:
        status = "invalid_two_sided_book"
    elif option and min(bid_size, ask_size) < 1:
        status = "insufficient_contract_size"
    elif (
        not in_session(event)
        or event.astimezone(NY).date() != end.astimezone(NY).date()
    ):
        status = "outside_source_session"
    elif age > MAX_AGE_SECONDS:
        status = "stale"
    elif not in_session(end):
        status = "outside_observation_session"
    else:
        status = "fresh"
    return result | {"status": status}


def net_debit(combo, width):
    """A positive vertical ask can be indicative even if its opposing bid is negative."""
    ask, bid = number(combo.get("ask")), number(combo.get("bid"))
    if ask is None or not 0 < ask < width or (bid is not None and bid > ask):
        return None
    return ask


def economics_state(long, short, width):
    """Broad bands for analyst review of the selected vertical, independent of entry rules."""
    if width <= 0:
        return None
    debit = (long["ask"] - short["bid"]) / width
    friction = ((long["ask"] - long["bid"]) + (short["ask"] - short["bid"])) / width
    if not 0 < debit < 1:
        return None
    return {
        "vertical_debit_fraction_of_width": (
            "below_25pct"
            if debit < 0.25
            else "25_to_75pct"
            if debit <= 0.75
            else "above_75pct"
        ),
        "two_leg_width_fraction_of_strike_width": (
            "up_to_1pct"
            if friction <= 0.01
            else "over_1_to_5pct"
            if friction <= 0.05
            else "above_5pct"
        ),
        "quote_basis": "synchronized_separate_venue_books_indicative",
    }


def session_evidence(record, snapshot, end):
    record = record or {}
    state = record.get("state")
    state = (
        state
        if isinstance(state, str) and re.fullmatch(r"[A-Z_]{1,32}", state)
        else None
    )
    day = record.get("date")
    day = str(day) if str(day).isdigit() and len(str(day)) == 8 else None
    received = record.get("received_at")
    security = snapshot.get("security_status")
    security = (
        security
        if isinstance(security, str) and re.fullmatch(r"[A-Z_]{1,32}", security)
        else None
    )
    suspended = snapshot.get("suspension")
    suspended = suspended if type(suspended) is bool else None
    # The status endpoint supplies a dated state and a receipt clock, not a trade timestamp.
    confirmed = bool(
        (
            state in {"MORNING", "AFTERNOON"}
            or state == "FUTURE_OPEN"
            and record.get("regular_section_active") is True
        )
        and record.get("regular_section_active") is not False
        and day == end.astimezone(NY).strftime("%Y%m%d")
        and received
        and in_session(received)
        and stamp(received) <= end
    )
    return {
        "provider_state": state,
        "provider_trading_date": day,
        "received_at": received,
        "regular_market_state_confirmed": confirmed,
        "provider_regular_section_active": record.get("regular_section_active"),
        "security_status": security,
        "reported_suspension": suspended,
    }


def missing_leg_fields(leg):
    """Field names only. A valid zero in a Greek, volume or interest is an observation."""
    leg = leg or {}
    missing = []
    for field in (
        "code",
        "underlying",
        "kind",
        "expiry",
        "style",
        "strike",
        "multiplier",
        "bid",
        "ask",
        "bid_size",
        "ask_size",
        "asof",
        "received_at",
        "snapshot_asof",
        "snapshot_received_at",
        "delta",
        "gamma",
        "theta",
        "vega",
        "iv_decimal",
        "volume",
        "open_interest",
    ):
        value = leg.get(field)
        if value is None or value == "":
            missing.append(field)
        elif field in {
            "strike",
            "multiplier",
            "bid",
            "ask",
            "bid_size",
            "ask_size",
            "iv_decimal",
        } and (number(value) is None or number(value) <= 0):
            missing.append(field)
    if not leg.get("firm_size_source"):
        missing.append("timestamped_two_sided_provider_book")
    return missing


def subject_check(sym, market, end, live_eligible):
    asset = market["assets"].get(sym, {})
    opt = market["options"].get(sym, {})
    legs = opt.get("legs", {})
    underlying = book_check(asset.get("book"), end)
    books = {role: book_check(legs.get(role), end, option=True) for role in ROLES}
    cash = market["margins"].get(sym, {})
    limit = (market["limits"].get(sym) or {}).get("data", {})
    quoted = {role: row for role, row in legs.items() if role in ROLES}
    clocks = [underlying] + [books[k] for k in ("call", "higher_call")]
    all_fresh = all(r["status"] == "fresh" for r in clocks)
    align = None
    if all(r["provider_at"] and r["age_seconds"] is not None for r in clocks):
        events = [stamp(r["provider_at"]) for r in clocks]
        align = (max(events) - min(events)).total_seconds()
    spread_books = all_fresh and align is not None and align <= MAX_AGE_SECONDS
    combo = opt.get("combo") or {}
    long, short = legs.get("call", {}), legs.get("higher_call", {})
    width = (number(short.get("strike")) or 0) - (number(long.get("strike")) or 0)
    has_net = net_debit(combo, width) is not None
    provider_states = market.get("market_states", {})
    security = {"underlying": session_evidence(provider_states.get(sym), asset, end)}
    security.update(
        {
            k: session_evidence(provider_states.get(leg.get("code")), leg, end)
            for k, leg in quoted.items()
        }
    )
    required_sessions = [
        security.get(k, {}) for k in ("underlying", "call", "higher_call")
    ]
    session_confirmed = all(
        z.get("regular_market_state_confirmed") for z in required_sessions
    )
    status_usable = all(
        z.get("reported_suspension") is not True
        and z.get("security_status") in (None, "NORMAL")
        and (
            z.get("reported_suspension") is False
            or z.get("security_status") == "NORMAL"
        )
        for z in required_sessions
    )
    return {
        "symbol": sym,
        "underlying_mark_observed": bool(asset.get("mark")),
        "underlying_mark_basis": asset.get("mark_basis"),
        "underlying_snapshot_or_bar_at": asset.get("asof"),
        "provider_sessions": security,
        "vertical_regular_session_confirmed": session_confirmed,
        "vertical_reported_security_states_usable": status_usable,
        "underlying_book": underlying,
        "leg_books": books,
        "snapshot_update_times": {k: v.get("snapshot_asof") for k, v in quoted.items()},
        "missing_fields_by_leg": {
            role: missing_leg_fields(legs.get(role)) for role in ROLES
        },
        "complete_standard_contract_terms": set(quoted) == set(ROLES)
        and all(
            v.get("standard")
            and v.get("expiry")
            and v.get("multiplier")
            and v.get("strike")
            for v in quoted.values()
        ),
        "greeks_iv_volume_open_interest": set(quoted) == set(ROLES)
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
            for v in quoted.values()
        ),
        "vertical_source_span_seconds": align,
        "synchronized_underlying_and_vertical": spread_books,
        "complete_four_book_set": spread_books and books["put"]["status"] == "fresh",
        "material_economics_state": economics_state(long, short, width)
        if live_eligible and spread_books and session_confirmed and status_usable
        else None,
        "vertical_price_evidence": "provider_net_indication"
        if has_net
        else (
            "separate_leg_indication"
            if long.get("ask") and short.get("bid")
            else "unavailable"
        ),
        "provider_combo_received_at": combo.get("received_at"),
        "combo_realtime_read_permission_observed": bool(
            combo.get("received_at")
            and market.get("provenance") == "authenticated_mcp"
            and market.get("auth_status") == "authenticated"
        ),
        "provider_combo_exchange_at": None,
        "firm_atomic_quote_verified": False,
        "margin_initial_estimate": percent(cash.get("im_long_ratio")) is not None,
        "margin_maintenance_estimate": percent(cash.get("mm_long_ratio")) is not None,
        "short_collateral_estimate": percent(cash.get("im_short_ratio")) is not None,
        "short_fee_estimate": percent(cash.get("short_fee_rate")) is not None,
        "indicative_short_pool_reported": cash.get("short_pool_remain") is not None,
        "provider_short_permission_indicator": cash.get("is_short_permit")
        if type(cash.get("is_short_permit")) is bool
        else None,
        "margin_and_borrow_receipt_at": cash.get("received_at"),
        "account_size_receipt_at": (market["limits"].get(sym) or {}).get("received_at"),
        "account_short_size_observed": number(limit.get("max_sell_short")) is not None,
        "committed_borrow_locate_or_debit_rate_verified": False,
    }


def validation(market, symbols, cutoff):
    end = stamp(cutoff)
    raw_start = market.get("sample_started_at")
    start = stamp(raw_start) if raw_start else None
    source = market.get("provenance", "unverified")
    observed = bool(
        source == "authenticated_mcp"
        and market.get("auth_status") == "authenticated"
        and market.get("request_telemetry", {}).get("successful_reads", 0)
        and (
            any(
                asset.get("mark_basis") == "broker_snapshot_last_price"
                or asset.get("book")
                for asset in market["assets"].values()
            )
            or any(o.get("legs") for o in market["options"].values())
        )
    )
    eligible = bool(
        start
        and start <= end
        and in_session(start)
        and in_session(end)
        and start.astimezone(NY).date() == end.astimezone(NY).date()
    )
    if not in_session(end):
        status = "pending_regular_session"
    elif source == "fixture" and eligible:
        status = "fixture_regular_sample"
    elif observed and eligible:
        status = "regular_sample_observed"
    else:
        status = "regular_sample_unavailable"
    subjects = [subject_check(s, market, end, eligible and observed) for s in symbols]
    return {
        "status": status,
        "provenance": source,
        "cutoff": end.isoformat(),
        "sample_within_session": eligible,
        "next_regular_open": next_open(end),
        "freshness_seconds": MAX_AGE_SECONDS,
        "subjects": subjects,
        "synchronized_vertical_count": sum(
            s["synchronized_underlying_and_vertical"] for s in subjects
        )
        if eligible and (observed or source == "fixture")
        else 0,
        "provider_confirmed_synchronized_vertical_count": sum(
            s["synchronized_underlying_and_vertical"]
            and s["vertical_regular_session_confirmed"]
            and s["vertical_reported_security_states_usable"]
            for s in subjects
        )
        if eligible and (observed or source == "fixture")
        else 0,
        "firm_atomic_quote_count": 0,
        "entitlement_observations": {
            "access": market.get("auth_status", "unverified"),
            "denied_reads": sorted(
                k
                for k, v in market.get("issues", {}).items()
                if v in {"permission_denied", "missing"}
            ),
            "opra_tier_or_consolidated_nbbo_verified": False,
            "archival_rights_verified": False,
        },
    }
