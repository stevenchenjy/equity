"""End-to-end simulation through the same pilot dispatch and reconciliation entry point."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import subprocess
import sys
from textwrap import dedent
from unittest import mock
import unittest

from . import execution


class SimulatedBroker:
    def __init__(self, now):
        self.now = now
        self.quotes = {}
        self.account = dict(
            account_id="synthetic",
            broker="moomoo",
            environment="live",
            currency="USD",
            complete=True,
            verified=True,
            write_authorized=True,
            as_of=now.isoformat(),
            nav="8000",
            settled_cash="1500",
            cash_buying_power="1500",
            orders=[],
            fills=[],
            positions={},
        )
        self.sent = []
        self.cancelled = []
        self.lost_reply = False

    def snapshot(self):
        return self.account

    def quote(self, sym):
        return dict(
            symbol=sym,
            kind="ordinary_stock",
            verified=True,
            regular_session=True,
            executable=True,
            as_of=self.now.isoformat(),
            session_close_at=execution.close(
                self.now.astimezone(execution.NY).date()
            ).isoformat(),
            currency="USD",
            inverse=False,
            leverage=1,
            bid="39.90",
            ask="40",
            bid_size=100,
            ask_size=100,
            fee_cap_usd=".50",
        ) | self.quotes.get(sym, {})

    def submit_limit(self, ticket):
        oid = "SYN" + str(len(self.sent) + 1)
        self.sent.append(ticket.copy())
        self.account["orders"].append(
            dict(
                order_id=oid,
                client_id=ticket["client_id"],
                symbol=ticket["symbol"],
                side=ticket["side"],
                quantity=ticket["quantity"],
                limit_price=ticket["limit_price"],
                filled_quantity=0,
                status="working",
            )
        )
        if self.lost_reply:
            raise TimeoutError()
        return oid

    def cancel_order(self, acc, oid):
        self.cancelled.append((acc, oid))
        next(o for o in self.account["orders"] if o["order_id"] == oid)["status"] = (
            "cancelled"
        )

    def fill(self, index, qty, px, fee):
        o = self.account["orders"][index]
        o["filled_quantity"] += qty
        if o["filled_quantity"] == o["quantity"]:
            o["status"] = "filled"
        sym = o["symbol"]
        pos = self.account["positions"]
        pos[sym] = pos.get(sym, 0) + (1 if o["side"] == "buy" else -1) * qty
        self.account["fills"].append(
            dict(
                order_id=o["order_id"],
                fill_id="SIMF" + str(len(self.account["fills"])),
                symbol=sym,
                side=o["side"],
                quantity=qty,
                price=px,
                fee_usd=fee,
                at=self.now.isoformat(),
            )
        )


def decision(now, ident="one", sym="EXM", **changes):
    return (
        dict(
            strategy="A-only",
            decision_id=ident,
            symbol=sym,
            side="buy",
            quantity=2,
            limit_price="40.00",
            rationale="Synthetic test of registered close-to-close rule",
            decided_at=now.isoformat(),
            expires_at=execution.close(now.astimezone(execution.NY).date()).isoformat(),
        )
        | changes
    )


class ExecutionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name).resolve()
        self.now = datetime(2026, 12, 3, 16, tzinfo=UTC)
        self.b = SimulatedBroker(self.now)

    def run_cycle(
        self,
        intent=None,
        eligible=("A-only",),
        issues=(),
        invalidated=(),
        monitor_snapshot=None,
    ):
        return execution.cycle(
            self.home,
            self.b,
            intent,
            eligible,
            issues,
            lambda: self.now,
            invalidated_orders=invalidated,
            monitor_snapshot=monitor_snapshot,
        )

    def test_real_entrypoint_partial_fill_fees_dedup_and_reducing_exit(self):
        d = decision(self.now)
        first = self.run_cycle(d)
        self.assertEqual(first["last_check"]["status"], "broker_acknowledged")
        self.assertEqual(first["capital_usd"], "250.00")
        self.b.fill(0, 1, 40, ".10")
        r = self.run_cycle(d)
        self.assertEqual(r["orders"][0]["status"], "working")
        self.assertEqual(r["cash_usd"], "209.90")
        self.b.fill(0, 1, "39.99", ".20")
        again = self.run_cycle(d)
        self.assertEqual(len(self.b.sent), 1)
        self.assertEqual(len(again["fills"]), 2)
        self.assertEqual(again["fills"][0]["rationale"], d["rationale"])
        self.assertEqual(
            again["positions"], [dict(strategy="A-only", symbol="EXM", quantity="2")]
        )
        sale = decision(self.now, "exit", side="sell", quantity=2, limit_price="39.90")
        self.run_cycle(sale, eligible=())
        self.b.fill(1, 2, "39.91", ".18")
        r = self.run_cycle()
        self.assertEqual(len(r["orders"]), 2)
        self.assertEqual(len(r["fills"]), 3)
        self.assertEqual(r["positions"], [])
        self.assertEqual(r["cash_usd"], "249.35")

    def test_unknown_response_recovers_by_unique_remark(self):
        self.b.lost_reply = True
        d = decision(self.now)
        first = self.run_cycle(d)
        self.assertEqual(first["orders"][0]["status"], "dispatching")
        self.b.lost_reply = False
        oid = self.b.account["orders"].pop()
        self.assertEqual(self.run_cycle(d)["last_check"]["status"], "suspended")
        self.b.account["orders"].append(oid)
        self.b.fill(0, 2, 40, ".30")
        again = self.run_cycle(d)
        self.assertEqual(len(self.b.sent), 1)
        self.assertEqual(again["orders"][0]["broker_id"], "SYN1")
        self.assertEqual(again["orders"][0]["status"], "filled")

    def test_process_exit_after_broker_acceptance_reconciles_without_resubmission(self):
        child = dedent("""
            from datetime import datetime
            import json, os, sys
            from pathlib import Path
            from experiments.pilot import execution
            from experiments.pilot.test_execution import SimulatedBroker, decision
            home, now = Path(sys.argv[1]), datetime.fromisoformat(sys.argv[2])
            class InterruptedBroker(SimulatedBroker):
                def submit_limit(self, ticket):
                    super().submit_limit(ticket)
                    (home / "modeled-broker.json").write_text(json.dumps(self.account))
                    os._exit(23)
            execution.cycle(home, InterruptedBroker(now), decision(now), {"A-only"}, (), lambda: now)
        """)
        run = subprocess.run(
            [sys.executable, "-B", "-c", child, str(self.home), self.now.isoformat()],
            cwd=Path(__file__).resolve().parents[2],
            capture_output=True,
            text=True,
        )
        self.assertEqual(run.returncode, 23, run.stderr)
        self.assertEqual(
            execution.status(self.home)["orders"][0]["status"], "dispatching"
        )
        self.b.account = json.loads((self.home / "modeled-broker.json").read_bytes())
        self.b.fill(0, 2, 40, ".30")
        recovered = self.run_cycle(decision(self.now))
        self.assertFalse(self.b.sent)
        self.assertEqual(recovered["orders"][0]["status"], "filled")
        self.assertEqual(len(recovered["fills"]), 1)
        self.assertEqual(recovered["positions"][0]["quantity"], "2")

    def test_cash_order_cap_and_pending_reservations(self):
        # Exactly five percent sets an immutable $100 allocation.
        self.b.account["nav"] = "2000"
        self.run_cycle(decision(self.now))
        self.assertEqual(
            self.run_cycle(decision(self.now, "two", "YYY", quantity=1))["last_check"][
                "status"
            ],
            "suspended",
        )
        self.b.account["nav"] = "20000"
        again = self.run_cycle(decision(self.now, "three", "YYY", quantity=1))
        self.assertEqual(again["capital_usd"], "100.00")
        self.assertEqual(len(self.b.sent), 1)
        self.b.account["nav"] = "1000"
        self.b.fill(0, 2, 40, ".20")
        again = self.run_cycle(decision(self.now, "four", "YYY", quantity=1))
        self.assertEqual(again["last_check"]["status"], "suspended")
        self.assertEqual(len(self.b.sent), 1)

    def test_opening_allocation_limited_to_available_cash_and_never_raised(self):
        self.b.account.update(settled_cash="125.00", cash_buying_power="120.999")
        result = self.run_cycle(decision(self.now))
        self.assertEqual(result["capital_usd"], "120.99")
        self.b.fill(0, 2, 40, ".20")
        self.b.account.update(settled_cash="3000", cash_buying_power="3000")
        result = self.run_cycle(decision(self.now, "two", "YYY"))
        self.assertEqual(result["last_check"]["status"], "suspended")
        self.assertEqual(result["capital_usd"], "120.99")
        self.assertEqual(result["cash_usd"], "40.79")
        self.assertEqual(len(self.b.sent), 1)

    def test_only_monitoring_reuses_current_authenticated_snapshot(self):
        good = self.b.snapshot().copy()
        stale = good | {"as_of": (self.now - timedelta(seconds=61)).isoformat()}
        with mock.patch.object(
            self.b, "snapshot", wraps=self.b.snapshot
        ) as account_read:
            self.assertEqual(
                self.run_cycle(monitor_snapshot=good)["last_check"]["status"],
                "monitoring",
            )
            account_read.assert_not_called()
            invalid = good | {"verified": False}
            self.assertEqual(
                self.run_cycle(monitor_snapshot=invalid)["last_check"]["status"],
                "suspended",
            )
            self.assertEqual(
                self.run_cycle(monitor_snapshot=stale)["last_check"]["status"],
                "monitoring",
            )
            account_read.assert_called_once()
            self.b.account["write_authorized"] = False
            check = self.run_cycle(decision(self.now), monitor_snapshot=good)[
                "last_check"
            ]
            self.assertEqual(check["reason"], "broker trading permission required")
            self.assertEqual(account_read.call_count, 2)
            self.assertFalse(self.b.sent)

    def test_purchase_drawdown_latch_cancel_and_risk_reducing_exit(self):
        self.run_cycle(decision(self.now))
        self.b.fill(0, 2, 40, ".20")
        self.run_cycle(decision(self.now, "two", "YYY"))
        self.b.quotes["EXM"] = dict(bid=26, ask=27)
        blocked = self.run_cycle(decision(self.now, "three", "MMM"))
        self.assertTrue(blocked["purchase_suspension"])
        self.assertEqual(self.b.cancelled, [("synthetic", "SYN2")])
        self.b.quotes["EXM"] = dict(bid=40, ask=41)
        self.assertTrue(self.run_cycle()["purchase_suspension"])
        self.run_cycle(decision(self.now, "exit", side="sell", quantity=2), eligible=())
        self.assertEqual(self.b.sent[-1]["side"], "sell")
        self.assertEqual(len(self.b.cancelled), 1)

    def test_explicit_kill_switch_across_restart_and_foreign_orders(self):
        self.run_cycle(decision(self.now))
        foreign = dict(
            order_id="external", client_id="", status="working", symbol="YYY"
        )
        self.b.account["orders"].append(foreign)
        execution.stop(self.home)
        self.assertTrue(execution.status(self.home)["emergency_stop"])
        blocked = self.run_cycle(decision(self.now, "two", "YYY"))
        self.assertEqual(len(self.b.sent), 1)
        self.assertEqual(self.b.cancelled, [("synthetic", "SYN1")])
        self.assertTrue(blocked["emergency_stop"])

    def test_ownership_exposure_and_source_freshness(self):
        d = decision(self.now)
        for patch in (
            dict(inverse=True),
            dict(leverage=2),
            dict(kind="option"),
            dict(ask_size=1),
            dict(as_of=(self.now + timedelta(seconds=1)).isoformat()),
            dict(executable=False),
            dict(bid=41),
            dict(bid=0),
            dict(as_of=(self.now - timedelta(seconds=6)).isoformat()),
        ):
            with self.subTest(patch=patch):
                self.b.quotes["EXM"] = patch
                self.assertEqual(self.run_cycle(d)["last_check"]["status"], "suspended")
        self.b.quotes.clear()
        self.b.account["positions"] = {"EXM": 3}
        self.assertEqual(self.run_cycle(d)["last_check"]["status"], "suspended")
        self.b.account["positions"] = {}
        self.assertEqual(
            self.run_cycle(d, eligible=["B"])["last_check"]["status"], "suspended"
        )
        self.assertEqual(
            self.run_cycle(d, issues=["unreconciled"])["last_check"]["status"],
            "suspended",
        )
        for field, invalid in [
            ("write_authorized", False),
            ("settled_cash", 10),
            ("cash_buying_power", 10),
            ("as_of", (self.now - timedelta(seconds=61)).isoformat()),
            ("broker", "chase"),
            ("complete", False),
            ("environment", "paper"),
        ]:
            with self.subTest(field=field):
                old = self.b.account[field]
                self.b.account[field] = invalid
                self.assertEqual(self.run_cycle(d)["last_check"]["status"], "suspended")
                self.b.account[field] = old
        for update in (
            dict(quantity=0.5),
            dict(side="short"),
            dict(quantity=3),
            dict(side="sell"),
            dict(limit_price="NaN"),
        ):
            self.assertEqual(
                self.run_cycle(d | update)["last_check"]["status"], "suspended"
            )
        self.assertFalse(self.b.sent)

    def test_lost_qualification_or_expired_order_and_decision_collision(self):
        d = decision(self.now)
        self.run_cycle(d)
        conflict = self.run_cycle(d | {"limit_price": "41"})
        self.assertIn("conflicting", conflict["last_check"]["reason"])
        self.assertEqual(self.b.cancelled, [])
        self.run_cycle(eligible=())
        self.assertEqual(self.b.cancelled, [("synthetic", "SYN1")])
        self.run_cycle(d)
        self.assertEqual(len(self.b.sent), 1)
        self.run_cycle(decision(self.now, "another", "YYY"))
        self.now += timedelta(hours=7)
        self.b.account["as_of"] = self.now.isoformat()
        self.run_cycle()
        self.assertTrue(("synthetic", "SYN2") in self.b.cancelled)

    def test_withdraw_only_specified_strategy_decision(self):
        first = decision(self.now)
        self.run_cycle(first)
        self.run_cycle(decision(self.now, "two", "YYY"))
        self.b.account["orders"].append(
            dict(order_id="external", client_id=None, status="working", symbol="ZZZ")
        )
        invalid = {("A-only", "one"), ("B-only", "two")}
        self.run_cycle(invalidated=invalid)
        self.assertEqual(self.b.cancelled, [("synthetic", "SYN1")])
        self.run_cycle(invalidated=invalid)
        self.assertEqual(self.b.cancelled, [("synthetic", "SYN1")])
        first["decision_id"] = "never-opened"
        result = self.run_cycle(first, invalidated={("A-only", "never-opened")})
        self.assertEqual(result["last_check"]["status"], "suspended")
        self.assertEqual(len(self.b.sent), 2)

    def test_retry_cancel_after_fresh_authenticated_cancellable_observation(self):
        self.run_cycle(decision(self.now))

        def temporary_failure(account, oid):
            self.b.cancelled.append((account, oid))
            raise TimeoutError()

        original = self.b.cancel_order
        self.b.cancel_order = temporary_failure
        self.b.account["orders"][0]["cancellable"] = True
        self.run_cycle(invalidated={("A-only", "one")})
        self.b.cancel_order = original
        self.run_cycle()
        self.assertEqual(len(self.b.cancelled), 1)
        self.now += timedelta(seconds=61)
        self.run_cycle()
        self.assertEqual(len(self.b.cancelled), 1)
        self.b.account["as_of"] = self.now.isoformat()
        self.b.account["orders"][0]["cancellable"] = False
        self.run_cycle()
        self.assertEqual(len(self.b.cancelled), 1)
        self.b.account["orders"][0]["cancellable"] = True
        self.run_cycle()
        self.run_cycle()
        self.assertEqual(self.b.cancelled, [("synthetic", "SYN1")] * 2)

    def test_source_expiry_must_cover_venue_duration(self):
        d = decision(self.now, expires_at=(self.now + timedelta(minutes=1)).isoformat())
        result = self.run_cycle(d)
        self.assertIn("shorter venue order duration", result["last_check"]["reason"])
        self.assertFalse(self.b.sent)

    def test_earlier_quote_during_critical_failure_cancels_pinned_order(self):
        d = decision(self.now)
        self.run_cycle(d)
        self.b.account["complete"] = False
        r = self.run_cycle()
        self.assertEqual(r["last_check"]["status"], "suspended")
        self.assertEqual(self.b.cancelled, [("synthetic", "SYN1")])

    def test_parallel_submission_and_broker_fill_rewrite(self):
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(self.run_cycle, [decision(self.now)] * 4))
        self.assertEqual(len(self.b.sent), 1)
        self.b.fill(0, 2, 40, ".25")
        self.run_cycle()
        self.b.account["fills"][0]["fee_usd"] = ".15"
        r = self.run_cycle(decision(self.now, "two", "BBB"))
        self.assertEqual(r["last_check"]["status"], "suspended")
        self.assertEqual(len(self.b.sent), 1)
        self.assertEqual(r["fills"][0]["fee_usd"], "0.25")

    def test_funds_from_sale_await_pilot_settlement_and_future_critical_failure(self):
        self.b.account["nav"] = "2000"
        self.run_cycle(decision(self.now))
        self.b.fill(0, 2, 40, ".20")
        self.run_cycle(decision(self.now, "exit", side="sell", limit_price="39.90"))
        self.b.fill(1, 2, "39.9", ".20")
        r = self.run_cycle(decision(self.now, "two", "MMM"))
        self.assertEqual(len(self.b.sent), 2)
        self.assertEqual(r["last_check"]["status"], "suspended")
        self.now += timedelta(days=1)
        self.b.now = self.now
        self.b.account["as_of"] = self.now.isoformat()
        self.run_cycle(decision(self.now, "two", "MMM"))
        self.assertEqual(len(self.b.sent), 3)


if __name__ == "__main__":
    unittest.main()
