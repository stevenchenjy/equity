"""Funded daily and intraday decisions. Every routed order carries its research lineage."""

from datetime import date, timedelta
import math
from statistics import stdev
from ..engines.daily import evaluate_day
from ..execution import simulator
from ..execution.comparison import compare_opportunity
from ..risk.allocation import shadow_targets, reallocation
from ..risk.analytics import portfolio_risk
from .common import (
    ANCHOR,
    BOOKS,
    POLICY,
    close,
    digest,
    next_session,
    previous_session,
    stamp,
)
from .market import quote_map, return_panel
from .attribution import components, benchmarks, sleeve_contributions


def initial():
    return dict(
        books={
            b: simulator.initial_state(
                POLICY["capital"],
                margin=False,
                fractional=False,
                max_leverage={"D": 1.5, "E": 1.25}.get(b, 1.0),
            )
            for b in BOOKS
        },
        betas={b: 0.0 for b in BOOKS},
        benchmarks={},
        last_day=None,
        sessions=0,
        navs={b: [] for b in BOOKS},
        inventory={b: {} for b in BOOKS},
        seen_instructions={b: [] for b in BOOKS},
    )


def selected_method(book, op):
    imp = op["implementation"]
    s = imp["symbol"]
    if op["engine"] == "D" and s == "SH":
        return "inverse_etf", "SH"
    if book == "D" and op["engine"] == "C" and s == "QQQ":
        return "leveraged_etf", "TQQQ"
    return "ordinary", s


def risk_view(book, state, panel, day, sectors):
    h = state["books"][book]
    return portfolio_risk(
        h,
        history=panel,
        nav_history=state["navs"][book] or [h["metrics"]["nav"]],
        sector_map=sectors,
        financing_rate=POLICY["financing_rate_annual"],
        cutoff=day,
    )


def as_candidate(op, method, sym, mark, nav):
    imp = op["implementation"]
    cap = imp.get("target_weight")
    if imp.get("max_quantity") is not None:
        cap = min(1, imp["max_quantity"] * mark / nav)
    return dict(
        symbol=sym,
        engine=op["engine"],
        opportunity_id=op["opportunity_id"],
        eligible=imp["side"] == "buy",
        kind=method if method in ("leveraged_etf", "inverse_etf") else "ordinary",
        exposure_multiple={"TQQQ": 3.0, "SH": -1.0}.get(sym, 1.0),
        max_weight=cap,
    )


