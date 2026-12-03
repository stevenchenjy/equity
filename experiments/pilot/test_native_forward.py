from datetime import timedelta
from decimal import Decimal as D
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from experiments.phase_vi.shadow.common import close, previous_session, stamp
from . import native_forward as f


class Forward(unittest.TestCase):
    def setUp(self):
        td = TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.home = Path(td.name).resolve()
        self.a = stamp("2026-12-03T03:00:00Z")
        self.now = stamp("2026-12-03T15:00:00Z")
        self.q = {
            "symbol": "FOO",
            "verified": True,
            "regular_session": True,
            "executable": True,
            "currency": "USD",
            "kind": "ordinary_stock",
            "inverse": False,
            "leverage": 1,
            "as_of": self.now.isoformat(),
            "bid": 19.95,
            "ask": 19.96,
            "bid_size": 20,
            "ask_size": 20,
            "session_close_at": close(self.now.date()).isoformat(),
            "fee_cap_usd": ".05",
        }
        self.t = dict(
            side="buy",
            symbol="FOO",
            instruction_id="ordered",
            limit_price=20,
            max_quantity=5,
            time_in_force="DAY",
            order_type="limit",
            starts_at=self.now.replace(minute=0, hour=14).isoformat(),
            expires_at=close(self.now.date()).isoformat(),
        )
        self.c = dict(
            symbol="FOO",
            case_family="earnings",
            horizon="1d",
            native_terms=self.t,
            eligible_for_simulated_entry=True,
            decision_key="case-1",
            thesis="A genuine signed company instruction.",
            citations=[
                dict(
                    title="Sealed native capital decision",
                    available_at=(self.now - timedelta(minutes=5)).isoformat(),
                )
            ],
        )
        self.packet = dict(
            sealed_at=(self.now - timedelta(minutes=2)).isoformat(),
            slot="fixture-slot",
            research=dict(opportunities=[self.c]),
        )

    def account(self, now, cap):
        return dict(
            verified=True,
            complete=True,
            broker="moomoo",
            environment="live",
            currency="USD",
            account_id="fixture",
            as_of=now.isoformat(),
            settled_cash=cap,
            cash_buying_power=cap,
            nav=cap * 20,
            positions={},
            orders=[],
            fills=[],
        )

    def obs(self, now, cap=250, *, packet=True, loader=None):
        return f.observe(
            self.home,
            now,
            self.packet if packet else None,
            self.account(now, cap),
            lambda s: self.q,
            clock=lambda: now,
            confirm=lambda *a: True,
            loader=loader,
        )

    def test_no_inflated_live_ticket_and_retry_cannot_reset_original_clock(self):
        self.obs(self.a, 45)
        r = self.obs(self.now, 45)
        self.assertEqual(r["status"], "paper_fill_recorded")
        self.assertEqual(r["intents"][0]["quantity"], 2)
        self.assertEqual(r["strategy"]["completed_trades"], 1)
        when = r["intents"][0]["decided_at"]
        self.packet["sealed_at"] = (self.now - timedelta(seconds=20)).isoformat()
        r = self.obs(self.now, 45)
        self.assertEqual(r["intents"][0]["quantity"], 2)
        self.assertEqual(r["intents"][0]["decided_at"], when)
        self.assertEqual(r["strategy"]["completed_trades"], 1)
        self.t["instruction_id"] = "second"
        self.assertEqual(self.obs(self.now, 45)["intents"], [])

    def test_sale_remains_an_exit_for_own_broker_lots(self):
        self.obs(self.a)
        self.t.update(side="sell", limit_price=19.5)
        self.c.update(
            eligible_for_simulated_entry=False, eligible_for_simulated_reduction=True
        )
        r = self.obs(self.now)
        self.assertEqual(r["strategy"]["completed_trades"], 0)
        self.assertEqual(r["intents"][0]["side"], "sell")

    def test_future_stale_and_pre_registration_sources(self):
        self.obs(self.a)
        self.c["citations"][0]["available_at"] = f.REGISTERED.isoformat()
        self.assertFalse(self.obs(self.now)["intents"])
        self.c["citations"][0]["available_at"] = (
            self.now - timedelta(minutes=5)
        ).isoformat()
        self.q["as_of"] = (self.now - timedelta(seconds=7)).isoformat()
        self.assertFalse(self.obs(self.now)["intents"])
        self.packet["sealed_at"] = (self.now + timedelta(minutes=3)).isoformat()
        self.assertFalse(self.obs(self.now)["intents"])

    def test_payoff_reconciliation_and_corporate_action_hold(self):
        self.obs(self.a)
        self.obs(self.now)

        def bars(home, names, day, now, action=False):
            ds = [day]
            for _ in range(61):
                ds.append(previous_session(ds[-1]))
            return {
                s: dict(
                    symbol=s,
                    session=str(day),
                    mark_asof=close(day).isoformat(),
                    mark=22,
                    available_at=now.isoformat(),
                    bars=[
                        dict(date=str(d), close=20 + i + (i % 3))
                        for i, d in enumerate(reversed(ds))
                    ],
                    daily_return=0.01,
                    sha256="a" * 64,
                    actions=[{"kind": "dividend"}] if action and s == "FOO" else [],
                )
                for s in names
            }

        end = self.now.replace(hour=23)
        r = self.obs(end, packet=False, loader=lambda *args: bars(*args, action=True))
        self.assertEqual(r["strategy"]["sessions"], 0)
        self.assertFalse(r["strategy"]["eligible"])
        r = self.obs(end, packet=False, loader=bars)
        self.assertEqual(r["strategy"]["sessions"], 0)
        self.assertEqual(r["strategy"]["observed_sessions"], 1)
        self.assertEqual(r["strategy"]["latest_session_coverage"]["observations"], 1)
        self.assertAlmostEqual(r["strategy"]["net_return"], (4 * 2 - 0.05) / 250)
        self.assertEqual(r["strategy"]["benchmark_return"], 0)
        self.assertEqual(r["strategy"]["completed_trades"], 1)

    def test_account_checks_follow_exact_signed_predicate(self):
        self.t.update(
            sizing_basis="original_units_cap_and_independent_shadow_cash_or_owned_units",
            cancel_conditions=["Cancel on altered source."],
        )
        a = self.account(self.now, 100)
        a["orders"] = [dict(symbol="OTHER", status="working")]
        self.assertTrue(f.conditions(self.c, self.packet, a, self.now, []))
        a["orders"] = [dict(symbol="FOO", status="working")]
        self.assertFalse(f.conditions(self.c, self.packet, a, self.now, []))
        a["orders"] = []
        self.t["cancel_conditions"] = [
            "Skip if current holdings do something unrelated."
        ]
        self.assertFalse(f.conditions(self.c, self.packet, a, self.now, []))
        self.t["cancel_conditions"] = [
            "Skip on material adverse evidence or any failed strategy/data/risk gate."
        ]
        self.assertFalse(
            f.conditions(self.c, self.packet, a, self.now, ["upstream failure"])
        )

    def test_settlement_and_receivable_never_fund_early_purchase(self):
        fs = [
            dict(
                symbol="F",
                quantity=3,
                side="buy",
                limit_price="20",
                fee=".01",
                settles="2026-12-04",
            ),
            dict(
                symbol="F",
                quantity=1,
                side="sell",
                limit_price="21",
                fee=".01",
                settles="2026-12-07",
            ),
        ]
        self.assertEqual(
            f.balances("100", fs, "2026-12-04"), (D("60.98"), D("39.99"), {"F": 2})
        )

    def test_source_revocation_is_specific_to_one_working_order_even_with_same_strategy(
        self,
    ):
        a = self.account(self.now, 100)
        ticket = dict(
            strategy=f.RULE,
            decision_id="ordered",
            side="buy",
            symbol="FOO",
            quantity=1,
            account_id="fixture",
            client_id="our-client",
            broker_id="broker-1",
            limit_price="20",
            expires_at=self.t["expires_at"],
            status="working",
        )
        other = {
            **ticket,
            "decision_id": "withdrawn",
            "broker_id": "broker-2",
            "client_id": "other-client",
        }
        a["orders"] = [
            {
                "client_id": "our-client",
                "order_id": "broker-1",
                "symbol": "FOO",
                "status": "working",
            },
            {
                "client_id": "other-client",
                "order_id": "broker-2",
                "symbol": "OTHER",
                "status": "working",
            },
        ]

        def verify(c, packet, at, remaining):
            self.assertEqual([o["symbol"] for o in remaining["orders"]], ["OTHER"])
            return True

        out = f.invalidated_orders(
            [ticket, other], self.packet, a, self.now, confirm=verify
        )
        self.assertEqual(out, {(f.RULE, "withdrawn")})
        self.assertEqual(
            f.invalidated_orders([ticket, other], None, a, self.now),
            {(f.RULE, "ordered"), (f.RULE, "withdrawn")},
        )
        self.assertEqual(
            f.invalidated_orders([ticket], self.packet, None, self.now),
            {(f.RULE, "ordered")},
        )
        self.assertEqual(
            f.invalidated_orders([ticket | {"status": "filled"}], None, None, self.now),
            set(),
        )
        self.assertEqual(
            f.invalidated_orders([ticket | {"side": "sell"}], self.packet, a, self.now),
            {(f.RULE, "ordered")},
        )

    def test_session_coverage_checks_edges_all_gaps_and_true_arrival(self):
        from datetime import date
        from contextlib import closing

        with closing(f.store(self.home)) as db, db:
            for day in [date(2026, 12, 3), date(2026, 12, 24)]:
                end = close(day)
                start = end.replace(hour=9, minute=30)
                received = end + timedelta(hours=2)
                late = end - timedelta(minutes=1)
                f.record(db, "last/" + str(day), "visit", late, {"day": str(day)})
                self.assertFalse(f.session_coverage(db, day, received)["complete"])
                now = start + timedelta(minutes=1)
                missing = start + timedelta(minutes=46)
                while now < end:
                    if now != missing:
                        f.record(
                            db,
                            "poll/" + now.isoformat(),
                            "visit",
                            now,
                            {"day": str(day)},
                        )
                    now += timedelta(minutes=5)
                self.assertFalse(f.session_coverage(db, day, received)["complete"])
                f.record(
                    db, "restored/" + str(day), "visit", missing, {"day": str(day)}
                )
                self.assertTrue(f.session_coverage(db, day, received)["complete"])
                arrived = close(f.next_session(day)).replace(hour=9, minute=30)
                self.assertFalse(f.session_coverage(db, day, arrived)["complete"])
                f.record(
                    db,
                    "gap/" + str(day),
                    "gap",
                    missing,
                    {"status": "critical_feed_failure"},
                )
                self.assertFalse(f.session_coverage(db, day, received)["complete"])
            holiday = date(2026, 12, 25)
            self.assertEqual(
                f.session_coverage(db, holiday, self.now)["status"], "non_trading_day"
            )
