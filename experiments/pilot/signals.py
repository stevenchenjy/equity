"""Read registered scanner decisions and price a separately accounted cash trade."""

from contextlib import closing
from datetime import UTC, datetime
from decimal import Decimal as D
from functools import lru_cache
from hashlib import sha256
import json
import sqlite3
import statistics
from experiments.phase_vi_hardening.reporting import custody

from experiments.earnings_alpha import forward
from experiments.event_aware import runtime as events
from experiments.event_aware.classifier import scores
from experiments.event_aware.portfolio import at_exit
from experiments.operational_integration.operations import deploy
from . import execution as ex

PROFILES = ("conditional_uncertainty", "conditional_mean", "conditional_instrument")
SLIP = D(".001")


@lru_cache(maxsize=1)
def registered():
    event = sha256(
        b"".join((events.HERE / f).read_bytes() for f in events.FILES)
    ).hexdigest()
    earnings = sha256(
        (forward.HERE / "PROTOCOL.md").read_bytes()
        + (forward.HERE / "forward.py").read_bytes()
    ).hexdigest()
    return event, earnings, events.load("model.json")


def observation(home, directory, profile, fingerprint, at):
    path = custody.private_directory(home, home / directory) / "research.sqlite3"
    custody.regular(path, private=True)
    with closing(
        sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=2)
    ) as db:
        db.execute("BEGIN")
        registered_hash = db.execute(
            "SELECT hash FROM registrations WHERE version=?", (profile,)
        ).fetchone()
        ex.require(registered_hash == (fingerprint,), "research registration differs")
        result = db.execute(
            "SELECT slot,body FROM records ORDER BY rowid DESC LIMIT 1"
        ).fetchone()
        ex.require(result is not None, "research observation pending")
        slot, raw = result
        rec = json.loads(raw)
        ex.require(
            rec["slot"] == slot and ex.stamp(rec["observed_at"]) <= at,
            "invalid research observation",
        )
        positions = rec["profiles"] if directory == "event-aware" else {profile: rec}
        for name, book in positions.items():
            d = book.get("pending") or (book.get("position") or {}).get("decision")
            if not d:
                continue
            matches = db.execute(
                "SELECT body FROM ledger WHERE profile=? AND event='decision' AND json_extract(body,'$.decision.sealed')=?",
                (name, d["sealed"]),
            ).fetchall()
            ex.require(
                any(json.loads(row[0]).get("decision") == d for row in matches),
                "research decision missing from registered journal",
            )
        return rec


def product_forecast(home, decision):
    from experiments.event_aware.alternatives import ISSUER

    ticker = decision["ticker"]
    if (
        decision["hold"] != 1
        or decision["multiplier"] != 1
        or decision["instrument"] != "leveraged_etf"
        or ISSUER.get(decision["symbol"]) != ticker
    ):
        return None
    rows = {}
    path = home / "event-aware/research.sqlite3"
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        for (body,) in db.execute(
            "SELECT body FROM ledger WHERE event='paired_exit' AND json_extract(body,'$.ticker')=?",
            (ticker,),
        ):
            r = json.loads(body)
            if not all(
                r[k] == decision[k] for k in ("symbol", "rule", "hold", "category")
            ):
                continue
            if ex.stamp(r["exit"]["asof"]) >= ex.stamp(decision["sealed"]):
                continue
            rows[r["due"]] = r["exit"]["bid"] / r["entry"]["ask"] - 1
    months = {d[:7] for d in rows}
    if len(rows) < 30 or len(months) < 6:
        return None
    returns = sorted(rows.values())
    monthly = [
        statistics.mean(v for d, v in rows.items() if d.startswith(m)) for m in months
    ]
    return dict(
        gross_mean=statistics.mean(returns),
        se=statistics.stdev(monthly) / len(monthly) ** 0.5,
        hit=sum(r > 0 for r in returns) / len(returns),
        training_cell=ticker + "/matched-product/1",
        gross_quantiles=[returns[0], returns[int(0.05 * (len(returns) - 1))]],
    )


