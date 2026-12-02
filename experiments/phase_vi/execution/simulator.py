"""Pure JSON-in/JSON-out simulated execution. No I/O except frozen package config."""

from copy import deepcopy
from datetime import date
import hashlib
import json
import math
from pathlib import Path
from types import SimpleNamespace

from experiments.phase_iv.execution.ledger import Instrument, MockBroker, Quote
from .calendar_clock import NY, latest_completed, regular, settlement_date, stamp

CFG = json.loads(Path(__file__).with_name("config.json").read_text())
EPS = 1e-8
DONE = {"filled", "rejected", "canceled", "expired", "unfilled"}


def fingerprint(obj):
    return hashlib.sha256(
        json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    ).hexdigest()


def finite(v):
    return type(v) in (int, float) and math.isfinite(v)


def initial_state(capital, *, margin=False, fractional=True, max_leverage=1.0):
    if (
        not finite(capital)
        or capital <= 0
        or not finite(max_leverage)
        or max_leverage <= 0
    ):
        raise ValueError("invalid account or leverage")
    st = dict(
        version=1,
        capital=float(capital),
        cash_settled=float(capital),
        margin=bool(margin),
        fractional=bool(fractional),
        max_leverage=float(max_leverage),
        positions={},
        basis={},
        instruments={},
        quotes={},
        orders={},
        fills=[],
        events=[],
        receivables=[],
        applied_actions={},
        last_at=None,
        last_event_at=None,
        last_hash=None,
        force_symbols=[],
        default=False,
        high_water=float(capital),
        rates={
            "cash_rate": CFG["account"]["cash_rate"],
            "debit_spread": CFG["account"]["debit_spread"],
        },
        totals={
            k: 0.0
            for k in [
                "realized_pnl",
                "cash_interest",
                "financing",
                "borrow",
                "fees",
                "spread_cost",
                "slippage",
                "dividends",
                "turnover_notional",
            ]
        },
    )
    st["metrics"] = metrics(st)
    return st


def instrument(symbol, override=None):
    multiple = {"TQQQ": 3, "SQQQ": -3, "SH": -1}.get(symbol, 1)
    underlying = {"TQQQ": "QQQ", "SQQQ": "QQQ", "SH": "SPY"}.get(symbol, symbol)
    i = dict(
        symbol=symbol,
        underlying=underlying,
        kind="fund" if symbol in ("SPY", "QQQ", "TQQQ", "SQQQ", "SH") else "stock",
        multiplier=1,
        strike=0.0,
        expiry=None,
        leverage_multiple=multiple,
        initial=1.0 if abs(multiple) > 1 else 0.5,
        maintenance=0.75 if abs(multiple) > 1 else 0.30,
        step=0.001,
        settlement="cash",
        exercise_style="european",
        price_basis="as_traded",
    )
    i.update(override or {})
    if symbol in ("SPY", "QQQ", "TQQQ", "SQQQ", "SH") and (
        i["underlying"] != underlying
        or i["leverage_multiple"] != multiple
        or i["kind"] not in ("fund", "etf")
    ):
        raise ValueError("registered fund exposure terms disagree")
    if i["kind"] == "etf":
        i["kind"] = "fund"
    if i["kind"] in ("put", "call"):
        if (
            not i["expiry"]
            or not finite(i["strike"])
            or i["strike"] <= 0
            or type(i["multiplier"]) != int
            or i["multiplier"] <= 0
        ):
            raise ValueError("incomplete option specification")
        date.fromisoformat(i["expiry"])
        i["step"] = 1.0
        i["initial"] = i["maintenance"] = 1.0
        if i["exercise_style"] not in ("european", "american") or i[
            "settlement"
        ] not in ("physical", "cash"):
            raise ValueError("unsupported option terms")
    elif i["kind"] not in ("stock", "fund") or i["multiplier"] != 1:
        raise ValueError("unsupported instrument")
    if (
        i["symbol"] != symbol
        or not isinstance(i["underlying"], str)
        or not i["underlying"]
        or not 0 < i["maintenance"] <= i["initial"] <= 1
        or not finite(i["leverage_multiple"])
        or i["leverage_multiple"] == 0
        or not finite(i["step"])
        or i["step"] <= 0
        or i["price_basis"] not in ("as_traded", "total_return")
    ):
        raise ValueError("invalid instrument terms")
    return i


