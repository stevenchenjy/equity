from datetime import datetime, UTC
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import unittest
from . import broker, broker_auth, broker_market, execution
from .test_execution import decision


class Clock(datetime):
    @classmethod
    def now(cls, tz=None):
        return datetime(2026, 12, 3, 16, tzinfo=UTC).astimezone(tz)


class Exchange:
    """Only the wire, clock and external issuer/fee publications are fixtures."""

    def __init__(self):
        self.order = None
        self.order_key = "SyntheticOrdA12"
        self.fills = []
        self.sends = 0
        self.cancellations = []
        self.cash_qty = 10
        self.lost = False
        self.confirm = False
        self.bad_page = False
        self.cash = 200
        self.bid = 39.9
        self.ask = 40
        self.fees_ready = True

    def request(self, path, method="GET", payload=None, query=None, token=None):
        at = Clock.now(UTC)
        stamp = at.timestamp()
        ok = lambda d: dict(s="ok", d=d)
        page = lambda key, rows: ok(
            {key: rows, "completed": not self.bad_page, "page_flag": ""}
        )
        quote = lambda d: dict(ret_code=0, data=d)
        if path.endswith("authorized_trd_accs"):
            return ok(
                dict(
                    accounts=[
                        dict(
                            account_id="123", security_firm="FUTUINC", enable_market=[2]
                        )
                    ]
                )
            )
        if path.endswith("/funds"):
            return ok(
                dict(
                    currency="USD",
                    total_assets="8000",
                    us_net_cash_power=self.cash,
                    us_cash=self.cash,
                    us_avl_withdrawal_cash=self.cash,
                )
            )
        if path.endswith("/positions"):
            return ok(
                [dict(code="US.EXM", position_side="LONG", qty=str(len(self.fills)))]
                if self.fills
                else []
            )
        if path.endswith("/orders") and method == "POST":
            self.sends += 1
            self.order = dict(
                order_id=self.order_key,
                code=payload["code"],
                side=payload["side"],
                price=payload["price"],
                qty=payload["qty"],
                dealt_qty="0",
                remark=payload["remark"],
                order_status="SUBMITTED",
            )
            if self.lost:
                raise TimeoutError()
            return (
                ok(dict(need_order_confirm=True))
                if self.confirm
                else ok(dict(order_id=self.order_key))
            )
        if (
            path.endswith("/orders/" + self.order_key)
            and method == "DELETE"
            and self.order
        ):
            self.cancellations.append(dict(payload))
            self.order.update(order_status="CANCELLED_ALL")
            return ok({"order_id": "222"})
        if path.endswith(("/orders_history", "/orders")):
            return page("orders", [self.order] if self.order else [])
        if path.endswith(("/order_fills", "/fills_history")):
            return page("order_fills", self.fills)
        if path.endswith("/fees"):
            if not self.fees_ready:
                return {"s": "error"}
            return ok(dict(order_id=self.order_key, currency="USD", total_fee=".38"))
        if path.endswith("/acctradinginfo"):
            return ok(dict(max_cash_buy=str(self.cash_qty), max_position_sell=2))
        if path.endswith("/stock-basicinfo"):
            return quote(
                dict(
                    basic_list=[
                        dict(
                            code="US.EXM",
                            stock_type="STOCK",
                            state="NORMAL",
                            suspension=False,
                        )
                    ]
                )
            )
        if path.endswith("/market-state"):
            return quote(
                dict(
                    market_state_list=[
                        dict(
                            code="US.EXM",
                            market_state="MORNING",
                            time_date=20261203,
                            trade_section=[
                                dict(
                                    begin_timestamp=int(stamp) - 10,
                                    end_timestamp=int(stamp) + 1000,
                                    trade_section_type=12,
                                )
                            ],
                        )
                    ]
                )
            )
        if path.endswith("/order-book"):
            b = dict(
                exchange="US",
                exchange_data_time_ms=int(stamp * 1000),
                order_volume_precision=0,
                bid_flag=1,
                ask_flag=1,
                bid_list=[dict(price=self.bid, volume=30)],
                ask_list=[dict(price=self.ask, volume=40)],
            )
            return quote([dict(code="US.EXM", books=[b])])
        raise AssertionError("unexpected endpoint " + path)


class PilotRESTTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.exchange = Exchange()
        self.b = broker.Broker(self.home)
        r = {
            "access_token": "synthetic",
            "scope": "trade:read quote:read trade:write accid:123",
            "created": Clock.now(UTC).timestamp() - 100,
        }
        for p in (
            patch.object(broker, "datetime", Clock),
            patch.object(broker_auth, "credential", return_value=r),
            patch.object(broker_auth, "request", side_effect=self.exchange.request),
            patch.object(broker_market, "verify_fee_schedules", return_value=True),
            patch.object(
                broker_market,
                "exchange_list",
                return_value={
                    "EXM": {
                        "Nasdaq Traded": "Y",
                        "Test Issue": "N",
                        "ETF": "N",
                        "Security Name": "Example Inc. Common Stock",
                    }
                },
            ),
        ):
            p.start()
            self.addCleanup(p.stop)

    def run_cycle(self, intent):
        return execution.cycle(
            self.home, self.b, intent, ["A-only"], (), lambda: Clock.now(UTC)
        )

    def test_raw_rest_to_journal_and_final_fill_reconciliation(self):
        d = decision(Clock.now(UTC))
        r = self.run_cycle(d)
        self.assertEqual(
            r["last_check"]["status"], "broker_acknowledged", r["last_check"]
        )
        self.exchange.order.update(order_status="FILLED_ALL", dealt_qty="2")
        for i in range(2):
            self.exchange.fills.append(
                dict(
                    order_id=self.exchange.order_key,
                    deal_id=str(i + 5),
                    code="US.EXM",
                    qty="1",
                    price="39.99",
                    trd_side="BUY",
                    create_time=int(Clock.now(UTC).timestamp() * 1e6),
                )
            )
        r = self.run_cycle(d)
        self.assertEqual(self.exchange.sends, 1)
        self.assertEqual(len(r["fills"]), 2)
        self.assertEqual(
            r["positions"], [dict(strategy="A-only", symbol="EXM", quantity="2")]
        )
        self.assertEqual(
            sum(broker.amount(x["fee_usd"]) for x in r["fills"]), broker.D(".38")
        )
        self.assertEqual(
            r["last_check"]["status"], "original_order_filled", r["last_check"]
        )

    def test_accelerated_cash_order_reaches_provider_and_reconciles_its_own_fees(self):
        self.exchange.bid, self.exchange.ask = 9.97, 9.98
        now = Clock.now(UTC)
        intent = decision(
            now, strategy=execution.ACCELERATED, quantity=1, limit_price="10"
        )

        def run():
            return execution.cycle(
                self.home, self.b, intent, [execution.ACCELERATED], now=lambda: now
            )

        state = run()
        self.assertEqual(
            state["last_check"]["status"], "broker_acknowledged", state["last_check"]
        )
        self.assertEqual(self.exchange.order["qty"], "1")
        self.exchange.order.update(order_status="FILLED_ALL", dealt_qty="1")
        self.exchange.fills.append(
            dict(
                order_id=self.exchange.order_key,
                deal_id="5",
                code="US.EXM",
                qty="1",
                price="9.98",
                trd_side="BUY",
                create_time=int(now.timestamp() * 1e6),
            )
        )
        self.exchange.fees_ready = False
        state = run()
        self.assertEqual(state["accelerated"]["positions"][0]["quantity"], "1")
        self.assertIsNone(state["accelerated"]["fills"][0]["fee_usd"])
        self.assertEqual(
            state["accelerated"]["fills"][0]["fee_status"], "awaiting_broker_total"
        )
        self.assertGreater(broker.D(state["accelerated"]["pending_fee_reserve_usd"]), 0)
        self.exchange.fees_ready = True
        state = run()
        self.assertEqual(state["accelerated"]["pending_fee_reserve_usd"], "0")
        self.assertIsNone(state["capital_usd"])
        self.assertEqual(state["accelerated"]["capital_usd"], "200.00")
        self.assertEqual(state["accelerated"]["cash_usd"], "189.64")
        self.assertEqual(state["accelerated"]["fills"][0]["fee_usd"], "0.38")
        self.assertEqual(state["accelerated"]["positions"][0]["quantity"], "1")
        self.assertEqual(self.exchange.sends, 1)

    def test_full_experimental_ticket_and_definitive_broker_rejection(self):
        self.exchange.cash = 292.4
        self.exchange.bid, self.exchange.ask = 94.95, 95
        now = Clock.now(UTC)
        intent = decision(
            now, strategy=execution.ACCELERATED, quantity=3, limit_price="95"
        )
        request = self.exchange.request
        posted = []

        def reject(path, **kwargs):
            if kwargs.get("method") == "POST" and path.endswith("/orders"):
                posted.append(kwargs["payload"])
                return dict(s="error", errcode=344, need_order_confirm=False)
            return request(path, **kwargs)

        with patch.object(broker_auth, "request", side_effect=reject):
            run = lambda i: execution.cycle(
                self.home, self.b, i, [execution.ACCELERATED], now=lambda: now
            )
            self.assertEqual(run(intent)["last_check"]["status"], "broker_rejected")
            self.assertEqual(
                run(intent)["last_check"]["status"], "original_order_rejected"
            )
            self.assertEqual(run(None)["last_check"]["status"], "monitoring")
        self.assertEqual(len(posted), 1)
        self.assertEqual(posted[0]["qty"], "3")
        self.assertEqual(posted[0]["price"], "95")

    def test_working_partial_fill_before_broker_fee_is_charged_once(self):
        now = Clock.now(UTC)
        intent = decision(now)
        self.run_cycle(intent)
        self.exchange.order.update(order_status="FILLED_PART", dealt_qty="1")

        def fill(n):
            self.exchange.fills.append(
                dict(
                    order_id=self.exchange.order_key,
                    deal_id=str(n),
                    code="US.EXM",
                    qty="1",
                    price="39.99",
                    trd_side="BUY",
                    create_time=int(now.timestamp() * 1e6),
                )
            )

        fill(6)
        state = self.run_cycle(None)
        self.assertEqual(state["orders"][0]["status"], "working")
        self.assertEqual(state["positions"][0]["quantity"], "1")
        self.assertIsNone(state["fills"][0]["fee_usd"])
        reserve = broker.D(state["pending_fee_reserve_usd"])
        self.assertGreater(reserve, 0)
        self.assertEqual(broker.D(state["cash_usd"]), broker.D("160.01") - reserve)
        check = self.run_cycle(decision(now, "new", "YYY"))["last_check"]
        self.assertEqual(
            check["reason"], "new purchases paused until broker posts actual fill fees"
        )
        self.assertEqual(self.exchange.sends, 1)
        self.exchange.order.update(order_status="FILLED_ALL", dealt_qty="2")
        fill(7)
        state = self.run_cycle(None)
        self.assertEqual(state["positions"][0]["quantity"], "2")
        self.assertEqual(state["pending_fee_reserve_usd"], "0")
        self.assertEqual(state["cash_usd"], "119.64")
        self.assertTrue(all(f["fee_status"] == "confirmed" for f in state["fills"]))
        self.exchange.fees_ready = False
        self.assertEqual(self.run_cycle(None)["cash_usd"], "119.64")

    def test_accelerated_stop_cancels_working_order_and_confirms_terminal_state(self):
        self.exchange.bid, self.exchange.ask = 4.96, 5
        now = Clock.now(UTC)

        def run(intent=None):
            return execution.cycle(
                self.home, self.b, intent, [execution.ACCELERATED], now=lambda: now
            )

        state = run(
            decision(now, strategy=execution.ACCELERATED, quantity=1, limit_price="5")
        )
        self.assertEqual(state["last_check"]["status"], "broker_acknowledged")
        execution.stop(self.home)
        first = run()
        self.assertTrue(first["accelerated"]["orders"][0]["cancellation_requested"])
        self.assertEqual(len(self.exchange.cancellations), 1)
        final = run()
        self.assertEqual(final["accelerated"]["orders"][0]["status"], "cancelled")
        self.assertEqual(len(self.exchange.cancellations), 1)
        self.assertEqual(final["accelerated"]["cash_usd"], "200.00")
        self.assertFalse(final["fills"])

    def test_reject_before_dispatch_and_do_not_retry_lost_ack(self):
        d = decision(Clock.now(UTC))
        self.exchange.cash_qty = 0
        r = self.run_cycle(d)
        self.assertEqual(self.exchange.sends, 0)
        self.exchange.cash_qty = 10
        self.exchange.lost = True
        r = self.run_cycle(d)
        self.assertEqual(self.exchange.sends, 1, r["last_check"])
        self.run_cycle(d)
        self.assertEqual(self.exchange.sends, 1)

    def test_reject_partial_inventory_and_broker_challenge(self):
        self.exchange.bad_page = True
        with self.assertRaisesRegex(broker.Unavailable, "incomplete_broker_pagination"):
            self.b.snapshot()
        self.exchange.bad_page = False
        self.exchange.confirm = True
        r = self.run_cycle(decision(Clock.now(UTC)))
        self.assertEqual(self.exchange.sends, 1)
        self.assertEqual(r["last_check"]["status"], "suspended")
        self.assertEqual(r["orders"][0]["status"], "awaiting_owner_confirmation")
        self.exchange.order = None
        next_check = self.run_cycle(decision(Clock.now(UTC)))
        self.assertEqual(
            next_check["last_check"]["reason"], "broker_owner_confirmation_required"
        )
        self.assertEqual(
            next_check["orders"][0]["status"], "awaiting_owner_confirmation"
        )
        self.assertEqual(self.exchange.sends, 1)

    def test_confirmation_hints_are_disclosed_without_retaining_a_callback(self):
        for record in (
            {"jump_url": "https://example.invalid/private"},
            {"confirm_id": "fixture-confirmation"},
        ):
            for envelope in (record, {"s": "ok", "d": record}):
                with (
                    self.subTest(keys=list(envelope)),
                    self.assertRaises(broker_auth.OwnerConfirmationRequired) as raised,
                ):
                    broker.data(envelope)
                self.assertEqual(
                    str(raised.exception), "broker_owner_confirmation_required"
                )

    def test_opaque_broker_order_ids_remain_single_path_segments(self):
        for value in (
            None,
            "",
            0,
            "000",
            "a/b",
            "../a",
            "with space",
            "a?b",
            "a#b",
            "a%2Fb",
            "１２",
            "x" * 129,
            True,
        ):
            with (
                self.subTest(value=value),
                self.assertRaisesRegex(broker.Unavailable, "invalid_broker_order_id"),
            ):
                broker.order_key(value)
        for key in (123, "FH1D5B797DAC864000", "a0"):
            self.assertEqual(broker.order_key(key), str(key))

    def test_funding_excludes_credit_and_credential_scope_requires_trade_write(self):
        self.exchange.cash = 0
        self.assertEqual(self.b.snapshot()["settled_cash"], "0")
        with self.assertRaisesRegex(broker.Unavailable, "scope_mismatch"):
            broker_auth.checked_token(
                dict(
                    access_token="fixture",
                    token_type="Bearer",
                    scope="trade:read quote:read",
                    expires_in=60,
                ),
                {},
            )

    def test_refresh_cannot_expand_or_switch_the_consented_account(self):
        original = {"scope": "trade:read quote:read trade:write accid:123"}
        for suffix in ("accid:*", "accid:124", "accid:123 accid:124"):
            with self.subTest(suffix=suffix), self.assertRaises(broker.Unavailable):
                broker_auth.checked_token(
                    dict(
                        access_token="fixture",
                        token_type="bearer",
                        scope="quote:read trade:read trade:write " + suffix,
                        expires_in=120,
                    ),
                    original,
                )


class GrantLockTests(unittest.TestCase):
    def test_parallel_grant_reader_waits_while_rotation_owns_the_lock(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event
        from unittest.mock import patch
        from time import time

        started = Event()

        def reopen():
            started.set()
            return broker_auth.credential()["expires"]

        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            expiry = time() + 300
            with (
                patch.object(broker_auth, "AUTH_HOME", root),
                patch.object(
                    broker_auth, "_keychain", return_value={"expires": expiry}
                ),
                ThreadPoolExecutor(max_workers=1) as pool,
            ):
                with broker_auth.lock("token.lock"):
                    after = pool.submit(reopen)
                    self.assertTrue(started.wait(2))
                    with self.assertRaises(TimeoutError):
                        after.result(0.08)
                self.assertEqual(after.result(2), expiry)