def selections(home, at):
    event_hash, earnings_hash, model = registered()
    rec = observation(home, "event-aware", "event-aware-1", event_hash, at)
    ex.require(
        rec["registered_hash"] == event_hash, "event record fingerprint mismatch"
    )
    profiles = {name: rec["profiles"][name] for name in PROFILES}
    try:
        earnings = observation(
            home, "earnings-alpha", forward.PROFILE, earnings_hash, at
        )
        if earnings["reconciled"] and earnings["slot"] == rec["slot"]:
            profiles[forward.PROFILE] = earnings
    except (sqlite3.Error, ValueError, KeyError, OSError):
        pass  # The independently fingerprinted event strategies can still be evaluated.
    accepted = {}
    reasons = []
    for name, p in profiles.items():
        d = p.get("pending") or (p.get("position") or {}).get("decision")
        if not d or p.get("retired"):
            continue
        sym = d["symbol"]
        event = rec["events"].get(sym, {})
        f = scores(model, d["rule"], d["hold"], event.get("category"))
        facts = event.get("confirmed", [])
        signature = sorted({(x["kind"], x["source"], x["accepted"]) for x in facts})
        if name == forward.PROFILE:
            bound = d["public_evidence"] in facts
        else:
            bound = d["category"] == event.get("category") and d["public_evidence"] == [
                list(x) for x in signature
            ]
        if not bound or not f or (d.get("forecast") and d["forecast"] != f):
            reasons.append(
                f"{sym} {name}: changed evidence or missing matched forecast"
            )
            continue
        # A forecast for the underlying cannot price the payoff of a different product.
        kind = "cash_equity"
        if d["ticker"] != sym or d["instrument"] != "ordinary" or d["multiplier"] != 1:
            f = product_forecast(home, d) if name == "conditional_instrument" else None
            if not f:
                reasons.append(
                    f"{sym} {name}: matched product payoff or contract controls pending"
                )
                continue
            kind, sym = d["instrument"], d["ticker"]
        ident = "/".join(("quant", d["valid_day"], d["rule"], str(d["hold"]), sym))
        if ident not in accepted:
            accepted[ident] = dict(
                id=ident,
                profile=name,
                paper_entry=(p.get("position") or {}).get("entry")
                if not p.get("pending")
                else None,
                symbol=sym,
                instrument=kind,
                rule=d["rule"],
                hold=d["hold"],
                valid_day=d["valid_day"],
                sealed=d["sealed"],
                slot=rec["slot"],
                cell=f["training_cell"],
                gross=f["gross_mean"],
                se=f["se"],
                downside=f["gross_quantiles"][1],
                hit=f["hit"],
                evidence_hash=sha256(
                    ex.encode(d["public_evidence"]).encode()
                ).hexdigest(),
            )
    return rec, accepted, reasons


def observation_blockers(rec, at):
    if not rec:
        return ["registered scanner observation unavailable"]
    errors = set(rec.get("source_errors") or {}) - {
        "instrument_review",
        "after_close_capacity",
    }
    blockers = []
    if rec["status"] != "observed_regular":
        blockers.append(f"scanner observation status is {rec['status']}")
    if rec.get("fresh_symbols", 0) <= 0:
        blockers.append("scanner observed no fresh underlying symbols")
    if errors:
        blockers.append("scanner source checks failed: " + ", ".join(sorted(errors)))
    day = at.astimezone(ex.NY).date()
    if not str(rec.get("slot") or "").startswith(str(day) + "/"):
        blockers.append("scanner observation is from a different regular session")
    observed = rec.get("observed_at")
    if not observed or not 0 <= (at - ex.stamp(observed)).total_seconds() <= 15 * 60:
        blockers.append("scanner observation is outside the 15-minute freshness window")
    return blockers


def timely(rec, at):
    return not observation_blockers(rec, at)