def validate_quote(symbol, q, inst, at):
    if (
        not isinstance(q, dict)
        or not q.get("source")
        or not q.get("asof")
        or stamp(q["asof"]) > stamp(at)
    ):
        raise ValueError("missing provenance or future quote")
    if q.get("available_at") and stamp(q["available_at"]) < stamp(q["asof"]):
        raise ValueError("quote receipt precedes market observation")
    fields = ["mark", "bid", "ask", "depth", "spot", "delta"]
    if inst["kind"] in ("call", "put"):
        fields += ["gamma", "vega", "theta"]
    if (
        any(not finite(q.get(k)) for k in fields)
        or not 0 <= q["bid"] <= q["mark"] <= q["ask"]
        or q["spot"] <= 0
        or q["depth"] < 0
    ):
        raise ValueError("invalid mark, risk input or book")
    if inst["kind"] in ("call", "put"):
        signed_delta = q["delta"] if inst["kind"] == "call" else -q["delta"]
        if not 0 <= signed_delta <= 1:
            raise ValueError("invalid vanilla option delta")
    else:
        if q["mark"] <= 0:
            raise ValueError("nonpositive equity mark")
        if not math.isclose(
            q["delta"] * q["spot"], inst["leverage_multiple"] * q["mark"], rel_tol=1e-7
        ):
            raise ValueError("quote delta disagrees with instrument exposure multiple")
        if inst["underlying"] == symbol and not math.isclose(
            q["spot"], q["mark"], rel_tol=1e-7
        ):
            raise ValueError("underlying spot disagrees with equity mark")
    for key in ("borrow_available", "borrow_rate"):
        if key in q and (not finite(q[key]) or q[key] < 0):
            raise ValueError("bad borrow specification")


def _view(st, positions=None, cash=None):
    poss = st["positions"] if positions is None else positions
    instruments = {}
    quotes = {}
    for s in set(poss) | set(st["instruments"]):
        a = st["instruments"][s]
        instruments[s] = Instrument(
            s,
            a["underlying"],
            a["kind"],
            a["multiplier"],
            a["strike"],
            date.fromisoformat(a["expiry"]) if a["expiry"] else None,
            a["step"] < 1,
            a["initial"],
            a["maintenance"],
        )
        if s in st["quotes"]:
            q = st["quotes"][s]
            quotes[s] = Quote(
                stamp(q["asof"]).date(),
                q["mark"],
                q["bid"],
                q["ask"],
                q["depth"],
                q["spot"],
                q["delta"],
                q.get("borrow_available", 0),
                q.get("gamma", 0),
                q.get("vega", 0),
                q.get("theta", 0),
            )
    cs = (
        st["cash_settled"] + sum(r["amount"] for r in st["receivables"])
        if cash is None
        else cash
    )
    available = st["cash_settled"] + sum(
        min(0.0, r["amount"]) for r in st["receivables"]
    )
    return SimpleNamespace(
        positions=poss,
        instruments=instruments,
        quotes=quotes,
        margin=st["margin"],
        settled=st["cash_settled"],
        cash=lambda: cs,
        spendable=lambda: available,
    )


def metrics(state, *, quotes=None, instruments=None):
    st = {
        **state,
        "quotes": quotes if quotes is not None else state["quotes"],
        "instruments": instruments if instruments is not None else state["instruments"],
    }
    v = _view(st)
    r = MockBroker.metrics(v)
    # Ratios have no economic denominator once account equity is nonpositive.
    r = {k: (value if math.isfinite(value) else None) for k, value in r.items()}
    r.update(st["totals"])
    r["unrealized_pnl"] = sum(
        n
        * st["instruments"][s]["multiplier"]
        * (st["quotes"][s]["mark"] - st["basis"][s])
        for s, n in st["positions"].items()
        if n
    )
    r["high_water"] = max(st["high_water"], r["nav"])
    r["drawdown"] = r["nav"] / r["high_water"] - 1
    r["margin_call"] = bool(st["force_symbols"])
    r["insolvent"] = st["default"]
    if r["margin_call"] or r["insolvent"]:
        r["buying_power_stock"] = 0.0
    return r


def balance_change(st, amount, due, origin):
    if abs(amount) > 1e-12:
        st["receivables"].append(dict(amount=amount, date=due, origin=origin))