def process_book(b, state, rows, packet, market, quotes, vol, event):
    book = state["books"][b]
    nav = book["metrics"]["nav"]
    day = date.fromisoformat(packet["day"])
    at = packet["wall"]
    intra = packet["phase"] == "intraday"
    eligible = close(day if intra else next_session(day))
    if nav <= 0:
        for op in rows:
            event(
                "disposition",
                [b, op["version_id"], "insolvent"],
                dict(
                    book=b,
                    version=op["version_id"],
                    status="rejected",
                    reason="nonpositive portfolio equity",
                ),
            )
        return
    reserved_b = 0.0
    pending = []
    evidence = []
    for op in rows:
        if (
            op["status"] != "PROPOSED"
            or op["engine"]
            not in {"A": "A", "B": "B", "C": "ABC", "D": "ABCD", "E": "CD"}[b]
        ):
            continue
        imp = op["implementation"]
        m, s = selected_method(b, op)
        if s not in quotes or op["underlying"] not in quotes:
            event(
                "disposition",
                [b, op["version_id"], "missing"],
                dict(
                    book=b,
                    version=op["version_id"],
                    status="deferred",
                    reason="missing implementation mark",
                ),
            )
            continue
        candidate = as_candidate(op, m, s, quotes[s]["mark"], nav)
        evidence.append((op, m, s, candidate))
    adapt = (
        shadow_targets(
            b,
            [c for _, _, _, c in evidence],
            drawdown=max(0, -book["metrics"]["drawdown"]),
            realized_vol=vol,
            nav=nav,
        )
        if b in "CDE"
        else None
    )
    for op, method, s, candidate in evidence:
        imp = op["implementation"]
        source = op["source_link"] or {}
        eng = op["engine"]
        oid = op["opportunity_id"]
        version = op["version_id"]
        held = state["inventory"][b].get(eng, {}).get(s, 0.0)
        mark = quotes[s]["mark"]
        if eng == "B":
            target = (
                min(0.10, imp["max_quantity"] * mark / nav)
                if b == "B"
                else next(
                    (
                        d["weight"]
                        for d in adapt["decisions"]
                        if d["opportunity_id"] == oid
                    ),
                    0.0,
                )
            )
        elif b == "A":
            target = 0.99
        else:
            target = next(
                (d["weight"] for d in adapt["decisions"] if d["opportunity_id"] == oid),
                0.0,
            )
        if eng == "D":
            target = min(
                target,
                (imp.get("target_weight") or 0.0)
                * ({"D": 0.05, "E": 0.20}.get(b, 0.0)),
            )
        if imp["side"] == "sell":
            target = 0.0
        # A geared implementation buys one third as much fund NAV for the same intended opening exposure.
        if method == "leveraged_etf":
            target /= 3
        qty = (
            min(held, imp["max_quantity"]) * -1
            if eng == "B" and imp["side"] == "sell"
            else min(imp["max_quantity"], math.floor(nav * target / mark))
            if eng == "B"
            else math.floor(nav * target / mark) - held
        )
        if imp["side"] == "sell" and eng != "B":
            qty = -held
        if eng == "B" and b in "CD" and qty > 0:
            occupied = sum(
                n * quotes[name]["mark"]
                for name, n in state["inventory"][b].get("B", {}).items()
                if n and name in quotes
            )
            free = max(
                0, 0.20 * (adapt["risk_scale"] or 0.0) * nav - occupied - reserved_b
            )
            qty = min(qty, math.floor(free / mark))
        risk_unknown = (
            adapt is not None
            and adapt["status"] == "deferred"
            and not (eng == "B" and imp["side"] == "sell")
        )
        if risk_unknown:
            qty = 0
        cap = dict(
            quotes=quotes,
            cash_rate=POLICY["cash_rate_annual"],
            debit_spread=POLICY["financing_rate_annual"] - POLICY["cash_rate_annual"],
            requested_quantity=abs(qty),
            fractional=False,
            margin=False,
            max_leverage=book["max_leverage"],
            held_quantity=held,
            target_weight=max(
                0.0001,
                min(1.0, abs(qty) * mark / nav * abs(candidate["exposure_multiple"])),
            ),
        )
        compare_op = dict(op)
        if eng == "D":
            compare_op["underlying"] = "SPY"
        if qty < 0:
            compare_op = {
                **op,
                "direction": "reduce_long",
                "underlying": s,
                "implementation": {**imp, "symbol": s, "side": "sell"},
            }
            method = "ordinary"
        alternatives = compare_opportunity(
            compare_op,
            capital=nav,
            spot=quotes[compare_op["underlying"]]["mark"],
            capabilities=cap,
        )
        choice = next(
            (r for r in alternatives if r["method"] == method and r["symbol"] == s),
            None,
        )
        did = digest(["assessment", [b, version]])
        cid = event(
            "comparison",
            [b, version],
            dict(
                book=b,
                opportunity_id=oid,
                version=version,
                decision_id=did,
                chosen_method=method,
                alternatives=alternatives,
            ),
        )
        instruction = imp.get("instruction_id")
        replacement = None
        reason = None
        if (
            eng == "B"
            and qty > 0
            and qty * mark > book["metrics"]["spendable"] - reserved_b
        ):
            replacement = reallocation(
                None,
                None,
                uncertainty=None,
                cost=None,
                variance_before=None,
                variance_after=None,
                liquid=True,
            )
            if replacement["decision"] != "replace":
                reason = "insufficient settled cash; no evidenced advantage for liquidating another position"
        if (
            method == "leveraged_etf"
            and qty > 0
            and choice
            and choice["status"] == "modeled_feasible"
        ):
            ordinary = next(
                (r for r in alternatives if r["method"] == "ordinary"), None
            )
            if (
                not ordinary
                or ordinary["status"] != "modeled_feasible"
                or choice["modeled_capital_required_usd"]
                >= ordinary["modeled_capital_required_usd"]
            ):
                reason = "matched geared implementation offers no demonstrable capital saving"
            elif (quotes[s]["ask"] / quotes[s]["mark"] - 1) / 3 > (
                quotes[op["underlying"]]["ask"] / quotes[op["underlying"]]["mark"] - 1
            ) + 1e-10:
                reason = (
                    "geared implementation spread exceeds matched ordinary exposure"
                )

        if nav <= 0:
            reason = "insolvent"
        elif eng == "B" and instruction in state["seen_instructions"][b]:
            reason = "previously routed native instruction"
        elif eng == "B" and any(
            x["status"] not in simulator.DONE and s in x["remaining"]
            for x in book["orders"].values()
        ):
            reason = "existing pending symbol order"
        elif risk_unknown:
            reason = "missing risk inputs; preserve holding"
        elif not qty:
            reason = "whole-share size zero or no shadow inventory"
        elif (
            eng != "B"
            and abs(qty) * mark / nav < (0.0025 if eng == "D" else 0.02)
            and target > 0
        ):
            reason = f"inside registered {0.25 if eng == 'D' else 2:g} percentage point rebalance band"
        elif stamp(imp["expires_at"]) < eligible or (
            imp.get("starts_at") and stamp(imp["starts_at"]) > eligible
        ):
            reason = "outside original window"
        elif not choice or choice["status"] != "modeled_feasible":
            reason = "instrument unavailable under registered comparison"
        elif qty > 0 and adapt and adapt["status"] == "deferred":
            reason = "incomplete sizing or market risk inputs"
        allocation = dict(
            replacement_comparison=replacement,
            book=b,
            opportunity_id=oid,
            version=version,
            decision_id=did,
            comparison_id=cid,
            weight=target,
            units=qty,
            symbol=s,
            method=method,
            profile=adapt["profile"] if adapt else b,
            risk_scale=adapt["risk_scale"] if adapt else 1.0,
            reserve=adapt["reserve_weight"] if adapt else None,
            reason=reason or "registered target with source and lot constraints",
        )
        aid = event("allocation", [b, version], allocation)
        if reason:
            continue
        leg = dict(symbol=s, quantity=qty)
        if imp.get("limit_price") is not None:
            leg["limit"] = imp["limit_price"]
        order = dict(
            id=digest([b, instruction or version, aid]),
            decision_id=did,
            opportunity_id=oid,
            allocation_id=aid,
            version_id=version,
            instruction_id=instruction,
            engine=eng,
            created_at=at,
            information_cutoff=op["information_cutoff"],
            eligible_at=eligible.isoformat(),
            expires_at=imp["expires_at"],
            legs=[leg],
            type="limit" if "limit" in leg else "market",
            tif="DAY",
            partial=True,
        )
        pending.append(order)
        if eng == "B" and qty > 0:
            reserved_b += qty * mark
    # Reductions are submitted first. Settlement and cash checks still apply separately at execution.
    for order in sorted(pending, key=lambda r: (r["legs"][0]["quantity"] > 0, r["id"])):
        book = simulator.submit(book, order, quotes=quotes)
        rec = book["orders"][order["id"]]
        event("order", [b, order["id"]], dict(book=b, **rec))
        if order["instruction_id"] and rec["status"] == "accepted":
            state["seen_instructions"][b].append(order["instruction_id"])
    state["books"][b] = book