def economics(signal, q, at, quantity, limit):
    bid, ask = ex.validate_quote(q, signal["symbol"], at, experimental=True)
    ex.require(
        q["kind"] == signal["instrument"]
        or signal["instrument"] == "cash_equity"
        and q["kind"] in ("ordinary_stock", "unleveraged_etf"),
        "forecast and instrument differ",
    )
    ex.require((ask - bid) / ask <= D(".01"), "spread exceeds experimental limit")
    ex.require(
        bid > 0 and ask <= limit and quantity <= ex.number(q["ask_size"]),
        "entry limit or displayed depth changed",
    )
    # Model gross_mean is already shrunk towards zero. Deduct the observed spread,
    # registered shortfall and a conservative fee on each side of this specific entry.
    stake = quantity * limit
    bound = ex.number(q["fee_cap_usd"])
    expected_fees = D(0)
    sample_counts = {}
    for side in ("buy", "sell"):
        samples = [
            r
            for r in q.get("fee_samples", [])
            if r["side"] == side and r["kind"] == q["kind"]
        ]
        sample_counts[side] = len(samples)
        if not samples:
            expected_fees += bound
            continue
        # Scale observed charges upward for size and principal. Preserve the full
        # broker tariff reserve in the funding and order checks.
        empirical = max(
            ex.number(r["fee"])
            * max(
                D(1),
                quantity / ex.number(r["quantity"]),
                stake / (ex.number(r["quantity"]) * ex.number(r["price"])),
            )
            for r in samples
        )
        expected_fees += min(
            bound, max(empirical, D(".01") if side == "sell" else D(0))
        )
    costs = quantity * (limit - bid) + 2 * stake * SLIP + expected_fees
    reference = ex.number(signal.get("paper_entry") or limit)
    expected = quantity * (reference * (1 + D(str(signal["gross"]))) - limit) - costs
    downside = quantity * (reference * (1 + D(str(signal["downside"]))) - limit) - costs
    return dict(
        expected_net_usd=str(expected),
        round_trip_cost_usd=str(costs),
        expected_fees_usd=str(expected_fees),
        fee_sample_counts=sample_counts,
        adverse_usd=str(downside),
        expected_se_usd=str(stake * D(str(signal["se"]))),
    )


def validate_buy(signal, q, at, qty, limit, home=deploy.HOME):
    rec, active, _ = selections(home, at)
    source = active.get(signal["id"])
    ex.require(
        source
        and timely(rec, at)
        and source["valid_day"] == str(at.astimezone(ex.NY).date())
        and all(
            source[k] == signal[k]
            for k in (
                "sealed",
                "profile",
                "rule",
                "hold",
                "symbol",
                "evidence_hash",
                "cell",
                "gross",
                "se",
                "downside",
            )
        ),
        "registered signal changed or market observation pending",
    )
    ex.require(
        D(economics(source, q, at, qty, limit)["expected_net_usd"]) > 0,
        "expected payoff fails live costs",
    )