def book_position(st, s, qty, px):
    n = st["positions"].get(s, 0.0)
    old = st["basis"].get(s, 0.0)
    after = n + qty
    if n * qty < 0:
        cover = min(abs(n), abs(qty))
        st["totals"]["realized_pnl"] += (
            cover
            * math.copysign(1, n)
            * (px - old)
            * st["instruments"][s]["multiplier"]
        )
    if abs(after) < EPS:
        after = 0.0
        cost = 0.0
    elif not n or after * n < 0:
        cost = px
    elif n * qty > 0:
        cost = (old * abs(n) + px * abs(qty)) / abs(after)
    else:
        cost = old
    st["positions"][s] = after
    st["basis"][s] = cost


def reason(st, order):
    if any(
        not isinstance(order.get(k), str) or not order[k].strip()
        for k in ("id", "decision_id", "opportunity_id")
    ):
        return "missing order/decision/opportunity identity"
    if order["id"].startswith("@"):
        return "reserved system order identity"
    if st["default"] or st["force_symbols"]:
        return "risk restriction"
    try:
        c, e, x = map(
            stamp, [order["created_at"], order["eligible_at"], order["expires_at"]]
        )
        if (
            not c < e <= x
            or (
                order.get("information_cutoff")
                and stamp(order["information_cutoff"]) > c
            )
            or (st["last_at"] and c < stamp(st["last_at"]))
        ):
            return "invalid information or order clock"
        regular(e)
    except (ValueError, TypeError, KeyError):
        return "invalid order clock or session"
    if order.get("type") not in ("market", "limit") or order.get("tif") not in (
        "DAY",
        "GTC",
    ):
        return "unsupported order type or duration"
    legs = order.get("legs")
    if not isinstance(legs, list) or not legs:
        return "missing legs"
    if any(
        not isinstance(l, dict) or not isinstance(l.get("symbol"), str) for l in legs
    ):
        return "invalid legs"
    if len({l["symbol"] for l in legs}) != len(legs):
        return "duplicate leg"
    for l in legs:
        s = l["symbol"]
        q = l.get("quantity")
        if s not in st["instruments"] or not finite(q) or not q:
            return "invalid instrument or quantity"
        inst = st["instruments"][s]
        step = quantity_step(st, inst)
        if abs(q / step - round(q / step)) > 1e-6:
            return "unsupported fractional quantity"
        if (order["type"] == "limit") != (l.get("limit") is not None) or (
            l.get("limit") is not None and (not finite(l["limit"]) or l["limit"] <= 0)
        ):
            return "invalid limit"
        quote = st["quotes"].get(s)
        if not quote:
            return "missing decision risk inputs"
        cutoff = stamp(order.get("information_cutoff") or order["created_at"])
        if stamp(quote["asof"]) > cutoff or (
            quote.get("available_at") and stamp(quote["available_at"]) > cutoff
        ):
            return "decision quote after information cutoff"
        if stamp(quote["asof"]).astimezone(NY).date() < latest_completed(c):
            return "stale decision quote"
        if (
            inst["kind"] in ("put", "call")
            and date.fromisoformat(inst["expiry"]) < e.astimezone(NY).date()
        ):
            return "contract already expired"
        if (
            inst["kind"] not in ("put", "call")
            and st["positions"].get(s, 0) + q < min(st["positions"].get(s, 0), 0) - EPS
        ):
            if (
                not st["margin"]
                or quote.get("borrow_available", 0)
                < abs(min(0, st["positions"].get(s, 0) + q))
                or "borrow_rate" not in quote
            ):
                return "short locate or borrow rate unavailable"
    return ""


def quantity_step(st, inst):
    if inst["kind"] in ("put", "call") or not st["fractional"]:
        return max(1.0, inst["step"])
    return inst["step"]


def emit(st, kind, at, **detail):
    st["events"].append(dict(kind=kind, at=at, **detail))


def check_open_terms(st, symbol, terms):
    old = st["instruments"].get(symbol)
    if old is None or old == terms:
        return
    pending = any(
        rec["status"] not in DONE and symbol in rec["remaining"]
        for rec in st["orders"].values()
    )
    if st["positions"].get(symbol, 0) or pending:
        raise ValueError(
            "held or pending instrument terms changed outside corporate action"
        )


