import hashlib
import json
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path

from experiments.phase_vi.execution.adapters import BrokerResearchInterface

from .adapter import MoomooResearchView, Reader, canonical, venue_books
from .collect import (
    health,
    preserve_vintage,
    private_directory,
    save_health,
    write_private,
)
from .marks import ACTIONS, spy_returns, us_account
from .test_adapter import Stub, reply
from .transport import BrokerError


class PublicTape:
    def read(self, tool, args):
        if tool.startswith("quote_corporate_actions"):
            key = ACTIONS[tool][0]
            inputs = {
                "dividend_list": [
                    {
                        "ex_date": "2026/12/02",
                        "dividend_payable_date": "2026/12/23",
                        "currency": "USD",
                        "dividend_per_share": "0.50",
                    }
                ],
                "split_list": [],
                "rehabs": [{"ex_div_date": "2026-12-02", "action_types": ["DIVIDEND"]}],
            }
            data = {key: inputs[key]}
        else:
            prices = {"2026-11-30": 100, "2026-12-01": 105, "2026-12-02": 104.5}
            ks = []
            for d, px in prices.items():
                if args["start"] <= d <= args["end"]:
                    ks.append(
                        {k: px for k in ["open", "close", "high", "low"]}
                        | {
                            "time_key": int(
                                datetime.fromisoformat(
                                    d + "T05:00:00+00:00"
                                ).timestamp()
                                * 1000
                            ),
                            "date": int(d.replace("-", "")),
                        }
                    )
            data = {"kline_list": ks}
        return {
            "data": data,
            "payload_sha256": hashlib.sha256(canonical(data)).hexdigest(),
        }


class Reconciliation(unittest.TestCase):
    def test_nominal_marks_open_units_and_after_close(self):
        def f(at, n):
            return {
                "status": "OK",
                "trd_side": "BUY",
                "qty": str(n),
                "code": "US.DUMMY",
                "event_at_utc": at,
            }

        account = {
            "account": {"acc_id": "1234"},
            "positions": {
                "rows": [
                    {
                        "position_side": "LONG",
                        "currency": "USD",
                        "code": "US.DUMMY",
                        "qty": 4,
                    }
                ]
            },
            "history": {
                "account_cash_logs": [
                    {
                        "complete": True,
                        "rows": [{"created_time": "11/30/2026 13:00:00"}],
                    }
                ],
                "account_fills_history": [
                    {
                        "complete": True,
                        "rows": [
                            f("2026-12-01T16:50:00+00:00", 2),
                            f("2026-12-02T15:50:00+00:00", 1),
                            f("2026-12-02T22:50:00+00:00", 1),
                        ],
                    }
                ],
            },
        }
        m = us_account(PublicTape(), account, date(2026, 12, 2))
        self.assertTrue(m["complete_position_values"])
        self.assertTrue(m["ending_share_counts_reconcile"])
        self.assertTrue(m["fills_after_last_mark"])
        self.assertEqual(
            [r["positions_market_value"] for r in m["daily"]], ["0", "210", "313.5"]
        )
        self.assertEqual(
            m["daily"][-1]["gross_declared_distribution_receivable"], "1.00"
        )
        self.assertEqual(
            m["declared_distribution_entitlements"][0]["payable_date"], "2026-12-23"
        )
        b = spy_returns(PublicTape(), [date(2026, 12, 1), date(2026, 12, 2)])
        self.assertTrue(b["complete"])
        self.assertEqual(float(b["daily_returns"]["2026-12-02"]), 0)
        account["positions"]["rows"][0]["qty"] = 5
        self.assertFalse(
            us_account(PublicTape(), account, date(2026, 12, 2))[
                "complete_position_values"
            ]
        )

    def test_entitled_venue_only_with_valid_clocks_and_payload(self):
        ts = "2026-12-02T19:00:01+00:00"
        mark = int(datetime.fromisoformat(ts).timestamp() * 1000) - 3000
        row = {
            "exchange": "NASDAQ",
            "exchange_data_time_ms": mark,
            "order_volume_precision": 1,
            "bid_flag": 1,
            "ask_flag": 1,
            "ask_list": [{"price": 11, "volume": 20}],
            "bid_list": [{"price": 10, "volume": 30}],
        }
        reader = Reader(
            Stub([reply({"ret_code": 0, "data": [{"code": "US.X", "books": [row]}]})]),
            clock_now=lambda: ts,
        )
        rec = reader.read("quote_order_book", {"code": "US.X", "num": 1})
        actual = venue_books(rec, "US.X", decision_at=ts, max_age_seconds=5)[0]
        self.assertEqual(actual["provenance"], "fixture")
        self.assertEqual(actual["ask_size"], 2)
        self.assertFalse(actual["consolidated_nbbo_verified"])
        with self.assertRaisesRegex(BrokerError, "stale"):
            venue_books(rec, "US.X", decision_at=ts, max_age_seconds=1)
        with self.assertRaisesRegex(BrokerError, "late"):
            venue_books(rec, "US.X", decision_at="2026-12-02T18:59:59+00:00")
        rec["data"][0]["books"][0]["ask_list"][0]["price"] = 12
        with self.assertRaisesRegex(BrokerError, "unbound"):
            venue_books(rec, "US.X", decision_at=ts)

    def test_private_snapshots_and_immutable_versions(self):
        with tempfile.TemporaryDirectory() as folder:
            path = private_directory(Path(folder).resolve())
            write_private(path, "accounts.json", {"private": "x"})
            raw = (path / "accounts.json").read_bytes()
            d = preserve_vintage(path, raw)
            self.assertEqual(preserve_vintage(path, raw), d)
            self.assertEqual((path / "accounts.json").stat().st_mode & 0o777, 0o600)
            self.assertEqual(
                (path / "vintages" / (d + ".json")).stat().st_mode & 0o777, 0o400
            )
            a = health("authenticated", {"quote_order_book": "verified_read"})
            save_health(path, a)
            save_health(path, health("unverified", {"quote_order_book": "unverified"}))
            h = json.loads((path / "health.json").read_bytes())
            self.assertEqual(h["auth_status"], "unverified")
            self.assertEqual(
                h["last_verified_read_at"]["quote_order_book"], a["recorded_at"]
            )
            self.assertNotIn("private", h)
            (path / "unsafe.json").symlink_to(path / "accounts.json")
            self.assertRaises(ValueError, write_private, path, "unsafe.json", {})
            path.chmod(0o755)
            self.assertRaises(ValueError, private_directory, path)

    def test_read_only_inherited_contract_and_typed_missing_terms(self):
        account = {
            "account": {"acc_id": "x"},
            "funds": {"rows": {"currency": "USD", "power": "100"}},
            "positions": {"rows": []},
            "history": {"account_orders_history": [], "account_fills_history": []},
        }
        view = MoomooResearchView(account, {}, account_id="x")
        self.assertIsInstance(view, BrokerResearchInterface)
        self.assertFalse(view.short_availability("US.X")["locate_confirmed"])
        self.assertEqual(
            view.eligibility("US.X")["fractional_eligibility"], "unverified"
        )
        self.assertEqual(view.preview_order({})["status"], "unavailable")
        self.assertEqual(view.buying_power()["power"], "100")
        self.assertRaises(BrokerError, MoomooResearchView, account, {}, account_id="y")
