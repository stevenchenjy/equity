"""USD account observations, signed security exposure and cross-account transfer treatment."""

from datetime import datetime, timedelta, timezone
from math import isfinite

UTC = timezone.utc
FRESH = timedelta(hours=24)
SYNC = timedelta(minutes=5)
BROKERS = ("chase", "moomoo")


def clock(v):
    value = v if isinstance(v, datetime) else datetime.fromisoformat(v)
    if value.utcoffset() is None:
        raise ValueError("offset-aware receipt required")
    return value.astimezone(UTC)


def number(x):
    if x is None or isinstance(x, bool):
        return None
    try:
        f = float(x)
    except (ValueError, TypeError):
        return None
    return f if isfinite(f) else None


def symbol(v):
    return str(v).upper().removeprefix("US.")


def unavailable(name):
    return dict(
        broker=name,
        status="unavailable",
        as_of=None,
        cash=None,
        settled_cash=None,
        buying_power=None,
        deployable_cash=None,
        nav=None,
        holdings=[],
        gross_exposure=None,
        net_exposure=None,
        eligibility={},
        constraints=["No eligible broker observation at the requested cutoff."],
        settlement_status="unverified",
        open_orders_status="unverified",
        source={},
    )


def account(name, raw, at):
    if not raw or clock(raw["as_of"]) > at:
        return unavailable(name)
    out = {**unavailable(name), **raw}
    observed = clock(out["as_of"])
    if any(clock(t) > at for t in raw.get("source_clocks", {}).values() if t):
        return unavailable(name)
    holdings = out["holdings"]
    signed = [number(r.get("market_value")) for r in holdings]
    out["gross_exposure"] = (
        sum(abs(v) for v in signed) if all(v is not None for v in signed) else None
    )
    out["net_exposure"] = sum(signed) if all(v is not None for v in signed) else None
    nav, cash = number(out["nav"]), number(out["cash"])
    out["nav_reconciles"] = (
        nav is not None
        and cash is not None
        and out["net_exposure"] is not None
        and abs(cash + out["net_exposure"] - nav) <= 0.05
    )
    out["gross_exposure_usd"] = out["gross_exposure"]
    out["net_exposure_usd"] = out["net_exposure"]
    out["gross_exposure_fraction"] = (
        out["gross_exposure"] / nav
        if nav and nav > 0 and out["gross_exposure"] is not None
        else None
    )
    out["net_exposure_fraction"] = (
        out["net_exposure"] / nav
        if nav and nav > 0 and out["net_exposure"] is not None
        else None
    )
    out["age_hours"] = (at - observed).total_seconds() / 3600
    out["status"] = (
        "stale"
        if at - observed > FRESH
        else "fresh"
        if out["nav_reconciles"] and raw.get("complete_positions")
        else "partial"
    )
    out["cash"] = cash
    out["nav"] = nav
    # Cash, available-to-trade, withdrawal cash and margin buying power have distinct semantics.
    inputs = [
        number(out.get(k))
        for k in ("cash", "settled_cash", "buying_power", "available_funds")
    ]
    out["deployable_cash"] = (
        max(0, min(inputs))
        if (
            all(v is not None for v in inputs)
            and out["status"] == "fresh"
            and out["open_orders_status"] == "verified_reservations_included"
            and raw.get("settlement_status") == "verified"
        )
        else None
    )
    return out