def submit(state, order, *, instruments=None, quotes=None):
    st = deepcopy(state)
    key = order.get("id")
    if not isinstance(key, str) or not key.strip():
        raise ValueError("simulation order ID required")
    if key in st["orders"]:
        if st["orders"][key]["request"] != order:
            raise ValueError("order idempotency conflict")
        return st
    requested = order.get("created_at")
    if (
        requested
        and st.get("last_event_at")
        and stamp(requested) < stamp(st["last_event_at"])
    ):
        raise ValueError("out-of-order research instruction")
    preview = st
    if quotes is not None or instruments is not None:
        preview = deepcopy(st)
        for s, i in (instruments or {}).items():
            terms = instrument(s, i)
            check_open_terms(st, s, terms)
            preview["instruments"][s] = terms
        for s, q in (quotes or {}).items():
            preview["instruments"].setdefault(s, instrument(s))
            validate_quote(s, q, preview["instruments"][s], order["created_at"])
            preview["quotes"][s] = q
        st["instruments"] = preview["instruments"]
    why = reason(preview, order)
    pending = dict(
        request=deepcopy(order),
        status="rejected" if why else "accepted",
        reason=why,
        remaining={
            l["symbol"]: l["quantity"]
            for l in order.get("legs", [])
            if isinstance(l, dict) and "quantity" in l and "symbol" in l
        },
    )
    st["orders"][key] = pending
    if requested:
        st["last_event_at"] = stamp(requested).isoformat()
    emit(
        st,
        pending["status"],
        order.get("created_at"),
        order_id=key,
        decision_id=order.get("decision_id"),
        reason=why,
    )
    return st


def execution_price(quoted_side, signed_quantity):
    sign = 1 if signed_quantity > 0 else -1
    return quoted_side * (1 + sign * CFG["fees"]["adverse_slippage_bps"] / 10000)


def transaction_fee(quantity, fill_price, option=False):
    if not quantity:
        return 0.0
    if option:
        return abs(quantity) * CFG["fees"]["option_fee_per_contract"]
    return max(
        CFG["fees"]["stock_minimum_usd"],
        abs(quantity) * fill_price * CFG["fees"]["stock_bps_per_side"] / 10000,
    )


def _fill(st, rec, at, day, used, forced=False):
    order = rec["request"]
    batch = []
    pos = st["positions"].copy()
    settlements = {}
    partial = bool(order.get("partial", False) and len(order["legs"]) == 1)
    for leg in order["legs"]:
        s = leg["symbol"]
        qty = rec["remaining"][s]
        if abs(qty) < EPS:
            continue
        inst = st["instruments"][s]
        q = st["quotes"].get(s)
        if not q or stamp(q["asof"]) != stamp(at):
            return "stale or missing execution quote"
        opt = inst["kind"] in ("put", "call")
        if opt and day > date.fromisoformat(inst["expiry"]):
            return "expired option"
        sign = 1 if qty > 0 else -1
        depth = max(0, q["depth"] - used.get((s, sign), 0.0))
        if depth + EPS < abs(qty):
            if not partial:
                return "insufficient displayed depth"
            step = quantity_step(st, inst)
            qty = sign * math.floor((depth + 1e-9) / step) * step
            if abs(qty) < EPS:
                return "insufficient displayed depth"
        side = q["ask"] if qty > 0 else q["bid"]
        if side <= 0:
            return "missing executable side price"
        px = execution_price(side, qty)
        if leg.get("limit") is not None:
            limit = rec.get("limits", {}).get(s, leg["limit"])
            if (qty > 0 and px > limit + EPS) or (qty < 0 and px < limit - EPS):
                return "limit not marketable after slippage"
        if not forced and not opt and pos.get(s, 0) + qty < min(pos.get(s, 0), 0) - EPS:
            if (
                not st["margin"]
                or metrics(st)["nav"] < CFG["account"]["minimum_margin_equity"]
                or "borrow_rate" not in q
                or -pos.get(s, 0) - qty > q.get("borrow_available", 0) + EPS
            ):
                return "short locate or margin unavailable at fill"
        fee = transaction_fee(qty, px, opt)
        group = (
            (inst["underlying"], inst["expiry"], inst["kind"], inst["multiplier"])
            if opt
            else (s,)
        )
        due = settlement_date(day, opt)
        sc = (group, due)
        settlements[sc] = settlements.get(sc, 0.0) - qty * px * inst["multiplier"] - fee
        pos[s] = pos.get(s, 0.0) + qty
        batch.append((s, qty, px, fee, side, q, inst))
    if not batch:
        return "no remaining units"
    before = metrics(st)
    view = _view(st, pos, before["cash"] + sum(settlements.values()))
    trial = MockBroker.metrics(view)
    if not forced:
        if not MockBroker.coverage(view, pos):
            return "uncovered option exposure"
        if (
            not st["margin"] or trial["nav"] < CFG["account"]["minimum_margin_equity"]
        ) and before["spendable"] + sum(min(0, v) for v in settlements.values()) < -EPS:
            return "insufficient settled cash"
        if (
            st["margin"]
            and trial["initial_required"] > trial["nav"] + EPS
            and trial["initial_required"] >= before["initial_required"] - EPS
        ):
            return "insufficient initial margin"
        gross = trial["gross_leg_delta"]
        if not finite(gross):
            return "gross exposure ceiling"
        if gross > st["max_leverage"] + EPS:
            # An inherited overage can be unwound; it cannot fund a new offsetting position.
            reducing = all(
                qty * st["positions"].get(s, 0) < 0
                and abs(qty) <= abs(st["positions"][s]) + EPS
                for s, qty, *_ in batch
            )
            if (
                not reducing
                or before["gross_leg_delta"] is None
                or gross >= before["gross_leg_delta"] - EPS
            ):
                return "gross exposure ceiling"
    key = order["id"]
    for (_, due), amount in settlements.items():
        balance_change(st, amount, due, key)
    for s, n, px, fee, side, q, inst in batch:
        sign = 1 if n > 0 else -1
        used[s, sign] = used.get((s, sign), 0.0) + abs(n)
        book_position(st, s, n, px)
        spread = n * (side - q["mark"]) * inst["multiplier"]
        slippage = n * (px - side) * inst["multiplier"]
        value = abs(n) * px * inst["multiplier"]
        for k, v in (
            ("fees", fee),
            ("spread_cost", spread),
            ("slippage", slippage),
            ("turnover_notional", value),
        ):
            st["totals"][k] += v
        fill = dict(
            id=fingerprint([key, at, s]),
            order_id=key,
            decision_id=order["decision_id"],
            opportunity_id=order["opportunity_id"],
            at=at,
            symbol=s,
            quantity=n,
            price=px,
            mark=q["mark"],
            notional=value,
            fee=fee,
            spread_cost=spread,
            slippage=slippage,
            source=q["source"],
            quote_asof=q["asof"],
            execution="simulation",
            settlement_date=settlement_date(day, inst["kind"] in ("call", "put")),
        )
        st["fills"].append(fill)
        rec["remaining"][s] -= n
    rec["status"] = (
        "filled"
        if all(abs(n) < EPS for n in rec["remaining"].values())
        else "partially_filled"
    )
    rec["reason"] = ""
    emit(st, rec["status"], at, order_id=key, decision_id=order["decision_id"])
    return ""


