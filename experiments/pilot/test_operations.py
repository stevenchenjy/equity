from copy import deepcopy
from datetime import UTC, datetime, timedelta
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from experiments.pilot import operations, reporting
from experiments.phase_vi.shadow.common import written


class PilotOperations(unittest.TestCase):
    def test_current_sources_retry_only_when_an_authoritative_receipt_crosses_the_cutoff(
        self,
    ):
        from unittest.mock import Mock
        from experiments.operational_integration.operations import sources

        start = datetime(2026, 12, 3, 20, 28, 26, tzinfo=UTC)
        end = start + timedelta(seconds=3)
        view = dict(
            decisions={"checked_at": None, "status": None},
            nasdaq={"collector_checked_at": start, "witness_checked_at": start},
        )
        received = {
            "finished_utc": (end - timedelta(seconds=1)).isoformat(),
            "status": "ok",
            "input_and_price_errors": 0,
        }
        old, newer = Mock(), Mock()
        old.overview.return_value = view
        newer.overview.return_value = {"new": True}
        with TemporaryDirectory() as tmp:
            home = Path(tmp)
            (home / "EquityDecisionResearch").mkdir()
            path = home / "EquityDecisionResearch/last_attempt.json"
            for fields, current, repeat in [
                (received, end, True),
                ({**received, "status": "partial"}, end, False),
                ({**received, "input_and_price_errors": 1}, end, False),
                ({**received, "finished_utc": start.isoformat()}, end, False),
                (
                    {
                        **received,
                        "finished_utc": (end + timedelta(seconds=1)).isoformat(),
                    },
                    end,
                    False,
                ),
                (received, end + timedelta(hours=1), False),
            ]:
                written(path, json.dumps(fields).encode())
                load = Mock(side_effect=[old, newer])
                with patch.object(
                    sources,
                    "issues",
                    return_value=[
                        "broker_health_stale",
                        "decision_registry_stale_or_missing",
                    ],
                ):
                    at, data, v, retained = sources.current_inputs(
                        start, load, lambda: current, support=home
                    )
                self.assertEqual(load.call_count, 2 if repeat else 1)
                self.assertEqual(
                    (at, data, v),
                    (end, newer, {"new": True}) if repeat else (start, old, view),
                )
                self.assertEqual(retained, {"broker_health_stale"} if repeat else set())

    def test_routes_require_independent_evidence_and_clear_controls(self):
        frozen = dict(
            strategy_id="vi-B-equity-control-1",
            gates={"sessions_20": True, "completed_trades_5": True},
        )
        native = dict(
            strategy=dict(
                strategy_id="native-cash-limit-rth",
                gates=dict(
                    sessions_20=True,
                    completed_trades_5=False,
                    simulation_reconciled=True,
                    market_executable=True,
                ),
            ),
            status="observed",
        )
        controls = dict(
            critical_clear=True,
            account_current=True,
            broker_permissions=True,
            simulation_reconciled=True,
        )
        self.assertFalse(
            operations.gate_candidates(
                [deepcopy(frozen)], deepcopy(native), controls, []
            )
        )
        native["strategy"]["gates"]["completed_trades_5"] = True
        self.assertFalse(operations.gate_candidates([], deepcopy(native), controls, []))
        native["strategy"]["gates"] = dict.fromkeys(operations.LIVE_GATES, True)
        self.assertEqual(
            operations.gate_candidates(
                [deepcopy(frozen)], deepcopy(native), controls, []
            ),
            {"native-cash-limit-rth"},
        )
        self.assertFalse(
            operations.gate_candidates(
                [deepcopy(frozen)],
                deepcopy(native),
                controls,
                ["unresolved_accounting"],
            )
        )
        self.assertFalse(
            operations.gate_candidates(
                [deepcopy(frozen)],
                deepcopy(native),
                {**controls, "account_current": False},
                [],
            )
        )

    def test_prior_paper_fill_cannot_enable_own_live_order(self):
        t = datetime(2026, 12, 3, 15, tzinfo=UTC)
        row = dict(
            strategy_id="native-cash-limit-rth",
            gates=dict.fromkeys(
                (
                    "sessions_20",
                    "completed_trades_5",
                    "positive_after_costs",
                    "risk_matched_performance",
                    "drawdown_below_10pct",
                    "source_integrity",
                    "authorized_instruments",
                    "simulation_reconciled",
                ),
                True,
            ),
        )
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            self.assertEqual(operations.qualification_time(root, row, t), t.isoformat())
            self.assertEqual(
                operations.qualification_time(root, row, t + timedelta(days=1)),
                t.isoformat(),
            )
            row["gates"]["positive_after_costs"] = False
            self.assertIsNone(
                operations.qualification_time(root, row, t + timedelta(days=2))
            )
            row["gates"]["positive_after_costs"] = True
            self.assertEqual(
                operations.qualification_time(root, row, t + timedelta(days=3)),
                (t + timedelta(days=3)).isoformat(),
            )

    def test_after_hours_checks_the_new_release_and_fault_recovery(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            state = dict(orders=[], positions=[], emergency_stop=False)
            value = dict(at=datetime.now(UTC).isoformat(), execution=state)
            with (
                patch.object(operations, "rth", return_value=False),
                patch.object(operations, "evaluate", return_value=value) as evaluate,
                patch.object(operations, "markdown", return_value="Evidence"),
            ):
                self.assertEqual(
                    operations.scheduled(root, None, True, "a"), "evaluated"
                )
                self.assertEqual(
                    operations.scheduled(root, None, True, "a"),
                    "outside_hours_heartbeat_current",
                )
                self.assertEqual(
                    operations.scheduled(root, None, True, "b"), "evaluated"
                )
                written(root / "fault.json", b"{}")
                self.assertEqual(
                    operations.scheduled(root, None, True, "b"), "evaluated"
                )
                self.assertEqual(evaluate.call_count, 3)
                self.assertFalse((root / "fault.json").exists())

    def test_after_hours_monitor_checks_new_publisher_recovery_on_next_tick(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            reports = root / "reports"
            reports.mkdir(mode=0o700)
            now = datetime.now(UTC)
            state = dict(orders=[], positions=[], emergency_stop=False)
            prior = dict(
                at=(now - timedelta(minutes=2)).isoformat(),
                execution=state,
                issues=["broker_authentication_required"],
                service_release="a",
            )
            written(root / "current.json", json.dumps(prior).encode())
            attempt = dict(
                status="ok",
                finished_at=(now - timedelta(minutes=1)).isoformat(),
                issues=["investment_market_read_unavailable"],
            )
            with (
                patch.object(operations.deploy, "HOME", reports),
                patch.object(operations, "rth", return_value=False),
                patch.object(
                    operations,
                    "evaluate",
                    return_value=dict(
                        at=now.isoformat(),
                        execution=state,
                        issues=[],
                    ),
                ) as evaluate,
                patch.object(operations, "markdown", return_value="Evidence"),
            ):
                written(reports / "last_attempt.json", json.dumps(attempt).encode())
                self.assertEqual(
                    operations.scheduled(root, None, True, "a"),
                    "outside_hours_heartbeat_current",
                )
                self.assertFalse(evaluate.called)
                attempt["issues"] = []
                written(reports / "last_attempt.json", json.dumps(attempt).encode())
                self.assertEqual(
                    operations.scheduled(root, None, True, "a"), "evaluated"
                )
                evaluate.assert_called_once()

    def test_accelerated_dispatch_and_report_leave_strategy_qualification_independent(
        self,
    ):
        from contextlib import ExitStack
        from . import accelerated, broker_auth, execution, native_forward, signals
        from .test_execution import SimulatedBroker, decision

        at = datetime(2026, 12, 3, 17, tzinfo=UTC)

        class FixedClock(datetime):
            @classmethod
            def now(cls, tz=UTC):
                return at.astimezone(tz)

        with TemporaryDirectory() as tmp, ExitStack() as stack:
            home = Path(tmp).resolve()
            broker = SimulatedBroker(at)
            broker.quotes["EXM"] = dict(bid="8.49", ask="8.50")
            broker.account.update(cash_usd="85", withdrawable_usd="85")
            ticket = decision(
                at, strategy=accelerated.RULE, quantity=1, limit_price="8.50"
            )
            trial = dict(
                status="current_authorizable_native_decision",
                candidates=1,
                intents=[ticket],
                limit_usd="290.00",
                reasons=[],
                controls_valid=True,
                invalidated_orders=set(),
            )
            for obj, name, value in (
                (broker_auth, "credential", {}),
                (operations.sources, "issues", []),
                (operations.sources, "Inputs", unittest.mock.MagicMock()),
                (native_forward, "observe", None),
                (accelerated, "assess", trial),
            ):
                stack.enter_context(patch.object(obj, name, return_value=value))
            stack.enter_context(patch.object(operations, "datetime", FixedClock))
            stack.enter_context(patch.object(execution, "datetime", FixedClock))
            stack.enter_context(
                patch.object(
                    operations.readiness,
                    "evaluate",
                    side_effect=lambda *a, **k: {
                        "strategies": [{"strategy_id": "frozen", "gates": {}}]
                    },
                )
            )
            packet = {
                "slot": "example",
                "research": {
                    "opportunities": [{"status": "eligible"}],
                    "discovery_inputs": {
                        "global_native_blockers": [
                            "household_chase_marks_unverified",
                            "shared_account_values_unverified",
                            "market_gate_failed",
                        ]
                    },
                },
            }
            with patch.object(
                operations,
                "latest_research",
                return_value=(packet, ["accounting_failure"]),
            ):
                failed = operations.evaluate(home, at, broker, True)
                self.assertFalse(broker.sent)
                self.assertEqual(failed["accelerated_pilot"]["dispatchable_intents"], 0)
            with patch.object(operations, "latest_research", return_value=(packet, [])):
                paused = operations.evaluate(home, at, broker, True)
                self.assertFalse(broker.sent)
                self.assertEqual(
                    paused["entry_review_blocks"],
                    {ticket["decision_id"]: "missing_review"},
                )
                self.assertEqual(
                    paused["execution"]["last_check"]["status"], "monitoring"
                )
                scanner_order = ticket | {
                    "decision_id": "quant-example",
                    "signal": {"profile": "example"},
                }
                with (
                    TemporaryDirectory() as scanner_tmp,
                    patch.object(
                        signals,
                        "assess",
                        return_value=dict(
                            invalid=set(),
                            intents=[scanner_order],
                            current=True,
                            reasons=[],
                            candidates=[],
                            status="positive_executable_decision",
                        ),
                    ),
                ):
                    scanner_broker = SimulatedBroker(at)
                    scanner_broker.quotes["EXM"] = broker.quotes["EXM"]
                    scanner_broker.account.update(cash_usd="85", withdrawable_usd="85")
                    independent = operations.evaluate(
                        Path(scanner_tmp).resolve(), at, scanner_broker, True
                    )
                    self.assertEqual(
                        independent["scanner_pilot"]["dispatchable_intents"], 1
                    )
                    self.assertEqual(
                        [o["decision_id"] for o in scanner_broker.sent],
                        ["quant-example"],
                    )
                packet["live_entry_reviews"] = {ticket["decision_id"]: "completed"}
                funded = operations.evaluate(home, at, broker, True)
            self.assertEqual(funded["eligible_strategies"], [])
            self.assertEqual(
                [r["strategy_id"] for r in funded["strategies"]], ["frozen"]
            )
            self.assertEqual(funded["accelerated_pilot"]["dispatchable_intents"], 1)
            self.assertEqual(
                funded["accelerated_pilot"]["source_restrictions"],
                ["market_gate_failed"],
            )
            self.assertEqual(
                funded["accelerated_pilot"]["household_source_diagnostics"],
                [
                    "household_chase_marks_unverified",
                    "shared_account_values_unverified",
                ],
            )
            self.assertEqual(len(broker.sent), 1)
            self.assertEqual(
                funded["execution"]["accelerated"]["capital_usd"], "290.00"
            )
            written(home / "current.json", json.dumps(funded).encode())
            summary = reporting.summary(at, home)
            self.assertEqual(summary["accelerated"]["orders"], 1)
            self.assertEqual(summary["eligible"], [])

    def test_pending_research_withdraws_only_the_affected_purchase_and_keeps_exit(self):
        buy = dict(side="buy", strategy="one", decision_id="under_review")
        other = dict(side="buy", strategy="two", decision_id="ready")
        sell = dict(side="sell", strategy="one", decision_id="exit")
        orders = [
            dict(buy, status="working"),
            dict(other, status="acknowledged"),
            dict(sell, status="working"),
            dict(buy, decision_id="historical", status="filled"),
        ]
        actions, issues, revoked = operations.reviewed_actions(
            [buy, other, sell],
            orders,
            {"under_review": "waiting_for_allowance", "ready": "completed"},
        )
        self.assertEqual(actions, [other, sell])
        self.assertEqual(issues, {"under_review": "waiting_for_allowance"})
        self.assertEqual(revoked, {("one", "under_review")})

    def test_hashes_stale_time_and_future_source(self):
        at = datetime(2026, 12, 3, 15, tzinfo=UTC)
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            item = dict(
                slot="intelligence/2026-12-03/regular-1000", sealed_at=at.isoformat()
            )
            current = json.dumps({"issues": []}).encode()
            written(root / "current.json", current)
            written(
                root / "last_attempt.json",
                json.dumps(
                    {
                        "finished_at": at.isoformat(),
                        "status": "ok",
                        "current_json_sha256": sha256(current).hexdigest(),
                    }
                ).encode(),
            )
            with sqlite3.connect(root / "deliveries.sqlite3") as db:
                db.execute("CREATE TABLE bundles (slot,body,sha,asof,published)")
                body = json.dumps(item).encode()
                db.execute(
                    "INSERT INTO bundles VALUES(?,?,?,?,1)",
                    (item["slot"], body, sha256(body).hexdigest(), at.isoformat()),
                )
            self.assertEqual(operations.latest_research(root, at), (item, []))
            with self.assertRaises(ValueError):
                operations.latest_research(root, at + timedelta(hours=2))
            written(root / "current.json", b"{}")
            with self.assertRaises(ValueError):
                operations.latest_research(root, at)

    def test_owner_report_shows_real_fees_exposure_and_stale_health(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            t = datetime(2026, 12, 3, 15, tzinfo=UTC)
            state = dict(
                orders=[],
                fills=[
                    dict(
                        at=t.isoformat(),
                        symbol="XYZ",
                        quantity="2",
                        fee_usd="0.38",
                        price="20",
                        position_shares_after_fill="2",
                        position_value_at_fill_price_usd="40",
                        rationale="sealed limit",
                    )
                ],
                positions=[],
                mark=None,
                emergency_stop=False,
            )
            note = dict(
                at=t.isoformat(),
                strategies=[],
                eligible_strategies=[],
                execution=state,
                broker_permissions=True,
                account_current=True,
                issues=[],
            )
            self.assertIn("fees 0.38 USD", operations.markdown(note))
            self.assertIn("position value at fill 40 USD", operations.markdown(note))
            written(root / "current.json", json.dumps(note).encode())
            view = reporting.summary(t, root)
            self.assertEqual(view["fills"], 1)
            self.assertIsNone(view["simulation"])
            simulated = dict(
                status="verified",
                decision_entry_count=0,
                report_path=str(root / "simulation.md"),
            )
            body = "\n".join(reporting.lines(dict(view, simulation=simulated)))
            self.assertIn("held $290 in cash", body)
            self.assertIn(str(root / "simulation.md"), body)
            self.assertIn(
                "stale", reporting.summary(t + timedelta(hours=1), root)["status"]
            )
            written(root / "fault.json", b"{}")
            self.assertIn("failed", reporting.summary(t, root)["status"])