def exits(prior, at, quote, clock):
    sleeve = prior.get("accelerated") or {}
    day = at.astimezone(ex.NY).date()
    for p in sleeve.get("positions", []):
        sym = p["symbol"]
        # A new signal can only open from flat. Find the most recent funded buy.
        buys = [
            o
            for o in sleeve["orders"]
            if o["symbol"] == sym
            and o["side"] == "buy"
            and any(f["order_id"] == o["broker_id"] for f in sleeve["fills"])
        ]
        if not buys or not (sig := buys[-1].get("signal")):
            continue
        filled = [
            ex.stamp(f["at"])
            for f in sleeve["fills"]
            if f["order_id"] == buys[-1]["broker_id"]
        ]
        if not (
            sleeve.get("purchase_suspension")
            or at_exit(day, min(filled).astimezone(ex.NY).date(), sig["hold"], at)
        ):
            continue
        if any(
            o["symbol"] == sym and o["status"] not in ex.TERMINAL
            for o in sleeve["orders"]
        ):
            continue
        q = quote(sym)
        bid, _ = ex.validate_quote(q, sym, clock(), experimental=True)
        qty = min(int(ex.number(p["quantity"])), int(ex.number(q["bid_size"])))
        if qty < 1:
            continue
        # Another independently reconciled exit can handle a residual quantity.
        remaining = str(ex.number(p["quantity"]).normalize())
        exit_id = f"{sig['id']}/exit/{day}/{remaining}"
        if any(o["decision_id"] == exit_id for o in sleeve["orders"]):
            continue
        yield dict(
            strategy=ex.ACCELERATED,
            decision_id=exit_id,
            symbol=sym,
            side="sell",
            quantity=qty,
            limit_price=str(bid),
            signal=sig,
            decided_at=at.isoformat(),
            expires_at=ex.close(day).isoformat(),
            rationale=f"Reduce reconciled {sym} holding at its registered horizon or purchase suspension.",
        )