def _settle_contract(st, s, count, at, why, spot):
    i = st["instruments"][s]
    d = stamp(at).astimezone(NY).date()
    n = count
    intrinsic = (spot - i["strike"]) * (1 if i["kind"] == "call" else -1)
    deliver = why != "expiry" or intrinsic >= 0.01 - EPS
    value = intrinsic if deliver else 0.0
    delta = n * i["multiplier"] * (1 if i["kind"] == "call" else -1)
    book_position(st, s, -n, value)
    cash = n * i["multiplier"] * value
    under = i["underlying"]
    if (
        under not in st["quotes"]
        or stamp(st["quotes"][under]["asof"]) != stamp(at)
        or abs(st["quotes"][under]["mark"] - spot) > 1e-7 * max(spot, 1)
    ):
        raise ValueError("fresh matching underlying settlement mark required")
    if deliver and i["settlement"] == "physical":
        book_position(st, under, delta, spot)
        cash -= delta * spot
    balance_change(st, cash, settlement_date(d, True), why + "/" + s)
    emit(
        st,
        "contract_" + why,
        at,
        symbol=s,
        contracts=n,
        intrinsic=value,
        settlement=i["settlement"],
        delivered_quantity=delta if deliver and i["settlement"] == "physical" else 0.0,
        cash=cash,
    )


