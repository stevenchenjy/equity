"""Independent sleeve accounting and a routed current decision using an offline broker."""

from datetime import timedelta
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from experiments.phase_vi.shadow.common import close, stamp
from . import accelerated, execution, native_forward
from .test_execution import SimulatedBroker, decision


class AcceleratedPilotTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.now = stamp("2026-12-03T20:00:00+00:00")
        self.b = SimulatedBroker(self.now)
        self.b.account.update(
            nav="317.00", settled_cash="20.00", cash_buying_power="20.00"
        )
        self.rules = {"A-only", accelerated.RULE}
        for symbol in ("EXM", "YYY", "ZZZ"):
            self.b.quotes[symbol] = dict(bid="9.9", ask="10", fee_cap_usd="0.50")
        self.terms = dict(
            symbol="EXM",
            side="buy",
            instruction_id="native1",
            limit_price="10",
            max_quantity=20,
            time_in_force="DAY",
            order_type="limit",
            starts_at=(self.now - timedelta(hours=1)).isoformat(),
            expires_at=close(self.now.date()).isoformat(),
        )
        self.case = dict(
            symbol="EXM",
            case_family="earnings",
            horizon="1d",
            scenarios={
                k: dict(
                    target_price=px,
                    horizon="one session",
                    capital_comparison_eligible=True,
                )
                for k, px in (("base", 14), ("bear", 9))
            },
            native_terms=self.terms,
            eligible_for_simulated_entry=True,
            thesis="Sealed original investment decision",
            citations=[
                {
                    "title": "Sealed native capital decision",
                    "available_at": (self.now - timedelta(minutes=3)).isoformat(),
                }
            ],
        )
        self.packet = dict(
            slot="synthetic-slot",
            sealed_at=(self.now - timedelta(minutes=1)).isoformat(),
            research={"opportunities": [self.case]},
        )

    def assess(self, *, confirm=lambda *args: True, **kwargs):
        return accelerated.assess(
            self.home,
            self.packet,
            self.b.account,
            execution.status(self.home),
            self.now,
            self.b.quote,
            clock=lambda: self.now,
            confirm=confirm,
            **kwargs,
        )

    def cycle(self, intent=None, **kwargs):
        return execution.cycle(
            self.home, self.b, intent, self.rules, now=lambda: self.now, **kwargs
        )

    def ticket(self, ident="one", symbol="EXM", strategy=accelerated.RULE, **terms):
        return decision(
            self.now,
            ident,
            symbol,
            **(dict(strategy=strategy, quantity=1, limit_price="10") | terms),
        )

    def test_household_only_gate_excluded_in_experiment_but_preserved_in_formal(self):
        self.terms.update(
            cancel_conditions=[
                "Skip on material adverse evidence or any failed strategy/data/risk gate.",
                "Skip if current holdings, complete order inventory or execution funds differ from the recorded inputs.",
            ],
            sizing_basis="original_units_cap_and_independent_shadow_cash_or_owned_units",
        )
        self.packet["research"]["production_publication_at"] = self.packet["sealed_at"]
        self.packet["resolution"] = {
            "cases": [{k: self.case[k] for k in ("symbol", "case_family", "horizon")}]
        }
        self.packet["portfolio"] = {
            "accounts": {
                "moomoo": dict(
                    complete_positions=True,
                    nav_reconciles=True,
                    as_of=self.now.isoformat(),
                    holdings=[],
                    settled_cash="292.40",
                )
            }
        }
        self.b.account.update(
            nav="292.65",
            settled_cash="292.40",
            reported_settled_cash="292.40",
            cash_buying_power="292.40",
        )
        evidence = self.home / "sealed-native-source"
        evidence.write_bytes(b"fixture")
        cap = dict(
            source_bindings={evidence.name: sha256(b"fixture").hexdigest()},
            _verified_member="fixture",
            global_blockers=[
                "household_chase_ledger_requires_reconciliation",
                "household_chase_marks_unverified",
                "shared_account_values_unverified",
            ],
        )
        publication = (None, cap, self.packet["sealed_at"])
        source = {"EXM": {"status": "PROPOSED", "implementation": self.terms}}
        with (
            patch.object(native_forward.live_source, "RUNTIME", self.home),
            patch.object(
                native_forward.live_source, "publication", return_value=publication
            ),
            patch.object(
                native_forward.registry,
                "audit",
                return_value=({"status": "verified"}, source),
            ),
        ):
            self.assertFalse(
                native_forward.confirm_native(
                    self.case, self.packet, self.now, self.b.account
                )
            )
            order = self.assess(confirm=None)["intents"][0]
            self.assertEqual(order["quantity"], 20)
            self.cycle(order)
            self.assertEqual(self.b.sent[0]["account_id"], self.b.account["account_id"])
            self.assertFalse(self.assess(confirm=None)["invalidated_orders"])

            cap["global_blockers"].append("market_gate_failed")
            self.assertTrue(self.assess(confirm=None)["invalidated_orders"])
            cap["global_blockers"].pop()
            self.b.account["reported_settled_cash"] = "19"
            self.assertTrue(self.assess(confirm=None)["invalidated_orders"])
            self.b.account["reported_settled_cash"] = "292.40"
            evidence.write_bytes(b"altered")
            self.assertTrue(self.assess(confirm=None)["invalidated_orders"])

    def test_real_decision_gate_then_sized_order_fee_and_separate_funded_ledgers(self):
        a = self.assess()
        self.assertTrue(a["controls_valid"])
        self.assertEqual(a["candidates"], 1)
        self.assertEqual(a["intents"][0]["quantity"], 1)
        self.assertEqual(
            a["intents"][0]["decided_at"], self.case["citations"][0]["available_at"]
        )
        first = self.cycle(a["intents"][0])
        self.assertEqual(first["accelerated"]["capital_usd"], "20.00")
        self.assertIsNone(first["capital_usd"])
        self.assertEqual(len(self.b.sent), 1)
        self.b.fill(0, 1, "9.93", ".17")
        self.cycle()
        duplicate = self.cycle(self.ticket("native1", strategy="A-only"))
        self.assertIn("different pilot sleeve", duplicate["last_check"]["reason"])
        self.assertFalse(self.assess()["intents"])
        self.b.account.update(settled_cash="80", cash_buying_power="80")
        regular = self.cycle(self.ticket("original", "YYY", strategy="A-only"))
        self.assertEqual(regular["capital_usd"], "15.85")
        self.assertEqual(regular["combined_capital_usd"], "35.85")
        self.assertEqual(regular["accelerated"]["cash_usd"], "9.90")
        self.assertEqual(regular["accelerated"]["fills"][0]["fee_usd"], "0.17")
        hold = self.cycle(self.ticket("unfunded", "ZZZ"))
        self.assertEqual(hold["last_check"]["status"], "suspended")
        self.assertEqual(len(self.b.sent), 2)
        foreign = self.cycle(
            self.ticket("bad_exit", strategy="A-only", side="sell", limit_price="9.9")
        )
        self.assertIn("another pilot strategy", foreign["last_check"]["reason"])
        self.assertEqual(len(self.b.sent), 2)

    def test_maximum_fee_inclusive_working_exposure_stop_and_drawdown(self):
        self.assertEqual(
            self.cycle(self.ticket(quantity=2))["last_check"]["status"], "suspended"
        )
        self.cycle(self.ticket())
        self.assertEqual(
            self.cycle(self.ticket("two", "YYY"))["last_check"]["status"], "suspended"
        )
        self.assertEqual(len(self.b.sent), 1)
        self.b.fill(0, 1, 10, ".1")
        self.b.quotes["EXM"].update(bid="7.50", ask="7.60")
        result = self.cycle()
        self.assertTrue(result["accelerated"]["purchase_suspension"])
        self.assertFalse(result["purchase_suspension"])
        self.b.account.update(settled_cash="80", cash_buying_power="80")
        self.cycle(self.ticket("original", "YYY", strategy="A-only"))
        self.assertEqual(len(self.b.sent), 2)
        self.cycle(self.ticket("exit", side="sell", limit_price="7.50"))
        self.b.fill(2, 1, "7.52", ".03")
        result = self.cycle()
        self.assertEqual(len(result["accelerated"]["fills"]), 2)
        self.assertEqual(result["accelerated"]["cash_usd"], "17.39")
        execution.stop(self.home)
        self.assertTrue(self.cycle()["emergency_stop"])
        self.assertIn(("synthetic", "SYN2"), self.b.cancelled)

    def test_missing_or_illustrative_payoff_cannot_authorize_expanded_native_buy(self):
        self.case["scenarios"]["base"]["capital_comparison_eligible"] = False
        checked = self.assess()
        self.assertFalse(checked["intents"])
        self.assertIn("adopted_base_and_downside", checked["reasons"][0])

    def test_sale_cannot_create_cash_debit_after_price_decline(self):
        self.cycle(self.ticket())
        self.b.fill(0, 1, 10, ".50")
        self.b.quotes["EXM"].update(bid=".5", ask=".51", fee_cap_usd="12")
        state = self.cycle(self.ticket("exit", side="sell", limit_price=".5"))
        self.assertEqual(
            state["last_check"]["reason"],
            "sale fee deficit exceeds available sleeve cash",
        )
        self.assertEqual(len(self.b.sent), 1)
        self.b.quotes["EXM"]["fee_cap_usd"] = "1"
        exit_state = self.cycle(self.ticket("exit", side="sell", limit_price=".5"))
        self.assertEqual(exit_state["last_check"]["status"], "broker_acknowledged")
        self.assertEqual(len(self.b.sent), 2)

    def test_original_cash_commitment_not_available_to_other_sleeve(self):
        self.b.account.update(settled_cash="15", cash_buying_power="15")
        self.cycle(self.ticket("original", strategy="A-only"))
        self.assertEqual(len(self.b.sent), 1)
        result = self.cycle(self.ticket("separate", "YYY"))
        self.assertEqual(result["last_check"]["status"], "suspended")
        self.assertIsNone(result["accelerated"]["capital_usd"])
        self.assertEqual(len(self.b.sent), 1)

    def test_unavailable_price_stale_packet_expensive_or_withdrawn_candidate(self):
        self.case["eligible_for_simulated_entry"] = False
        self.assertFalse(self.assess()["intents"])
        self.case["eligible_for_simulated_entry"] = True
        self.b.quotes["EXM"]["as_of"] = (self.now - timedelta(seconds=6)).isoformat()
        self.assertFalse(self.assess()["intents"])
        self.terms["limit_price"] = "290"
        self.assertIn("whole_share", self.assess()["reasons"][0])
        self.terms["limit_price"] = "10"
        self.b.quotes["EXM"].pop("as_of")
        self.cycle(self.assess()["intents"][0])
        self.assertFalse(self.assess()["invalidated_orders"])
        self.b.quotes["EXM"]["as_of"] = (self.now - timedelta(seconds=6)).isoformat()
        self.assertEqual(
            self.assess()["invalidated_orders"], {(accelerated.RULE, "native1")}
        )
        del self.b.quotes["EXM"]["as_of"]
        self.case["eligible_for_simulated_entry"] = False
        a = self.assess()
        self.assertEqual(a["invalidated_orders"], {(accelerated.RULE, "native1")})
        self.cycle(invalidated_orders=a["invalidated_orders"])
        self.assertEqual(self.b.cancelled, [("synthetic", "SYN1")])
        self.packet["sealed_at"] = (self.now - timedelta(hours=1)).isoformat()
        self.assertFalse(self.assess()["controls_valid"])