def assess(home, account, prior, at, quote, clock=lambda: datetime.now(UTC)):
    result = dict(
        status="outside_regular_market",
        candidates=[],
        reasons=[],
        intents=[],
        invalid=set(),
        current=False,
    )
    working = [
        o
        for o in prior["orders"]
        if o.get("signal") and o["side"] == "buy" and o["status"] not in ex.TERMINAL
    ]
    invalid = {(ex.ACCELERATED, o["decision_id"]) for o in working}
    result["invalid"] = invalid
    try:
        rec, choices, reasons = selections(home, at)
        result.update(candidates=list(choices.values()), reasons=reasons)
    except (ValueError, TypeError, KeyError, sqlite3.Error, OSError):
        rec, choices = {}, {}
        result["reasons"].append("registered scanner observation unavailable")
    try:
        _, closing = ex.regular(at)
        if closing:
            return result
    except ValueError:
        return result
    try:
        ex.account_check(account, at, None)
        result["intents"].extend(exits(prior, at, quote, clock))
        observation_issues = observation_blockers(rec, at)
        result["current"] = not observation_issues
        if not result["current"]:
            result["status"] = "awaiting_current_regular_scanner_observation"
            result["reasons"] = list(
                dict.fromkeys(result["reasons"] + observation_issues)
            )
            return result
        day = at.astimezone(ex.NY).date()
        for o in working:
            try:
                q = quote(o["symbol"])
                validate_buy(
                    o["signal"],
                    q,
                    clock(),
                    o["quantity"],
                    ex.number(o["limit_price"]),
                    home,
                )
                invalid.discard((ex.ACCELERATED, o["decision_id"]))
            except (
                ValueError,
                RuntimeError,
                KeyError,
                TypeError,
                OSError,
                sqlite3.Error,
            ):
                pass
        sleeve = prior.get("accelerated") or {}
        budget = min(
            ex.ACCELERATED_LIMIT - ex.number(prior.get("capital_usd") or 0),
            ex.number(account["settled_cash"]),
            ex.number(account["cash_buying_power"]),
            ex.number(account["nav"]),
            ex.number(sleeve["cash_usd"])
            if sleeve.get("capital_usd")
            else ex.ACCELERATED_LIMIT,
        )
        result["status"] = "no_positive_executable_decision"
        entry_holds = [
            reason
            for check, reason in (
                (
                    bool(sleeve.get("positions")),
                    "scanner requires its experimental sleeve to be flat",
                ),
                (bool(working), "previous scanner buy is still working"),
                (bool(result["intents"]), "risk-reducing exit takes priority"),
                (
                    bool(sleeve.get("purchase_suspension")),
                    "experimental drawdown purchase suspension",
                ),
            )
            if check
        ]
        if entry_holds:
            result["reasons"].extend(entry_holds)
            return result
        if not choices:
            result["reasons"].append("no registered scanner decision")
        mark = sleeve.get("mark") or {}
        peak = ex.number(mark.get("peak_usd", sleeve.get("capital_usd") or budget))
        nav = ex.number(mark.get("equity_usd", sleeve.get("capital_usd") or budget))
        loss_room = max(D(0), nav - D(".90") * peak)
        proposed = []
        for sig in choices.values():
            sym = sig["symbol"]
            if sig["valid_day"] != str(day):
                result["reasons"].append(
                    f"{sym}: signal is valid for a different session"
                )
                continue
            if ex.stamp(sig["sealed"]) >= at:
                result["reasons"].append(
                    f"{sym}: signal must be sealed before evaluation"
                )
                continue
            if at_exit(day, day, sig["hold"], at):
                result["reasons"].append(
                    f"{sym}: entry cutoff reached for the signal horizon"
                )
                continue
            if any(o["decision_id"] == sig["id"] for o in prior["orders"]):
                result["reasons"].append(f"{sym}: decision ID already routed")
                continue
            if ex.number(account["positions"].get(sym, 0)) or any(
                o["symbol"] == sym and o["status"] not in ex.TERMINAL
                for o in account["orders"]
            ):
                result["reasons"].append(f"{sym}: existing position or order")
                continue
            try:
                q = quote(sym)
                _, ask = ex.validate_quote(q, sym, clock(), experimental=True)
                cash_units = int((budget - ex.number(q["fee_cap_usd"])) / ask)
                displayed_units = int(ex.number(q["ask_size"]))
                qty = min(cash_units, displayed_units)
                if qty <= 0:
                    if cash_units <= 0:
                        result["reasons"].append(
                            f"{sym}: verified pilot cash cannot cover one share plus fee reserve"
                        )
                    if displayed_units <= 0:
                        result["reasons"].append(
                            f"{sym}: displayed ask depth is below one whole share"
                        )
                    continue
                estimates = economics(sig, q, clock(), qty, ask)
                while qty > 0 and -D(estimates["adverse_usd"]) > loss_room:
                    qty -= 1
                    if qty:
                        estimates = economics(sig, q, clock(), qty, ask)
                ex.require(qty > 0, "adverse scenario exceeds remaining drawdown room")
                sig.update(estimates)
                ex.require(
                    D(estimates["expected_net_usd"]) > 0,
                    "expected return below round-trip execution costs",
                )
                proposed.append(
                    (
                        D(estimates["expected_net_usd"])
                        - D(estimates["expected_se_usd"]),
                        sig["id"],
                        dict(
                            strategy=ex.ACCELERATED,
                            decision_id=sig["id"],
                            symbol=sym,
                            side="buy",
                            signal=sig.copy(),
                            quantity=qty,
                            limit_price=str(ask),
                            decided_at=at.isoformat(),
                            expires_at=ex.close(day).isoformat(),
                            rationale=f"{sig['profile']} {sig['rule']}, {sig['hold']} sessions, cell {sig['cell']}. Expected net USD {estimates['expected_net_usd']}, adverse USD {estimates['adverse_usd']}.",
                        ),
                    )
                )
            except (
                ValueError,
                RuntimeError,
                KeyError,
                TypeError,
                OSError,
                ArithmeticError,
            ) as exc:
                result["reasons"].append(
                    f"{sym}: {exc}"
                    if isinstance(exc, (ex.Blocked, ex.Unavailable))
                    else f"{sym}: execution evidence unavailable"
                )
        if proposed:
            result["intents"].append(max(proposed)[2])
            result["status"] = "positive_executable_decision"
    except (
        ValueError,
        RuntimeError,
        KeyError,
        TypeError,
        OSError,
        ArithmeticError,
    ) as exc:
        result["status"] = "account_or_market_input_unavailable"
        result["reasons"].append(
            str(exc)
            if isinstance(exc, (ex.Blocked, ex.Unavailable))
            else type(exc).__name__
        )
    return result