def _actions(st, actions, at, day):
    opening = st["positions"].copy()
    splits = {}
    for action in {
        a["id"]: a for a in actions if a["id"] not in st["applied_actions"]
    }.values():
        if action["kind"] == "split":
            ratio = action["ratio"]
            if not finite(ratio) or ratio <= 0:
                raise ValueError("invalid split ratio")
            symbol = action["symbol"]
            splits[symbol] = splits.get(symbol, 1.0) * ratio
    # Pre-fill dividends belong to opening holders, even when shares are subsequently delivered.
    sequence = {"split": 0, "dividend": 1}
    for a in sorted(actions, key=lambda item: sequence.get(item["kind"], 2)):
        key = a["id"]
        if key in st["applied_actions"]:
            if st["applied_actions"][key] != fingerprint(a):
                raise ValueError("corporate-action identity conflict")
            continue
        if a["effective_date"] != day.isoformat() or stamp(a["known_at"]) > stamp(at):
            raise ValueError("corporate action clock mismatch")
        s = a["symbol"]
        i = st["instruments"][s]
        n = st["positions"].get(s, 0.0)
        kind = a["kind"]
        if (
            kind in ("dividend", "split")
            and st["last_at"]
            and stamp(st["last_at"]).astimezone(NY).date() == day
        ):
            raise ValueError(
                "new opening corporate action after a processed intraday tick"
            )
        if i["price_basis"] == "total_return" and kind in ("split", "dividend"):
            raise ValueError("cash/share action would double-count total-return units")
        if kind == "margin_terms":
            initial, maintenance = a.get("initial"), a.get("maintenance")
            if (
                not finite(initial)
                or not finite(maintenance)
                or not 0 < maintenance <= initial <= 1
                or i["kind"] in ("call", "put")
            ):
                raise ValueError("invalid changed margin requirement")
            st["instruments"][s] = instrument(
                s, {**i, "initial": initial, "maintenance": maintenance}
            )
            emit(
                st,
                "margin_requirement_change",
                at,
                symbol=s,
                initial=initial,
                maintenance=maintenance,
            )
        elif kind == "dividend":
            if (
                not finite(a["amount"])
                or a["amount"] < 0
                or date.fromisoformat(a["pay_date"]) < day
            ):
                raise ValueError("invalid dividend amount or pay date")
            n = opening.get(s, 0.0)
            if s in splits:
                basis = a.get("share_basis")
                if basis not in ("pre_split", "post_split"):
                    raise ValueError(
                        "co-dated split and dividend require explicit share basis"
                    )
                if basis == "post_split":
                    n *= splits[s]
            value = n * a["amount"]
            st["totals"]["dividends"] += value
            balance_change(st, value, a["pay_date"], key)
            emit(
                st,
                "dividend_entitlement",
                at,
                symbol=s,
                quantity=n,
                amount=value,
                pay_date=a["pay_date"],
            )
        elif kind == "split":
            r = a["ratio"]
            if not finite(r) or r <= 0:
                raise ValueError("invalid split ratio")
            linked = {
                sym
                for sym, j in st["instruments"].items()
                if j["underlying"] == s
                and j["kind"] in ("call", "put")
                and (
                    st["positions"].get(sym, 0)
                    or any(
                        o["status"] not in DONE and sym in o["remaining"]
                        for o in st["orders"].values()
                    )
                )
            }
            adjustments = a.get("option_adjustments", {})
            if linked - set(adjustments):
                raise ValueError("explicit adjusted option contract terms required")
            for sym in linked:
                adj = adjustments[sym]
                if not {"strike", "multiplier"} <= set(adj):
                    raise ValueError("adjusted strike and multiplier required")
                prev = st["instruments"][sym]["multiplier"]
                st["instruments"][sym] = instrument(
                    sym, {**st["instruments"][sym], **adj}
                )
                if sym in st["basis"]:
                    st["basis"][sym] *= prev / st["instruments"][sym]["multiplier"]
            step = quantity_step(st, i)
            full = n * r
            rounded = math.copysign(math.floor(abs(full) / step + 1e-9) * step, full)
            if n:
                st["positions"][s] = full
                st["basis"][s] /= r
                if abs(full - rounded) > EPS:
                    price = st["quotes"][s]["mark"]
                    book_position(st, s, rounded - full, price)
                    balance_change(
                        st,
                        (full - rounded) * price,
                        settlement_date(day),
                        "cash-in-lieu/" + key,
                    )
            for rec in st["orders"].values():
                if rec["status"] not in DONE and s in rec["remaining"]:
                    rem = rec["remaining"][s] * r
                    rec["remaining"][s] = math.copysign(
                        math.floor(abs(rem) / step + 1e-9) * step, rem
                    )
                    leg = next(l for l in rec["request"]["legs"] if l["symbol"] == s)
                    if leg.get("limit") is not None:
                        limits = rec.setdefault("limits", {})
                        limits[s] = limits.get(s, leg["limit"]) / r
            emit(
                st,
                "split",
                at,
                symbol=s,
                prior_quantity=n,
                new_quantity=rounded,
                ratio=r,
            )
        elif kind in ("exercise", "assignment"):
            count = a["quantity"]
            if (
                i["kind"] not in ("call", "put")
                or i["exercise_style"] != "american"
                or not finite(count)
                or count != int(count)
                or count <= 0
                or count > abs(n)
                or ((n > 0) != (kind == "exercise"))
            ):
                raise ValueError("invalid hypothetical exercise or assignment")
            _settle_contract(
                st, s, math.copysign(count, n), at, kind, st["quotes"][s]["spot"]
            )
        else:
            raise ValueError("unsupported corporate event")
        st["applied_actions"][key] = fingerprint(a)


