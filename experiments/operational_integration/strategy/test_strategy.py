import hashlib
import unittest
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.operational_integration.broker.adapter import canonical
from experiments.phase_vi.engines.daily import evaluate_day
from experiments.phase_vi.engines.fixtures import CLOSE, DAY, market, profile
from experiments.phase_vi.execution.calendar_clock import stamp
from experiments.phase_vi.shadow import journal
from experiments.phase_vi.shadow.common import clock
from experiments.phase_vi_hardening.broker.fixtures import (
    AT,
    BASE,
    EXAMPLES,
    observations,
)
from experiments.phase_vi_hardening.broker.readiness import MockEvidence

from .lifecycle import ANCHOR, exercise, packet
from .live_diagnostic import classify_record
from .matched import ROUTES, archive, compare, route_path
from .preflight import decision_gate, gate
from .study import HERE, inherited_risk, replay


class FundedComparison(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = {(x["inventory"], x["route"]): x for x in compare()}

    def test_matched_clock_inventory_source_and_all_eight_alternatives(self):
        for shares in (80, 126):
            rows = [self.rows[shares, r] for r in ROUTES]
            self.assertEqual(
                len(
                    {
                        (
                            r["source_cutoff"],
                            r["eligible"],
                            r["start_nav"],
                            r["start_cash"],
                        )
                        for r in rows
                    }
                ),
                1,
            )
            for row in rows:
                self.assertEqual(row["monitored"][0]["positions"], {"SPY": shares})
                self.assertEqual(len(row["monitored"]), 7)
                self.assertEqual(row["eligible"], "2026-11-20T16:00:00-05:00")
                self.assertLess(stamp(row["source_cutoff"]), stamp(row["eligible"]))
            self.assertEqual(rows[-1]["nav_difference_vs_no_trade"], 0)
            for row in rows[:-1]:
                sensitivity = row["sizing_only_thousandth_share_control"][
                    "signed_qqq_beta_dollars"
                ]
                self.assertGreaterEqual(
                    abs(sensitivity) + 0.00001,
                    abs(row["requested_signed_qqq_beta_dollars"]),
                )
                self.assertLessEqual(
                    abs(sensitivity), row["target_qqq_beta_dollars"] + 0.00001
                )

    def test_positive_negative_and_proxy_hedge_exposures_and_costs(self):
        row = lambda k: self.rows[80, k]
        for k in ("ordinary", "margin", "leveraged_etf", "defined_risk_option"):
            self.assertGreater(row(k)["entry_incremental_qqq_beta_dollars"], 0)
        for k in ("hedge", "inverse_etf", "short"):
            self.assertLess(row(k)["entry_incremental_qqq_beta_dollars"], 0)
            self.assertLess(
                row(k)["monitored"][1]["linear_es95"],
                row("no_trade")["monitored"][1]["linear_es95"],
            )
        self.assertGreater(row("short")["monitored"][-1]["borrow"], 0)
        self.assertLess(
            abs(row("defined_risk_option")["requested_signed_qqq_beta_dollars"]),
            row("ordinary")["target_qqq_beta_dollars"],
        )
        self.assertNotEqual(
            row("hedge")["entry_incremental_net_delta_dollars"],
            row("hedge")["entry_incremental_qqq_beta_dollars"],
        )

    def test_borrow_only_if_cash_needed_and_rejected_cash_arm_preserved(self):
        ordinary, margin = (self.rows[80, k] for k in ("ordinary", "margin"))
        self.assertEqual(ordinary["horizon_nav"], margin["horizon_nav"])
        self.assertEqual(margin["monitored"][-1]["financing"], 0)
        tight = self.rows[126, "ordinary"]
        self.assertEqual(
            (tight["entry_status"], tight["entry_reason"]),
            ("rejected", "insufficient settled cash"),
        )
        self.assertEqual(tight["nav_difference_vs_no_trade"], 0)
        self.assertGreater(self.rows[126, "margin"]["monitored"][-1]["financing"], 0)

    def test_expiry_inventory_funding_and_causal_forced_reduction(self):
        opt = self.rows[80, "defined_risk_option"]
        events = opt["settlement_or_forced_events"]
        self.assertEqual(sum(e.get("delivered_quantity", 0) for e in events), 100)
        self.assertEqual(events[0]["at"], "2026-11-27T18:00:00+00:00")
        self.assertEqual(opt["monitored"][-2]["positions"]["QQQ"], 100)
        self.assertTrue(opt["monitored"][-2]["margin_call"])
        forced = [f for f in opt["fills"] if f["order_id"].startswith("@risk/")]
        self.assertEqual({x["symbol"] for x in forced}, {"QQQ", "SPY"})
        self.assertTrue(
            all(stamp(e["at"]) < stamp(f["at"]) for e in events for f in forced)
        )
        self.assertEqual(opt["monitored"][-1]["positions"], {})

    def test_terminal_price_does_not_change_order_sizing(self):
        days, history = archive()
        original = self.rows[80, "ordinary"]
        changed = [*days[:-1], {**days[-1], "QQQ": days[-1]["QQQ"] * 0.8}]
        test = route_path("ordinary", changed, history, holdings=80)
        self.assertEqual(test["requested_legs"], original["requested_legs"])
        self.assertNotEqual(test["horizon_nav"], original["horizon_nav"])

    def test_registered_profile_results_and_failed_stresses(self):
        risk = inherited_risk()
        self.assertEqual(len(risk["profiles"]), 14)
        self.assertTrue(all(r["breached"] for r in risk["profiles"]))
        severe = {r["scenario"]: r for r in risk["stress"]}
        self.assertTrue(severe["standalone_short_squeeze"]["insolvent"])
        self.assertLess(severe["standalone_short_squeeze"]["final_nav"], 0)
        self.assertTrue(severe["margin_gap_thin_exit"]["margin_call_outstanding"])
        self.assertTrue(severe["margin_gap"]["call_at_shock"])
        self.assertEqual(risk["early_assignment"][0]["delivered"], "100")

    def test_deterministic_artifacts(self):
        self.assertEqual(replay(HERE / "results", check=True), 3)


class SourceAdmission(unittest.TestCase):
    def test_each_complete_fixture_is_only_modeled_and_unavailable_is_never_priced(
        self,
    ):
        for req in [replace(BASE, route="ordinary"), *EXAMPLES]:
            with self.subTest(route=req.route):
                yes = gate(req, MockEvidence(observations(req)))
                self.assertEqual(yes["classification"], "modeled_feasible")
                self.assertIsNotNone(yes["entry_economics"])
                no = gate(req, MockEvidence([]))
                self.assertFalse(no["verified_executable_preflight"])
                self.assertFalse(no["filled"])
                self.assertTrue(no["blockers"])
                self.assertIsNone(no["entry_economics"])
        late = gate(replace(BASE, at="2026-12-02T16:30:00-05:00"), None)
        self.assertEqual(late["classification"], "unavailable")
        self.assertIsNone(late["entry_economics"])
        self.assertEqual(
            gate(replace(BASE, route="no_trade", quantity=0), None)["classification"],
            "no_trade",
        )

    def test_atomic_debit_drives_cost_and_limits(self):
        req = EXAMPLES[-2]
        given = observations(req)
        changed = [
            replace(o, value=4.0) if o.field == "combo_ask_debit" else o for o in given
        ]
        px = gate(req, MockEvidence(changed))["entry_economics"]
        self.assertEqual(px["entry_net_debit_including_fee"], 402.5)
        self.assertEqual(
            px["derivative_expiry_max_profit_before_exit_and_delivery_costs"], 597.5
        )
        self.assertEqual(px["opening_delta_dollars"], 3000)

    def test_ordinary_requires_account_fee_permission_depth_and_fresh_clock(self):
        req = replace(BASE, route="ordinary")
        given = observations(req)
        for field in (
            "read_only_grant",
            "research_use_and_retention",
            "available_cash_usd",
            "permission_ordinary",
            "bid",
            "ask_size",
            "fee_usd",
        ):
            report = gate(req, MockEvidence(o for o in given if o.field != field))
            self.assertTrue(report["blockers"])
            self.assertIsNone(report["entry_economics"])
        expired = [replace(o, valid_until=AT) for o in given]
        self.assertEqual(
            gate(req, MockEvidence(expired))["classification"], "unavailable"
        )

    def test_one_opportunity_version_clock_source_and_readonly_action(self):
        op = next(
            o
            for o in evaluate_day(DAY, CLOSE, CLOSE, market(), None, profile())
            if o["engine"] == "C"
        )
        at = "2026-12-03T10:00:00-05:00"
        req = replace(BASE, route="ordinary", decision_id=op["version_id"], at=at)
        reqs = {k: None for k in ROUTES}
        reqs["ordinary"] = req
        reader = MockEvidence(
            replace(
                o,
                asof=at,
                available_at=at,
                valid_until=(stamp(at) + timedelta(seconds=5)).isoformat(),
            )
            for o in observations(req)
        )
        rows = decision_gate(op, reqs, reader, current_version=op["version_id"])
        self.assertEqual(rows[0]["source_fit"], "same_direction")
        self.assertFalse(any(r["source_authorizes_simulated_route"] for r in rows))
        stale = decision_gate(op, reqs, reader, current_version="superseded")
        self.assertIn("invalidated", stale[0]["blockers"][0])
        reqs["short"] = replace(req, route="short", at="2026-12-03T10:00:01-05:00")
        with self.assertRaisesRegex(ValueError, "common"):
            decision_gate(op, reqs, reader, current_version=op["version_id"])

    def test_live_diagnostic_retains_provenance_and_rejects_stale_and_future_receipt(
        self,
    ):
        at = "2026-12-02T16:12:00-05:00"
        ms = int(stamp(at).timestamp() * 1000)
        book = {
            "exchange": "NASDAQ",
            "bid_flag": 1,
            "ask_flag": 1,
            "exchange_data_time_ms": ms,
            "order_volume_precision": 0,
            "bid_list": [{"price": 99, "volume": 7}],
            "ask_list": [{"price": 100, "volume": 8}],
        }
        record = {
            "tool": "quote_order_book",
            "provenance": "fixture",
            "received_at": at,
            "payload_sha256": "a" * 64,
            "data": [{"code": "US.QQQ", "books": [book]}],
        }
        record["data_sha256"] = hashlib.sha256(canonical(record["data"])).hexdigest()
        result = classify_record(record, "US.QQQ", decision_at=at)
        self.assertEqual(result["usable_venues_at_5s"], 1)
        self.assertEqual(result["provenance"], "fixture")
        self.assertNotIn("mark", result)
        self.assertIn("outside_regular", result["session"])
        self.assertEqual(result["simulated_fills"], 0)
        for offset in (6, -1):
            late = (stamp(at) + timedelta(seconds=offset)).isoformat()
            self.assertEqual(
                classify_record(record, "US.QQQ", decision_at=late)[
                    "usable_venues_at_5s"
                ],
                0,
            )


class Lifecycle(unittest.TestCase):
    def test_every_engine_has_linked_fills_all_five_books_marked(self):
        data = exercise()
        self.assertEqual({r["engine"] for r in data["connected_fills"]}, set("ABCD"))
        self.assertEqual(set(data["closing_nav"]), set("ABCDE"))
        self.assertEqual(
            set(data["dispositions"]), {"PROPOSED", "NO_ACTION", "REJECTED", "DEFERRED"}
        )
        self.assertLess(data["attribution_error_usd"], 0.00001)
        self.assertTrue(
            all(
                stamp(r["information_cutoff"]) < stamp(r["filled"])
                for r in data["connected_fills"]
            )
        )

    def test_native_invalidation_removes_original_fill_without_sell(self):
        result = exercise(invalidate=True)
        self.assertEqual(len(result["invalidations"]), 1)
        self.assertEqual(result["invalidations"][0]["book"], "B")
        self.assertFalse(any(r["engine"] == "B" for r in result["connected_fills"]))

    def test_transaction_failure_and_exact_once_retry(self):
        with TemporaryDirectory() as temp:
            db, _ = journal.start(
                Path(temp), clock(ANCHOR, 12).isoformat(), "synthetic", "04d84957"
            )
            try:
                p = packet(ANCHOR)

                def stop():
                    raise RuntimeError("injected interruption")

                with self.assertRaisesRegex(RuntimeError, "injected"):
                    journal.take(db, "example", p, crash=stop)
                self.assertIsNone(journal.row(db, "input", "example"))
                self.assertTrue(journal.take(db, "example", p))
                self.assertFalse(journal.take(db, "example", p))
                self.assertIsNotNone(journal.latest(db, "valuation"))
            finally:
                db.close()
