"""Cross-sleeve liability, registered scanner admission and real adapter regressions."""

from contextlib import closing
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from . import execution as ex, operations, reporting, signals
from .test_execution import SimulatedBroker, decision


class ExperimentalMandate(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.at = datetime(2026, 12, 4, 16, tzinfo=UTC)
        self.b = SimulatedBroker(self.at)
        self.b.account.update(
            nav="292.65", settled_cash="292.40", cash_buying_power="292.40"
        )
        self.b.quotes["EXM"] = dict(bid="95.90", ask="96", fee_cap_usd=".50")
        self.b.quotes["ALT"] = dict(bid="9.99", ask="10", fee_cap_usd=".50")
        self.sig = dict(
            id="quant/2026-12-04/earnings/1/EXM",
            profile="conditional_mean",
            symbol="EXM",
            instrument="cash_equity",
            rule="earnings",
            hold=1,
            valid_day="2026-12-04",
            sealed=(self.at - timedelta(hours=12)).isoformat(),
            slot="2026-12-04/110",
            cell="earnings/1/*",
            gross=0.05,
            se=0.02,
            downside=-0.08,
            hit=0.51,
            evidence_hash="fixture",
        )
        self.rec = dict(
            status="observed_regular",
            slot=self.sig["slot"],
            fresh_symbols=1,
            observed_at=self.at.isoformat(),
            source_errors={},
        )
        self.reader = patch.object(
            signals,
            "selections",
            side_effect=lambda *args: (self.rec, {self.sig["id"]: self.sig.copy()}, []),
        )
        self.reader.start()
        self.addCleanup(self.reader.stop)

    def run_order(self, intent=None):
        return ex.cycle(
            self.home, self.b, intent, {"formal", ex.ACCELERATED}, now=lambda: self.at
        )

    def assess(self):
        return signals.assess(
            self.home,
            self.b.account,
            ex.status(self.home),
            self.at,
            self.b.quote,
            lambda: self.at,
        )

    def test_account_ceiling_counts_both_sleeves_reservations_and_marked_gains(self):
        self.run_order(
            decision(
                self.at,
                "formal",
                "ALT",
                strategy="formal",
                quantity=1,
                limit_price="10",
            )
        )
        entry = decision(
            self.at, "exp", "EXM", strategy=ex.ACCELERATED, quantity=3, limit_price="96"
        )
        self.assertEqual(self.run_order(entry)["last_check"]["status"], "suspended")
        entry["quantity"] = 2
        state = self.run_order(entry)
        self.assertEqual(state["combined_capital_usd"], "290.00")
        self.assertEqual(state["accelerated"]["capital_usd"], "275.37")
        self.assertEqual(len(self.b.sent), 2)
        self.b.fill(1, 2, 96, ".01")
        self.b.quotes["EXM"] = dict(bid="145", ask="145.1", fee_cap_usd=".50")
        self.run_order()
        self.assertIn(("synthetic", "SYN1"), self.b.cancelled)
        self.assertEqual(len(self.b.sent), 2)

    def test_scanner_after_cost_decision_partial_fill_exit_and_attribution(self):
        signal = self.assess()["intents"][0]
        self.assertEqual(signal["quantity"], 3)
        signals.validate_buy(
            signal["signal"], self.b.quote("EXM"), self.at, 3, D("96"), self.home
        )
        actions, blocked, _ = operations.reviewed_actions([signal], [], {})
        self.assertEqual(actions, [signal])
        self.assertFalse(blocked)
        o = self.run_order(signal)
        self.assertEqual(
            o["accelerated"]["orders"][0]["signal"]["profile"], "conditional_mean"
        )
        self.b.fill(0, 1, 96, ".10")
        self.run_order()
        self.b.fill(0, 2, 96, ".20")
        self.run_order()
        self.assertFalse(self.assess()["intents"])
        self.at = self.at.replace(hour=20, minute=51)
        self.b.now = self.at
        self.b.account["as_of"] = self.at.isoformat()
        self.b.quotes["EXM"].update(bid="98", ask="98.05")
        self.rec["status"] = "position_monitor_only_stale_broad"
        action = self.assess()["intents"][0]
        self.assertEqual((action["side"], action["quantity"]), ("sell", 3))
        self.run_order(action)
        self.b.fill(1, 3, 98, ".21")
        s = self.run_order()["accelerated"]
        pnl = reporting.performance(s["orders"], s["fills"], s["mark"])
        self.assertEqual(D(pnl["realized_usd"]), D("5.49"))
        self.assertEqual(D(pnl["fees_usd"]), D(".51"))
        self.assertEqual(pnl["attribution"][0]["instrument"], "ordinary_stock")
        self.assertIsNotNone(pnl["attribution"][0]["matched_spy_price_pnl_usd"])
        self.assertEqual(len(s["positions"]), 0)

    def test_stale_source_changed_payoff_model_and_unrelated_options_failure(self):
        self.rec["source_errors"] = {"instrument_review": "option preview failed"}
        sig = self.assess()["intents"][0]["signal"]
        self.sig["gross"] = 0.00001
        self.assertFalse(self.assess()["intents"])
        with self.assertRaises(ex.Blocked):
            signals.validate_buy(
                sig, self.b.quote("EXM"), self.at, 3, D("96"), self.home
            )
        self.sig["gross"] = 0.05
        self.rec["observed_at"] = (self.at - timedelta(minutes=16)).isoformat()
        self.assertFalse(self.assess()["intents"])
        self.rec["observed_at"] = self.at.isoformat()
        self.run_order(self.assess()["intents"][0])
        self.rec["status"] = "unavailable"
        result = self.assess()
        self.assertIn((ex.ACCELERATED, sig["id"]), result["invalid"])

    def test_journal_distinguishes_wrong_session_stale_observation_and_drawdown_stop(
        self,
    ):
        self.b.account["settled_cash"] = "90"
        self.b.quotes["EXM"]["ask_size"] = ".5"
        underfunded = self.assess()
        self.assertFalse(underfunded["intents"])
        self.assertIn(
            "EXM: verified pilot cash cannot cover one share plus fee reserve",
            underfunded["reasons"],
        )
        self.assertIn(
            "EXM: displayed ask depth is below one whole share", underfunded["reasons"]
        )
        self.b.account["settled_cash"] = "292.40"
        del self.b.quotes["EXM"]["ask_size"]
        self.sig["valid_day"] = "2026-12-03"
        wrong = self.assess()
        self.assertFalse(wrong["intents"])
        self.assertIn("EXM: signal is valid for a different session", wrong["reasons"])
        self.sig["valid_day"] = "2026-12-04"
        self.rec["observed_at"] = (self.at - timedelta(minutes=16)).isoformat()
        stale = self.assess()
        self.assertFalse(stale["intents"])
        self.assertIn(
            "scanner observation is outside the 15-minute freshness window",
            stale["reasons"],
        )
        self.rec["observed_at"] = self.at.isoformat()
        with closing(ex.open_db(self.home)) as db, db:
            ex.save(db, "accelerated_drawdown_halt", True)
        risk = self.assess()
        self.assertFalse(risk["intents"])
        self.assertIn("experimental drawdown purchase suspension", risk["reasons"])
        native = dict(
            status="no",
            candidates=0,
            dispatchable_intents=0,
            reasons=["no current sealed native DAY instruction"],
            source_restrictions=[],
        )
        entry = operations.record_opportunity_changes(
            self.home, self.at, risk, native, {}, []
        )[0]
        self.assertEqual(entry["reasons"], risk["reasons"])
        self.assertEqual(entry["native_reasons"], native["reasons"])
        self.assertEqual(entry["native_dispatchable"], 0)

    def test_cash_funds_permissions_stops_and_product_authority(self):
        q = self.b.quote("EXM") | dict(kind="invoice", leverage=1, inverse=False)
        with self.assertRaises(ex.Blocked):
            ex.validate_quote(q, "EXM", self.at, experimental=True)
        q.update(kind="inverse_etf", leverage=3, inverse=True)
        with self.assertRaises(ex.Blocked):
            ex.validate_quote(q, "EXM", self.at)
        ex.validate_quote(q, "EXM", self.at, experimental=True)
        order = self.assess()["intents"][0]
        self.b.account["write_authorized"] = False
        self.assertEqual(self.run_order(order)["last_check"]["status"], "suspended")
        self.b.account["write_authorized"] = True
        ex.stop(self.home)
        self.assertEqual(
            self.run_order(order)["last_check"]["reason"], "emergency stop"
        )
        self.assertFalse(self.b.sent)

    def test_account_observed_fees_change_estimate_but_never_the_reserve(self):
        q = self.b.quote("EXM")
        q.update(
            fee_cap_usd="3.50",
            fee_samples=[
                dict(kind="ordinary_stock", side=s, price="95", quantity="1", fee=f)
                for s, f in (("buy", "0"), ("sell", ".01"))
            ],
        )
        costs = signals.economics(self.sig, q, self.at, 3, D("96"))
        self.assertLess(D(costs["expected_fees_usd"]), D(".04"))
        self.assertEqual(costs["fee_sample_counts"], {"buy": 1, "sell": 1})
        self.b.quotes["EXM"] = q
        self.b.account.update(settled_cash="290", cash_buying_power="290")
        trial = self.assess()
        self.assertEqual(trial["intents"][0]["quantity"], 2)
        self.assertEqual(q["fee_cap_usd"], "3.50")

    def test_shadow_comparison_requires_common_postfill_session_endpoints(self):
        from types import SimpleNamespace

        a = "2026-12-04"
        b = "2026-12-07"
        state = dict(
            accelerated=dict(fills=[dict(at=a + "T10:00:00-05:00")]),
            experimental_close_marks={
                a: dict(nav="290", at=a + "T15:59:20-05:00"),
                b: dict(nav="300", at=b + "T15:59:00-05:00"),
            },
        )
        data = SimpleNamespace(
            shadow=dict(
                collector=dict(status="ok", head_verified=True),
                trail=dict(
                    valuation=[
                        dict(
                            body=dict(day=d, timely=True, performance={"A": {"nav": v}})
                        )
                        for d, v in ((a, 100), (b, 101))
                    ]
                ),
            )
        )
        result = reporting.shadow_comparison(state, data)
        self.assertEqual(result["status"], "matched")
        self.assertEqual(result["shadow"]["A"], 0.01)
        self.assertAlmostEqual(result["live"], 300 / 290 - 1)
        state["accelerated"]["fills"].append(dict(at=b + "T15:59:01-05:00"))
        self.assertEqual(reporting.shadow_comparison(state, data)["observed"], 1)

    def test_unrelated_working_purchase_reserves_cash_against_the_entire_account(self):
        trial = self.assess()["intents"][0]
        self.b.account["orders"].append(
            dict(symbol="OTHER", side="buy", status="working", order_id="owner")
        )
        result = self.run_order(trial)
        self.assertIn("external working order", result["last_check"]["reason"])
        self.assertFalse(self.b.sent)
        self.assertFalse(self.b.cancelled)

    def test_last_mark_retained_during_after_hours_reconciliation(self):
        self.run_order(self.assess()["intents"][0])
        self.b.fill(0, 3, 96, ".01")
        self.run_order()
        self.at = self.at.replace(hour=23)
        self.b.now = self.at
        self.b.account["as_of"] = self.at.isoformat()
        state = self.run_order()
        self.assertIn("last_bid_mark_retained", state["last_check"]["status"])
        self.assertEqual(len(state["accelerated"]["positions"]), 1)

    def test_scanner_requires_exact_registration_and_journaled_decision(self):
        p = self.home / "event-aware"
        p.mkdir(mode=0o700)
        path = p / "research.sqlite3"
        with closing(sqlite3.connect(path)) as db, db:
            db.executescript(
                "CREATE TABLE registrations(version,hash); CREATE TABLE records(slot,body); CREATE TABLE ledger(profile,event,body);"
            )
            db.execute("INSERT INTO registrations VALUES('v','expected')")
            d = dict(sealed=self.at.isoformat(), symbol="EXM")
            body = self.rec | dict(profiles={"example": {"pending": d}})
            db.execute(
                "INSERT INTO records VALUES(?,?)", (self.rec["slot"], json.dumps(body))
            )
        path.chmod(0o600)
        with self.assertRaisesRegex(ex.Blocked, "journal"):
            signals.observation(self.home, "event-aware", "v", "expected", self.at)
        with closing(sqlite3.connect(path)) as db, db:
            db.execute(
                "INSERT INTO ledger VALUES('example','decision',?)",
                (json.dumps({"decision": d}),),
            )
        self.assertEqual(
            signals.observation(self.home, "event-aware", "v", "expected", self.at),
            body,
        )
        with self.assertRaisesRegex(ex.Blocked, "registration"):
            signals.observation(self.home, "event-aware", "v", "changed", self.at)