def _costs(st, day):
    if not st["last_at"]:
        return
    prior = stamp(st["last_at"]).astimezone(NY).date()
    frac = (day - prior).days / 365
    if not frac:
        return
    m = st["metrics"]
    rate = st["rates"]
    collateral = m["short_collateral"]
    free = m["cash"] - collateral
    interest = max(0, min(free, m["spendable"])) * rate["cash_rate"] * frac
    financing = max(0, -free) * (rate["cash_rate"] + rate["debit_spread"]) * frac
    borrow = 0.0
    for s, n in st["positions"].items():
        if n < 0 and st["instruments"][s]["kind"] not in ("call", "put"):
            q = st["quotes"][s]
            if "borrow_rate" not in q:
                raise ValueError("missing prior short borrow rate")
            borrow += -n * q["mark"] * q["borrow_rate"] * frac
    st["cash_settled"] += interest - financing - borrow
    for k, v in (
        ("cash_interest", interest),
        ("financing", financing),
        ("borrow", borrow),
    ):
        st["totals"][k] += v


def advance(
    state, *, at, quotes, instruments=None, actions=None, rates=None, sessions=None
):
    at = stamp(at).isoformat()
    day, closing = regular(at, sessions)
    digest = fingerprint([at, quotes, instruments, actions, rates, sessions])
    if state["last_at"] and stamp(at) <= stamp(state["last_at"]):
        if at == state["last_at"] and digest == state["last_hash"]:
            return deepcopy(state)
        raise ValueError("out-of-order or conflicting execution tick")
    if state.get("last_event_at") and stamp(at) < stamp(state["last_event_at"]):
        raise ValueError("tick precedes a recorded instruction")
    st = deepcopy(state)
    _costs(st, day)
    if rates is not None:
        if set(rates) != {"cash_rate", "debit_spread"} or any(
            not finite(v) or v < 0 for v in rates.values()
        ):
            raise ValueError(
                "explicit valid cash rate and incremental debit spread required"
            )
        st["rates"] = dict(rates)
    for s in set(quotes) | set(instruments or {}):
        i = instrument(s, (instruments or {}).get(s) or st["instruments"].get(s))
        check_open_terms(st, s, i)
        st["instruments"][s] = i
    for s, q in quotes.items():
        validate_quote(s, q, st["instruments"][s], at)
        u = st["instruments"][s]["underlying"]
        underlying = quotes.get(u)
        if (
            u != s
            and underlying
            and stamp(underlying["asof"]) == stamp(q["asof"])
            and not math.isclose(q["spot"], underlying["mark"], rel_tol=1e-7)
        ):
            raise ValueError("quoted spot disagrees with simultaneous underlying mark")
        st["quotes"][s] = deepcopy(q)
    for s, n in st["positions"].items():
        if n and (s not in quotes or stamp(quotes[s]["asof"]) != stamp(at)):
            raise ValueError("fresh mark required for held position " + s)
        if (
            n < 0
            and st["instruments"][s]["kind"] not in ("call", "put")
            and not {"borrow_available", "borrow_rate"} <= quotes[s].keys()
        ):
            raise ValueError("short borrow coverage missing")
    _actions(st, actions or [], at, day)
    st["cash_settled"] += sum(
        item["amount"] for item in st["receivables"] if item["date"] <= day.isoformat()
    )
    st["receivables"] = [r for r in st["receivables"] if r["date"] > day.isoformat()]
    used = {}
    force_prior = bool(st["force_symbols"])
    forced_residual = set()
    if force_prior:
        groups = {}
        for s in st["force_symbols"]:
            i = st["instruments"][s]
            if st["positions"].get(s, 0):
                group = (
                    (i["underlying"], i["expiry"], i["kind"])
                    if i["kind"] in ("call", "put")
                    else (s,)
                )
                groups.setdefault(group, []).append(s)
        for symbols in groups.values():
            key = "@risk/" + at + "/" + symbols[0]
            req = dict(
                id=key,
                decision_id="@risk/" + str(st["last_at"]),
                opportunity_id="@risk_reduction/" + str(st["last_at"]),
                created_at=st["last_at"],
                eligible_at=at,
                expires_at=at,
                legs=[dict(symbol=s, quantity=-st["positions"][s]) for s in symbols],
                type="market",
                partial=True,
                tif="DAY",
            )
            rec = dict(
                request=req,
                status="accepted",
                reason="",
                remaining={l["symbol"]: l["quantity"] for l in req["legs"]},
            )
            st["orders"][key] = rec
            why = _fill(st, rec, at, day, used, forced=True)
            if why:
                rec.update(status="unfilled", reason=why)
            forced_residual.update(
                s for s in symbols if abs(st["positions"].get(s, 0)) > EPS
            )
    for key, rec in st["orders"].items():
        if key.startswith("@risk/") or rec["status"] in DONE:
            continue
        order = rec["request"]
        if force_prior:
            rec.update(status="canceled", reason="forced risk reduction takes priority")
        elif stamp(at) > stamp(order["expires_at"]) or (
            order["tif"] == "DAY"
            and day > stamp(order["eligible_at"]).astimezone(NY).date()
        ):
            rec.update(status="expired", reason="order lifetime elapsed")
        elif stamp(order["eligible_at"]) <= stamp(at):
            why = _fill(st, rec, at, day, used)
            if why:
                permanent = why in (
                    "gross exposure ceiling",
                    "uncovered option exposure",
                    "insufficient settled cash",
                    "insufficient initial margin",
                    "short locate or margin unavailable at fill",
                    "expired option",
                )
                rec.update(status="rejected" if permanent else "working", reason=why)
            if rec["status"] not in DONE and (
                stamp(at) >= stamp(order["expires_at"])
                or (order["tif"] == "DAY" and closing)
            ):
                rec.update(
                    status="unfilled" if why else "expired",
                    reason=why or "unfilled remainder expired",
                )
        if rec["status"] in DONE and rec["status"] != "filled":
            emit(st, rec["status"], at, order_id=key, reason=rec["reason"])
    if closing:
        for s, n in list(st["positions"].items()):
            i = st["instruments"][s]
            if (
                n
                and i["kind"] in ("call", "put")
                and date.fromisoformat(i["expiry"]) <= day
            ):
                _settle_contract(st, s, n, at, "expiry", st["quotes"][s]["spot"])
    st["last_at"] = at
    st["last_hash"] = digest
    m = metrics(st)
    st["default"] |= m["nav"] <= 0
    force = {s for s in forced_residual if st["positions"].get(s, 0)}
    if (
        m["maintenance_required"] > m["nav"] + EPS
        or st["default"]
        or (not st["margin"] and m["spendable"] < -EPS)
    ):
        force.update(s for s, n in st["positions"].items() if n)
    for s, n in st["positions"].items():
        if (
            n < 0
            and st["instruments"][s]["kind"] not in ("call", "put")
            and (
                not st["margin"]
                or -n > st["quotes"][s].get("borrow_available", 0) + EPS
            )
        ):
            force.add(s)
    st["force_symbols"] = sorted(force)
    if force:
        emit(
            st,
            "reduction_due",
            at,
            symbols=sorted(force),
            decision_id="@risk/" + at,
            opportunity_id="@risk_reduction/" + at,
        )
    st["metrics"] = metrics(st)
    st["high_water"] = st["metrics"]["high_water"]
    m = st["metrics"]
    t = st["totals"]
    bridge = (
        st["capital"]
        + t["realized_pnl"]
        + m["unrealized_pnl"]
        + t["dividends"]
        + t["cash_interest"]
        - t["financing"]
        - t["borrow"]
        - t["fees"]
    )
    if abs(bridge - m["nav"]) > 1e-7 * max(1, abs(m["nav"]), st["capital"]):
        raise ArithmeticError("NAV/P&L bridge failed")
    return st


def cancel(state, key, *, at):
    st = deepcopy(state)
    rec = st["orders"][key]
    if stamp(at) < stamp(rec["request"]["created_at"]) or (
        st["last_at"] and stamp(at) < stamp(st["last_at"])
    ):
        raise ValueError("retroactive cancellation")
    if rec["status"] not in DONE:
        if st.get("last_event_at") and stamp(at) < stamp(st["last_event_at"]):
            raise ValueError("out-of-order cancellation")
        st["last_event_at"] = stamp(at).isoformat()
        rec.update(status="canceled", reason="simulated client request")
        emit(st, "canceled", stamp(at).isoformat(), order_id=key)
    return st