def step(previous, packet, sectors):
    from copy import deepcopy

    state = deepcopy(previous)
    events = {}

    def event(kind, key, body):
        eid = digest([kind, key])
        old = events.get((kind, eid))
        if old is not None and old != body:
            raise ValueError("conflicting research event")
        events[kind, eid] = body
        return eid

    day = date.fromisoformat(packet["day"])
    market = packet["market"]
    at = packet["wall"]
    phase = packet["phase"]
    intra = phase == "intraday"
    panel = return_panel(market)
    quotes = quote_map(market)
    expected_day = str(previous_session(day)) if intra else str(day)
    if any(
        stamp(p["available_at"]) > stamp(at) or p["session"] != expected_day
        for p in market.values()
    ):
        raise ValueError("future or stale source receipt in portfolio inputs")
    required = [date.fromisoformat(expected_day)]
    for _ in range(62):
        required.append(previous_session(required[-1]))
    daily = [
        panel[str(d)]["SPY"]
        for d in reversed(required)
        if "SPY" in panel.get(str(d), {})
    ]
    vol = stdev(daily) * math.sqrt(252) if len(daily) == 63 else None
    perf = {}
    risks = {}
    attribution = {}
    sleeves = {}
    day_betas = {}
    for b in BOOKS:
        if intra and b != "B":
            continue
        before = state["books"][b]
        if any(o["request"].get("engine") == "B" for o in before["orders"].values()):
            from ..engines.active import active_records

            cancel_clock = (
                at if intra else (close(day) - timedelta(microseconds=1)).isoformat()
            )
            source = (
                packet["registry"]
                if intra
                else packet.get("preclose_registry", {"status": "unavailable"})
            )
            valid = active_records(
                str(day), cancel_clock, cancel_clock, "intraday", source
            )
            valid_ids = {
                r["implementation"].get("instruction_id")
                for r in valid
                if r["status"] == "PROPOSED"
            }
            for k, o in list(before["orders"].items()):
                req = o["request"]
                if (
                    req.get("engine") == "B"
                    and req.get("instruction_id") not in valid_ids
                ):
                    before = simulator.cancel(before, k, at=cancel_clock)
                    event(
                        "cancellation",
                        [b, k, at],
                        dict(
                            book=b,
                            order_id=k,
                            decision_id=req["decision_id"],
                            reason="original canonical draft no longer verified",
                            mark_decision_time=cancel_clock,
                        ),
                    )
            state["books"][b] = before
        if not intra:
            # Existing, actually sealed orders can execute; new signals are evaluated only after marking.
            marked = simulator.advance(
                before,
                at=close(day).isoformat(),
                quotes=quotes,
                actions=[a for v in market.values() for a in v["actions"]],
                rates={
                    "cash_rate": POLICY["cash_rate_annual"],
                    "debit_spread": POLICY["financing_rate_annual"]
                    - POLICY["cash_rate_annual"],
                },
            )
            for signal in marked["events"][len(before["events"]) :]:
                if signal.get("kind", signal.get("event")) == "reduction_due":
                    event(
                        "risk_decision",
                        [b, signal["decision_id"]],
                        dict(book=b, **signal),
                    )
            inventory = state["inventory"][b]
            sleeves[b] = sleeve_contributions(before, marked, inventory, market)
            for r in market.values():
                for action in r["actions"]:
                    if action["kind"] == "split":
                        sym = action["symbol"]
                        for lots in inventory.values():
                            if sym in lots:
                                lots[sym] *= action["ratio"]
            for f in marked["fills"][len(before["fills"]) :]:
                req = marked["orders"].get(f["order_id"], {}).get("request", {})
                eng = req.get("engine")
                if not eng and req.get("id", "").startswith("@risk/"):
                    event(
                        "order",
                        [b, req["id"]],
                        dict(
                            book=b,
                            request=req,
                            status="system reduction",
                            reason="prior recorded risk breach",
                        ),
                    )
                if eng:
                    lots = inventory.setdefault(eng, {})
                    lots[f["symbol"]] = lots.get(f["symbol"], 0.0) + f["quantity"]
                elif f["quantity"] < 0:
                    rest = -f["quantity"]
                    for label in sorted(inventory):
                        lots = inventory[label]
                        have = lots.get(f["symbol"], 0.0)
                        used = min(rest, have)
                        if used:
                            lots[f["symbol"]] -= used
                            rest -= used

                event(
                    "fill",
                    [b, f["id"]],
                    dict(book=b, late_source=not packet["timely"], **f),
                )
            for k, o in marked["orders"].items():
                if (
                    k not in before["orders"]
                    or before["orders"][k]["status"] != o["status"]
                ):
                    event("order_outcome", [b, k, day.isoformat()], dict(book=b, **o))
            for sym, count in marked["positions"].items():
                net = sum(lots.get(sym, 0.0) for lots in inventory.values())
                # Split cash-in-lieu can remove a sub-share remainder for the whole book.
                if abs(net - count) > 1e-8:
                    remainder = net - count
                    if remainder < 0 or remainder >= 1:
                        raise ValueError("sleeve inventories disagree with portfolio")
                    for label in sorted(inventory):
                        lots = inventory[label]
                        used = min(lots.get(sym, 0.0), remainder)
                        if used:
                            lots[sym] -= used
                            remainder -= used
            event(
                "position",
                [b, str(day)],
                dict(
                    book=b,
                    session=str(day),
                    asof=close(day).isoformat(),
                    positions=marked["positions"],
                    sleeves=inventory,
                    settled_cash=marked["cash_settled"],
                    nav=marked["metrics"]["nav"],
                    simulated_fills=[
                        f["id"] for f in marked["fills"][len(before["fills"]) :]
                    ],
                ),
            )
            state["books"][b] = marked
            nav = marked["metrics"]["nav"]
            perf[b] = dict(
                nav=nav,
                daily=nav / before["metrics"]["nav"] - 1
                if before["metrics"]["nav"] > 0
                else None,
            )
            attribution[b] = components(before, marked, market, sectors)
            state["navs"][b].append(nav)
            risks[b] = risk_view(b, state, panel, day.isoformat(), sectors)
            day_betas[b] = risks[b]["market_risk"]["beta"]
        beta = day_betas.get(b)
        if packet["timely"]:
            rows = evaluate_day(
                str(day),
                at,
                at,
                market,
                registry=packet["registry"],
                phase=phase,
                profile=dict(
                    allow_hedge=b in "DE",
                    portfolio_beta=beta,
                    beta_available_at=at,
                    beta_sha256=digest(
                        [b, beta, day.isoformat(), state["books"][b]["positions"]]
                    ),
                ),
            )
            for op in rows:
                if intra and op["engine"] != "B":
                    continue
                event("opportunity", op["version_id"], op)
                event(
                    "assessment",
                    [b, op["version_id"]],
                    dict(
                        book=b,
                        decision_id=digest(["assessment", [b, op["version_id"]]]),
                        opportunity_id=op["opportunity_id"],
                        version=op["version_id"],
                        status=op["status"],
                        reason=op["reason"],
                    ),
                )
            process_book(b, state, rows, packet, market, quotes, vol, event)
        # Detailed immutable events live in the journal. Only open orders and accounting state are needed to advance.
        book = state["books"][b]
        book["fills"] = []
        book["events"] = []
        book["orders"] = {
            k: v for k, v in book["orders"].items() if v["status"] not in simulator.DONE
        }
    summary = None
    if not intra:
        if state["last_day"]:
            distances = (day - date.fromisoformat(state["last_day"])).days
            controls = benchmarks(
                state["benchmarks"], market, distances, state["betas"]
            )
        else:
            controls = {
                k: dict(nav=POLICY["capital"], daily=0.0)
                for k in POLICY["controls"][:-1] + ["matched_" + b for b in BOOKS]
            }
        state.update(
            benchmarks=controls,
            last_day=str(day),
            betas=day_betas,
            sessions=state["sessions"] + int(day > ANCHOR),
        )
        summary = dict(
            day=str(day),
            anchor=day == ANCHOR,
            session_number=state["sessions"],
            timely=packet["timely"],
            performance=perf,
            benchmarks=controls,
            risk=risks,
            attribution=attribution,
            sleeve_dollars=sleeves,
        )
        event("valuation", str(day), summary)
    return state, events, summary