def transfers(legs, at):
    """Match only exactly identified opposite postings. Unmatched capital never augments funds."""
    grouped = {}
    unknown = []
    invalid = []
    for v in legs:
        if clock(v["known_at"]) > at:
            continue
        key = v.get("transfer_id")
        if not key or v.get("counterparty_scope") != "household":
            unknown.append(
                {
                    "broker": v.get("broker"),
                    "posted_at": v.get("posted_at"),
                    "kind": v.get("kind", "unclassified"),
                }
            )
            continue
        if (
            v.get("broker") not in BROKERS
            or v.get("currency") != "USD"
            or number(v.get("amount")) is None
        ):
            invalid.append({"transfer_id": key, "status": "ambiguous", "legs": []})
            continue
        grouped.setdefault(key, []).append(v)
    records = []
    for key, xs in grouped.items():
        # Distinct immutable legs with the same sign are ambiguous even at an identical amount.
        seen = {}
        for leg in xs:
            ident = (leg["broker"], leg.get("posting_id"))
            if not ident[1] or (ident in seen and seen[ident] != leg):
                seen[("ambiguous", len(seen))] = leg
            else:
                seen[ident] = leg
        saved = list(seen.values())
        debits = [x for x in saved if float(x["amount"]) < 0]
        credits = [x for x in saved if float(x["amount"]) > 0]
        posting_ok = all(
            v.get("posting_id")
            and (v.get("posted_at") is None or clock(v["posted_at"]) <= at)
            for v in saved
        )
        if (
            len(saved) == 2
            and len(debits) == len(credits) == 1
            and debits[0]["broker"] != credits[0]["broker"]
            and abs(float(debits[0]["amount"]) + float(credits[0]["amount"])) <= 0.005
            and posting_ok
            and all(v.get("state") == "posted" and v.get("posted_at") for v in saved)
        ):
            status = "matched_internal"
        elif (
            len(saved) == 1
            and len(debits) == 1
            and posting_ok
            and debits[0].get("state") == "posted"
            and debits[0].get("posted_at")
        ):
            status = "outbound_in_transit"
        else:
            status = "ambiguous"
        records.append({"transfer_id": key, "status": status, "legs": saved})
    return dict(
        records=records + invalid,
        unmatched_source_events=unknown,
        coverage="partial",
        policy="Matched internal transfers contribute zero external capital. Outstanding and ambiguous amounts are excluded from deployable funds. An unlinked bank posting does not identify the other brokerage.",
    )


def household(accounts, tx, coverage):
    all_accts = list(accounts.values())
    by_symbol = {}
    for a in all_accts:
        for h in a["holdings"]:
            by_symbol.setdefault(h["symbol"], []).append(
                {
                    "account": a["broker"],
                    "as_of": a["as_of"],
                    "units": h["units"],
                    "market_value": h["market_value"],
                }
            )
    overlaps = [
        dict(symbol=k, account_observations=v)
        for k, v in sorted(by_symbol.items())
        if len({x["account"] for x in v}) > 1
    ]
    good = all(a["status"] == "fresh" and a["nav_reconciles"] for a in all_accts)
    synced = (
        good
        and all(a.get("valuation_cutoff_verified") for a in all_accts)
        and abs(clock(all_accts[0]["as_of"]) - clock(all_accts[1]["as_of"])) <= SYNC
    )
    unresolved = any(v["status"] != "matched_internal" for v in tx["records"])
    # Asynchronous legs can appear in two balances when snapshots straddle the transfer.
    cross_clock = any(
        any(
            not (a["as_of"] and clock(v["posted_at"]) <= clock(a["as_of"]))
            for v in row["legs"]
            for a in all_accts
            if v["broker"] == a["broker"]
        )
        for row in tx["records"]
        if row["status"] == "matched_internal"
    )
    combine = synced and coverage and not unresolved and not cross_clock
    return dict(
        status="reconciled" if combine else "partial",
        as_of=max((a["as_of"] for a in all_accts if a["as_of"]), default=None)
        if combine
        else None,
        current_nav=sum(a["nav"] for a in all_accts) if combine else None,
        current_cash=sum(a["cash"] for a in all_accts) if combine else None,
        gross_exposure=sum(a["gross_exposure"] for a in all_accts) if combine else None,
        net_exposure=sum(a["net_exposure"] for a in all_accts) if combine else None,
        by_symbol={k: sum(x["market_value"] for x in v) for k, v in by_symbol.items()}
        if combine
        else {},
        duplicate_positions=overlaps,
        transfer_inventory_complete=coverage,
        withheld_reasons=[
            why
            for check, why in [
                (good, "one or both account marks are missing, stale or unreconciled"),
                (
                    synced,
                    "the two account valuation clocks lack a verified common cutoff",
                ),
                (coverage, "complete bilateral transfer coverage is unavailable"),
                (not unresolved, "transfer legs are outstanding or ambiguous"),
                (not cross_clock, "a balance precedes its transfer posting"),
            ]
            if not check
        ],
    )
