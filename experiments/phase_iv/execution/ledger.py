"""Offline multi-instrument research ledger. The mock has no transport or credentials."""

from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from math import isfinite


@dataclass(frozen=True)
class Instrument:
    symbol: str
    underlying: str
    kind: str = "stock"
    multiplier: int = 1
    strike: float = 0
    expiry: date | None = None
    fractions: bool = True
    initial: float = 0.5
    maintenance: float = 0.3

    @property
    def option(self):
        return self.kind in ("call", "put")


@dataclass(frozen=True)
class Quote:
    asof: date
    mark: float
    bid: float
    ask: float
    depth: float
    spot: float
    delta: float
    locate: float = 0
    gamma: float = 0
    vega: float = 0
    theta: float = 0


@dataclass(frozen=True)
class Leg:
    symbol: str
    qty: float
    limit: float | None = None


@dataclass(frozen=True)
class Order:
    key: str
    decision: date
    legs: tuple
    session: str = "regular"
    order_type: str = "market"


class MockBroker:
    """Advance one supplied exchange session at a time. An order group fills atomically."""

    def __init__(
        self,
        instruments,
        calendar,
        starting_cash,
        *,
        margin=False,
        fractional=True,
        rate=0.04,
        debit_spread=0.03,
        loan_rate=0.02,
    ):
        self.instruments = {i.symbol: i for i in instruments}
        self.calendar = tuple(calendar)
        if (
            len(self.instruments) != len(instruments)
            or len(self.calendar) < 2
            or tuple(sorted(set(self.calendar))) != self.calendar
            or not isfinite(starting_cash)
            or starting_cash <= 0
        ):
            raise ValueError("invalid account, instrument universe or calendar")
        for i in instruments:
            if (
                i.kind not in ("stock", "fund", "put", "call")
                or not 0 < i.maintenance <= i.initial <= 1
            ):
                raise ValueError("invalid instrument or margin schedule")
            if i.multiplier < 1 or (i.option and (not i.expiry or i.strike <= 0)):
                raise ValueError("invalid contract terms")
        if any(not isfinite(v) or v < 0 for v in (rate, debit_spread, loan_rate)):
            raise ValueError("invalid funding assumption")
        self.margin, self.fractional = margin, fractional
        self.rate, self.debit_spread, self.loan_rate = rate, debit_spread, loan_rate
        self.settled = float(starting_cash)
        self.pending_cash = []
        self.positions = {s: 0.0 for s in self.instruments}
        self.requests, self.pending, self.events, self.daily = {}, [], [], []
        self.index = -1
        self.quotes = {}
        self.breach = False
        self.default = False
        self.used = defaultdict(float)
        self.totals = {
            k: 0.0
            for k in (
                "cash_interest",
                "financing",
                "borrow",
                "fees",
                "spread_cost",
                "turnover_notional",
            )
        }

    @property
    def day(self):
        return self.calendar[self.index] if self.index >= 0 else None

    def cash(self):
        return self.settled + sum(value for _, value in self.pending_cash)

    def spendable(self):
        return self.settled + sum(min(0.0, value) for _, value in self.pending_cash)

    def log(self, key, state, reason="", **details):
        self.events.append(
            dict(date=self.day, order=key, state=state, reason=reason, **details)
        )

    def submit(self, order):
        if order.key in self.requests:
            if self.requests[order.key] != order:
                raise ValueError("idempotency key conflict")
            return
        self.requests[order.key] = order
        reason = ""
        if self.day != order.decision or self.index + 1 >= len(self.calendar):
            reason = "invalid decision session"
        elif self.default or self.breach:
            reason = "margin restriction"
        elif order.key.startswith("@") or not order.key or not order.legs:
            reason = "invalid order"
        elif order.session != "regular" or order.order_type not in ("market", "limit"):
            reason = "unsupported session or type"
        elif len({x.symbol for x in order.legs}) != len(order.legs):
            reason = "duplicate leg"
        else:
            for x in order.legs:
                if x.symbol not in self.instruments or not isfinite(x.qty) or not x.qty:
                    reason = "invalid quantity or instrument"
                    break
                inst = self.instruments[x.symbol]
                if (
                    inst.option or not self.fractional or not inst.fractions
                ) and not float(x.qty).is_integer():
                    reason = "fractional restriction"
                    break
                if (order.order_type == "limit") != (x.limit is not None) or (
                    x.limit is not None and (not isfinite(x.limit) or x.limit <= 0)
                ):
                    reason = "invalid limit"
                    break
        if reason:
            self.log(order.key, "rejected", reason)
        else:
            self.pending.append(order)
            self.log(
                order.key,
                "accepted",
                decision=order.decision,
                eligible=self.calendar[self.index + 1],
            )

    def cancel(self, key):
        for order in self.pending:
            if order.key == key:
                self.pending.remove(order)
                self.log(key, "canceled", "client cancellation before eligible close")
                return True
        return False

    def metrics(self, positions=None, cash=None):
        positions = self.positions if positions is None else positions
        cash = self.cash() if cash is None else cash
        value = gross = short = initial = maintenance = opt_net = delta_gross = (
            gamma
        ) = vega = theta = 0.0
        risk = defaultdict(float)
        max_position = 0.0
        for s, n in positions.items():
            if not n:
                continue
            i, q = self.instruments[s], self.quotes[s]
            market_value = n * i.multiplier * q.mark
            value += market_value
            gross += abs(market_value)
            max_position = max(max_position, abs(market_value))
            dollar_delta = n * i.multiplier * q.delta * q.spot
            delta_gross += abs(dollar_delta)
            risk[i.underlying] += dollar_delta
            if i.option:
                opt_net += market_value
                gamma += n * i.multiplier * q.gamma
                vega += n * i.multiplier * q.vega
                theta += n * i.multiplier * q.theta
            else:
                short += max(-market_value, 0)
                initial += (i.initial if self.margin else 1.0) * abs(market_value)
                maintenance += (i.maintenance if self.margin else 0.0) * abs(
                    market_value
                )
        # Only long options or debit verticals sharing expiry/style are admitted.
        # Their net premium is paid; this isolated sleeve contributes no loan value.
        initial += max(0, opt_net)
        if self.margin:
            maintenance += max(0, opt_net)
        nav = cash + value
        ratio = 1 / nav if nav > 0 else float("nan")
        buying = (
            max(0.0, (nav - initial) / 0.5)
            if self.margin and nav >= 2000
            else max(0.0, self.spendable())
        )
        return dict(
            nav=nav,
            cash=cash,
            settled=self.settled,
            unsettled=cash - self.settled,
            spendable=self.spendable(),
            short_collateral=short,
            gross_value=gross,
            net_value=value,
            gross_exposure=gross * ratio,
            net_exposure=value * ratio,
            gross_leg_delta=delta_gross * ratio,
            net_delta=sum(risk.values()) * ratio,
            effective_leverage=sum(abs(v) for v in risk.values()) * ratio,
            largest_underlying_delta=max((abs(v) for v in risk.values()), default=0)
            * ratio,
            largest_position_weight=max_position * ratio,
            gamma=gamma,
            vega=vega,
            theta=theta,
            initial_required=initial,
            maintenance_required=maintenance,
            margin_utilization=maintenance * ratio,
            buying_power_stock=buying,
        )

    def coverage(self, pos):
        groups = defaultdict(list)
        for s, n in pos.items():
            i = self.instruments[s]
            if n and i.option:
                groups[i.underlying, i.expiry, i.kind, i.multiplier].append(
                    (i.strike, n)
                )
        for (_, _, kind, _), group in groups.items():
            cover = 0
            # A debit call vertical owns the lower strike; a debit put vertical owns the higher.
            for _, n in sorted(group, reverse=(kind == "put")):
                cover += n
                if cover < -1e-9:
                    return False
        return True

    def execute(self, order, forced=False):
        pos = self.positions.copy()
        cash_change = 0.0
        settlements = defaultdict(float)
        batch = []
        for leg in order.legs:
            symbol, n = leg.symbol, leg.qty
            i, q = self.instruments[symbol], self.quotes.get(symbol)
            reason = ""
            if q is None or q.asof != self.day:
                reason = "stale or missing quote"
            elif i.option and self.day >= i.expiry:
                reason = "expired option"
            elif q.depth - self.used[symbol, n > 0] < abs(n) - 1e-9:
                reason = "insufficient displayed size"
            else:
                px = q.ask if n > 0 else q.bid
                if leg.limit is not None and (
                    (n > 0 and px > leg.limit) or (n < 0 and px < leg.limit)
                ):
                    reason = "limit not marketable"
                new = pos[symbol] + n
                if not i.option and new < min(pos[symbol], 0) - 1e-9:
                    if (
                        not self.margin
                        or self.metrics()["nav"] < 2000
                        or -new > q.locate + 1e-9
                    ):
                        reason = "short unavailable"
            if reason:
                self.log(
                    order.key,
                    "deferred" if forced else "rejected",
                    reason,
                    symbol=symbol,
                )
                return False
            commission = (
                abs(n) if i.option else max(0.01, abs(n) * px * i.multiplier * 0.0001)
            )
            cash_leg = -n * px * i.multiplier - commission
            cash_change += cash_leg
            # Eligible same-expiry debit spreads settle at their combined premium.
            group = (
                (i.underlying, i.kind, i.expiry, i.multiplier)
                if i.option
                else (symbol,)
            )
            settlements[group] += cash_leg
            batch.append((i, q, n, px, commission))
            pos[symbol] += n
            if abs(pos[symbol]) < 1e-10:
                pos[symbol] = 0.0
        trial = self.metrics(pos, self.cash() + cash_change)
        if not forced:
            reason = ""
            if not self.coverage(pos):
                reason = "uncovered option"
            elif (not self.margin or trial["nav"] < 2000) and self.spendable() + sum(
                min(0.0, v) for v in settlements.values()
            ) < -1e-8:
                reason = "insufficient settled cash"
            elif self.margin and trial["initial_required"] > trial["nav"] + 1e-8:
                reason = "insufficient initial margin"
            if reason:
                self.log(order.key, "rejected", reason)
                return False
        self.positions = pos
        self.pending_cash.extend((self.index + 1, v) for v in settlements.values())
        for i, q, n, px, commission in batch:
            self.used[i.symbol, n > 0] += abs(n)
            spread = n * (px - q.mark) * i.multiplier
            notional = abs(n) * px * i.multiplier
            self.totals["fees"] += commission
            self.totals["spread_cost"] += spread
            self.totals["turnover_notional"] += notional
            self.log(
                order.key,
                "liquidated" if forced else "filled",
                symbol=i.symbol,
                qty=n,
                price=px,
                mark=q.mark,
                fee=commission,
                spread_cost=spread,
                notional=notional,
                decision=order.decision,
            )
        return True

    def advance(self, day, quotes):
        if self.index + 1 >= len(self.calendar) or self.calendar[self.index + 1] != day:
            raise ValueError("expected next supplied exchange session")
        for s, q in quotes.items():
            if (
                q.asof > day
                or s not in self.instruments
                or any(
                    not isfinite(v)
                    for v in (
                        q.mark,
                        q.bid,
                        q.ask,
                        q.depth,
                        q.spot,
                        q.delta,
                        q.locate,
                        q.gamma,
                        q.vega,
                        q.theta,
                    )
                )
            ):
                raise ValueError("invalid quote")
            if (
                not 0 <= q.bid <= q.mark + 1e-12
                or q.mark > q.ask + 1e-12
                or min(q.depth, q.spot, q.locate) < 0
            ):
                raise ValueError("invalid book or mark")
        for s, n in self.positions.items():
            if n and (s not in quotes or quotes[s].asof != day):
                raise ValueError("fresh mark required for held position")
        prior = self.metrics()
        prev = self.day
        self.index += 1
        if prev:
            fraction = (day - prev).days / 365
            free = prior["cash"] - prior["short_collateral"]
            interest = max(0, free) * self.rate * fraction
            financing = max(0, -free) * (self.rate + self.debit_spread) * fraction
            borrow = prior["short_collateral"] * self.loan_rate * fraction
            self.settled += interest - financing - borrow
            self.totals["cash_interest"] += interest
            self.totals["financing"] += financing
            self.totals["borrow"] += borrow
        self.settled += sum(v for t, v in self.pending_cash if t <= self.index)
        self.pending_cash = [(t, v) for t, v in self.pending_cash if t > self.index]
        self.quotes = quotes
        self.used.clear()
        for s, n in tuple(self.positions.items()):
            inst = self.instruments[s]
            if n and inst.option and day >= inst.expiry:
                spot = quotes[s].spot
                payoff = (
                    max(0, spot - inst.strike)
                    if inst.kind == "call"
                    else max(0, inst.strike - spot)
                )
                self.pending_cash.append((self.index + 1, n * inst.multiplier * payoff))
                self.positions[s] = 0.0
                self.log("@expiry", "settled at expiry", symbol=s, qty=n, price=payoff)
        if self.breach:
            legs = tuple(Leg(s, -n) for s, n in self.positions.items() if n)
            if legs:
                self.execute(Order("@liquidation", prev, legs), forced=True)
            for o in self.pending:
                self.log(o.key, "canceled", "liquidation priority")
        else:
            for o in self.pending:
                self.execute(o)
        self.pending = []
        now = self.metrics()
        self.default |= now["nav"] <= 0
        recalled = any(
            n < 0 and not self.instruments[s].option and -n > quotes[s].locate + 1e-9
            for s, n in self.positions.items()
        )
        pending_reduction = bool(
            any(self.positions.values())
            and (
                now["maintenance_required"] > now["nav"] + 1e-8
                or recalled
                or self.default
            )
        )
        # Once an earlier forced group is due it remains due until all its legs can close.
        self.breach = pending_reduction or (
            self.breach and any(self.positions.values())
        )
        if self.breach or self.default:
            now["buying_power_stock"] = 0.0
        now.update(
            date=day, margin_call=self.breach, insolvent=self.default, **self.totals
        )
        self.daily.append(now)
        return now
