"""Research-only data, eligibility, preview and reconciliation. No broker transport."""

from copy import deepcopy
from typing import Protocol, runtime_checkable

from .calendar_clock import NY, stamp
from .simulator import _fill, advance, cancel, metrics, submit


@runtime_checkable
class BrokerResearchInterface(Protocol):
    def market_data(self, symbol): ...
    def balances(self): ...
    def positions(self): ...
    def buying_power(self): ...
    def eligibility(self, symbol): ...
    def option_chain(self, underlying): ...
    def short_availability(self, symbol): ...
    def margin_requirements(self, symbol): ...
    def preview_order(self, order): ...
    def order_status(self, order_id): ...
    def reconcile(self, records): ...


class ResearchView:
    def market_data(self, symbol):
        return deepcopy(self.state["quotes"].get(symbol))

    def balances(self):
        m = metrics(self.state)
        return {
            k: m[k]
            for k in (
                "nav",
                "cash",
                "settled",
                "unsettled",
                "spendable",
                "short_collateral",
            )
        }

    def positions(self):
        return {s: n for s, n in self.state["positions"].items() if n}

    def buying_power(self):
        m = metrics(self.state)
        return dict(
            modeled_stock_usd=m["buying_power_stock"],
            spendable_usd=m["spendable"],
            max_leverage=self.state["max_leverage"],
            actual_broker_eligibility="unknown",
        )

    def eligibility(self, symbol):
        i = self.state["instruments"].get(symbol)
        return dict(
            in_model=i is not None,
            fractional=bool(i and i["step"] < 1 and self.state["fractional"]),
            evidence="supplied research configuration",
            actual_broker_eligibility="unknown",
        )

    def option_chain(self, underlying):
        return [
            dict(contract=deepcopy(i), quote=self.market_data(s))
            for s, i in sorted(self.state["instruments"].items())
            if i["underlying"] == underlying and i["kind"] in ("put", "call")
        ]

    def short_availability(self, symbol):
        q = self.state["quotes"].get(symbol, {})
        return dict(
            locate_units=q.get("borrow_available"),
            annual_fee=q.get("borrow_rate"),
            asof=q.get("asof"),
            source=q.get("source"),
            live_verified=False,
        )

    def margin_requirements(self, symbol):
        i = self.state["instruments"].get(symbol)
        return dict(
            initial=(i["initial"] if self.state["margin"] else 1.0) if i else None,
            maintenance=(i["maintenance"] if self.state["margin"] else 0.0)
            if i
            else None,
            actual_broker_eligibility="unknown",
        )

    def preview_order(self, order):
        candidate = submit(self.state, order)
        rec = candidate["orders"][order["id"]]
        result = dict(
            order_id=order["id"],
            decision_id=order.get("decision_id"),
            status=rec["status"],
            reason=rec["reason"],
            basis="Nonbinding simulation at last supplied book",
            quote_time=self.state["last_at"],
            estimated_fee=None,
        )
        if rec["status"] != "accepted" or not self.state["last_at"]:
            return result
        at = self.state["last_at"]
        before = len(candidate["fills"])
        why = _fill(candidate, rec, at, stamp(at).astimezone(NY).date(), {})
        if why:
            result.update(status="unavailable_at_preview", reason=why)
        else:
            fills = candidate["fills"][before:]
            result.update(
                status="modeled",
                estimated_fee=sum(f["fee"] for f in fills),
                filled_units_at_snapshot={f["symbol"]: f["quantity"] for f in fills},
                projected_initial_margin=metrics(candidate)["initial_required"],
            )
        return result

    def order_status(self, order_id):
        r = self.state["orders"].get(order_id)
        return deepcopy(r) if r else None

    def reconcile(self, records):
        actual = {r["id"]: r for r in self.state["fills"]}
        seen = set()
        discrepancies = []
        for r in records:
            k = r.get("id")
            if k in seen or k not in actual:
                discrepancies.append(
                    {"id": k, "reason": "duplicate or unknown supplied fill"}
                )
            else:
                if any(
                    actual[k].get(field) != r.get(field)
                    for field in (
                        "order_id",
                        "decision_id",
                        "opportunity_id",
                        "symbol",
                        "quantity",
                        "price",
                        "fee",
                        "at",
                    )
                ):
                    discrepancies.append(
                        {"id": k, "reason": "immutable fill fields differ"}
                    )
            seen.add(k)
        discrepancies.extend(
            {"id": k, "reason": "missing supplied fill"}
            for k in sorted(actual.keys() - seen)
        )
        return dict(
            verified=not discrepancies,
            count=len(actual),
            discrepancies=discrepancies,
            evidence="simulation only",
        )


class MockAdapter(ResearchView):
    """Immutable fixture for contract verification and consumer development."""

    def __init__(self, fixture):
        self.state = deepcopy(fixture)


class SimulationAdapter(ResearchView):
    """Mutable convenience façade around the pure, replayable state transition."""

    def __init__(self, state):
        self.state = deepcopy(state)

    def simulate_order(self, order):
        self.state = submit(self.state, order)
        return self.order_status(order["id"])

    def simulate_tick(self, **observation):
        self.state = advance(self.state, **observation)
        return deepcopy(self.state["metrics"])

    def cancel_simulated(self, order_id, at):
        self.state = cancel(self.state, order_id, at=at)
        return self.order_status(order_id)
