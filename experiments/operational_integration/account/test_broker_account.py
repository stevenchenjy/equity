import unittest
from .daily import daily_values, flow_free_periods
from .sync import cashbook, positions_now


def model():
    f = {
        "deal_id": "d",
        "order_id": "o",
        "event_at_utc": "2026-01-06T15:00:00+00:00",
        "status": "OK",
        "trd_side": "BUY",
        "qty": "1",
        "price": "50",
    }
    cash = [
        {
            "transaction_name": kind,
            "created_time": stamp,
            "cash_change": amount,
            "balance": bal,
        }
        for kind, stamp, amount, bal in [
            (
                "Bank Transfer Deposits",
                "01/05/2026 12:00:00",
                "100",
                "Balance: 100.00 USD",
            ),
            ("Stock Buy Execution", "01/06/2026 10:00:00", "-50", "Balance: 50 USD"),
            ("Stock Buy Fee", "01/06/2026 10:01:00", "-1", "Balance: 49 USD"),
        ]
    ]
    history = {
        "account_cash_logs": cash,
        "account_fills_history": [f],
        "account_orders_history": [{"order_id": "o", "currency": "USD"}],
    }
    return {
        "history": {k: [{"rows": v, "complete": True}] for k, v in history.items()},
        "funds": {
            "rows": {
                "currency": "USD",
                "cash": "49",
                "market_val": "50",
                "total_assets": "99",
            },
            "received_at": "2026-01-08T22:00:00+00:00",
        },
        "positions": {
            "rows": [{"currency": "USD", "position_side": "LONG", "market_val": "50"}],
            "received_at": "2026-01-08T22:00:01+00:00",
        },
        "order_fees": {"o": {"rows": {"currency": "USD", "total_fee": 1}}},
        "fee_coverage": {"complete": True},
    }


class PrivateReconstruction(unittest.TestCase):
    def test_cash_cashflow_and_fees_reconcile_and_clock_uncertainty_is_explicit(self):
        a = model()
        entries, fills, _ = cashbook(a)
        self.assertTrue(positions_now(a)["funds_position_identity"])
        marks = [
            {
                "date": f"2026-01-{d:02d}",
                "close_at_et": f"2026-01-{d:02d}T16:00:00-05:00",
                "long_value": p,
                "short_liability": 0,
                "positions_market_value": p,
                "gross_declared_distribution_receivable": 1 if d == 8 else 0,
            }
            for d, p in [(5, 0), (6, 50), (7, 50), (8, 52)]
        ]
        daily = daily_values(marks, entries, fills, a["order_fees"])
        self.assertFalse(daily[0]["clock_supported"])
        self.assertTrue(all(x["clock_supported"] for x in daily[1:]))
        actual = flow_free_periods(daily, entries, {d["date"]: 0 for d in marks})
        self.assertEqual(len(actual), 1)
        self.assertAlmostEqual(actual[0]["twr"], 102 / 99 - 1)
        self.assertAlmostEqual(actual[0]["cash_basis_return"], 101 / 99 - 1)
        self.assertEqual(actual[0]["mwr_period"], actual[0]["twr"])
        a["order_fees"]["o"]["rows"]["total_fee"] = 0
        with self.assertRaisesRegex(ValueError, "postings"):
            cashbook(a)

    def test_pending_asset_explains_nav_without_incrementing_cash(self):
        a = model()
        funds = a["funds"]["rows"]
        funds.update(total_assets="99.25", pending_asset="0.25")
        view = positions_now(a)
        self.assertTrue(view["funds_position_identity"])
        self.assertEqual(view["assets_in_transit"], 0.25)
        self.assertEqual(view["cash"], 49)
        self.assertEqual(cashbook(a)[0][-1]["balance"], 49)
        funds["total_assets"] = "99.30"
        self.assertFalse(positions_now(a)["funds_position_identity"])

    def test_currency_missing_history_and_terminal_cash_fail_closed(self):
        a = model()
        a["history"]["account_fills_history"][0]["complete"] = False
        with self.assertRaisesRegex(ValueError, "incomplete"):
            cashbook(a)
        a = model()
        a["funds"]["rows"]["cash"] = 40
        with self.assertRaisesRegex(ValueError, "terminal"):
            cashbook(a)
        a = model()
        a["history"]["account_cash_logs"][0]["rows"][0]["balance"] = "100"
        with self.assertRaisesRegex(ValueError, "denomination"):
            cashbook(a)
