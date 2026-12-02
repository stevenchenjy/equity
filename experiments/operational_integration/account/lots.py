"""Cash P&L for completely closed holdings from exact fills and broker order fees."""

from collections import defaultdict
from datetime import datetime
from decimal import Decimal


def realized_cycles(fills, orders, fees):
    """Report only zero-to-zero long runs. A partial sale stays inside its open run."""
    quantities = defaultdict(Decimal)
    for f in fills:
        quantities[f["order_id"]] += Decimal(f["qty"])
    holdings = defaultdict(Decimal)
    net = defaultdict(Decimal)
    fee_total = defaultdict(Decimal)
    started = {}
    closed = []
    for f in sorted(
        fills, key=lambda x: (datetime.fromisoformat(x["event_at_utc"]), x["deal_id"])
    ):
        key, order = f["code"], f["order_id"]
        if orders[order]["currency"] != "USD":
            raise ValueError("non-USD trade")
        q = Decimal(f["qty"])
        p = Decimal(f["price"])
        if q <= 0 or p <= 0:
            raise ValueError("invalid fill price or quantity")
        fee = Decimal(str(fees[order]["rows"]["total_fee"])) * q / quantities[order]
        if not holdings[key]:
            started[key] = f["event_at_utc"]
        sign = {"BUY": 1, "SELL": -1}[f["trd_side"]]
        holdings[key] += sign * q
        if holdings[key] < 0:
            raise ValueError("opening inventory or short cost basis is unresolved")
        net[key] -= sign * q * p + fee
        fee_total[key] += fee
        if not holdings[key]:
            closed.append(
                {
                    "code": key,
                    "opened_at": started.pop(key),
                    "closed_at": f["event_at_utc"],
                    "net_execution_pnl": float(net.pop(key)),
                    "fees": float(fee_total.pop(key)),
                    "method": "flat to flat, including broker fees, excluding separate coupons and distributions",
                }
            )
    return closed
