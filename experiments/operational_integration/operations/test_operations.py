from datetime import timedelta
import fcntl
import json
import multiprocessing
import os
from pathlib import Path
import plistlib
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from experiments.phase_vi.shadow.common import ANCHOR, stamp
from experiments.phase_vi_hardening.reporting import fixtures
from experiments.phase_vi_hardening.reporting.evidence import evidence
from experiments.phase_vi_hardening.reporting.measures import assemble
from . import account_cadence, deploy, sources, worker

NOW = stamp("2026-12-02T15:35:00-05:00")


class Example:
    def __init__(self, at):
        self.now = at
        self.shadow = {"trail": {"valuation": [], "checkpoint": []}}

    def overview(self):
        return dict(
            as_of=self.now.isoformat(),
            shadow_events=1,
            shadow_sessions=0,
            shadow_simulated_fills={b: 0 for b in "ABCDE"},
            shadow_checkpoints={"20": "pending"},
            shadow_health=dict(status="ok", issues=[]),
            nasdaq=dict(
                sessions=0,
                simulated_primary_fills=0,
                last_session=None,
                checkpoints={},
                collector_checked_at=self.now.isoformat(),
                witness_checked_at=self.now.isoformat(),
            ),
            decisions=dict(
                decisions=1,
                outcomes=0,
                quality=[],
                checked_at=self.now.isoformat(),
                status="ok",
            ),
            broker=dict(auth_status="authenticated", recorded_at=self.now.isoformat()),
            calendar=sources.calendar(self.now),
            loaded={"shadow": True},
        )

    def report(self, kind, period, cut, checkpoint):
        # Exercise delivery using the public report schema from the existing synthetic fixture.
        from experiments.phase_vi_hardening.reporting.report import build

        with TemporaryDirectory() as tmp:
            home = Path(tmp)
            fixtures.make(home, "empty")
            r, _ = build(home, "weekly", self.now, fixture=True)
        r["frequency"] = kind
        return dict(
            kind=kind,
            cutoff=cut.isoformat(),
            portfolio=r,
            nasdaq=self.overview()["nasdaq"],
            recommendations=self.overview()["decisions"],
        )


def cycle(
    home, fail=lambda s: None, inputs=Example, notify=lambda *a, **kw: "fixture_local"
):
    return worker.run(
        home,
        clock=lambda: NOW,
        inputs=inputs,
        notify=notify,
        observe=lambda: dict(status="outside_window", economic_observations=0),
        refresh=lambda *a, **kw: {"discovery": "completed"},
        close_report=lambda *a, **kw: dict(status="pending_close"),
        fail=fail,
    )


def crashed(home):
    def die(stage):
        if stage == "between_formats":
            os._exit(23)

    cycle(home, die)


class Operations(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.store = self.root / "publisher"

    def test_process_crash_restart_and_exact_duplicate(self):
        child = multiprocessing.get_context("fork").Process(
            target=crashed, args=(self.store,)
        )
        child.start()
        child.join(12)
        self.assertEqual(child.exitcode, 23)
        first = cycle(self.store)
        self.assertEqual(first["reports"], 3)
        original = {
            p.relative_to(self.store): p.read_bytes()
            for p in (self.store / "reports").rglob("*")
            if p.is_file()
        }
        second = cycle(self.store)
        self.assertEqual(first, second)
        self.assertEqual(worker.audit(self.store)["reports_verified"], 3)
        self.assertEqual(
            original,
            {
                p.relative_to(self.store): p.read_bytes()
                for p in (self.store / "reports").rglob("*")
                if p.is_file()
            },
        )
        with (self.store / "publisher.lock").open("rb") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.assertEqual(cycle(self.store)["status"], "already_running")

    def test_local_notification_open_once_and_recovery(self):
        def unavailable(at):
            raise OSError("unavailable test source")

        events = []
        for _ in range(2):
            with self.assertRaises(OSError):
                cycle(
                    self.store,
                    inputs=unavailable,
                    notify=lambda *a, **kw: events.append(a) or "local",
                )
        self.assertEqual(events, [("reporting_cycle_failed", "opened")])
        ok = cycle(self.store, notify=lambda *a, **kw: events.append(a) or "local")
        self.assertEqual(ok["issues"], [])
        self.assertEqual(events[-1], ("reporting_cycle_failed", "resolved"))
        receipt = json.loads((self.store / "notifications/current.json").read_bytes())
        self.assertEqual(receipt["external_messages"], 0)
        self.assertEqual(len(list((self.store / "notifications").glob("0*.json"))), 2)

    def test_instrument_pnl_is_reconciled_and_checkpoint_plans(self):
        home = self.root / "source"
        fixtures.make(home, "original")
        at = stamp("2027-01-08T20:00:00-05:00")
        ev = evidence(home, at, fixture=True)
        r = assemble(ev, "monthly", ANCHOR, ANCHOR.replace(day=31), None)
        result = sources.instrument_pnl(ev, r, source_home=home, prospective=False)
        for b, z in result.items():
            self.assertAlmostEqual(
                z["portfolio_change"],
                sum(p["net"] for p in z["symbols"].values())
                + z["cash_and_funding"]
                + z["residual"],
            )
            self.assertAlmostEqual(
                z["residual"],
                r["books"][b]["engine_and_cash_pnl_usd"]["residual"],
                places=7,
            )
        self.assertIn("TQQQ", result["D"]["symbols"])
        obj = Example(at)
        obj.shadow = ev
        v = obj.overview()
        v["nasdaq"]["checkpoints"] = {
            "20": dict(status="sealed", sealed_at="2026-12-30T23:05:00Z")
        }
        slots = worker.planned(obj, v, at)
        for k in (
            "monthly/2026-12/final",
            "checkpoint/20",
            "nasdaq/20",
            "weekly/2026-11-30/final",
            "daily/2026-12-04/final",
        ):
            self.assertIn(k, slots)
        self.assertEqual(slots["checkpoint/20"][2], stamp("2026-12-31T23:05:00Z"))

    def test_account_anchor_overlap_and_retry(self):
        base = self.root / "broker"
        base.mkdir(mode=0o700)
        self.store.mkdir(mode=0o700)
        db = worker.open_store(self.store)
        self.addCleanup(db.close)

        def data(start, rows):
            return dict(
                complete_history=True,
                range_start_et=start,
                range_end_et="2026-12-02",
                accounts=[
                    dict(
                        account={"acc_id": "test"},
                        history={"account_orders_history": [{"rows": rows}]},
                    )
                ],
            )

        previous = data("2026-01-01", [{"order_id": "test-1", "status": "created"}])
        src = base / "accounts.json"
        src.write_bytes(worker.encoded(previous))
        src.chmod(0o600)
        called = []

        def fetch(args):
            called.append(args)
            folder = Path(args[args.index("--private-dir") + 1])
            start = args[args.index("--start") + 1]
            changed = [
                {"order_id": "test-1", "status": "created"},
                {"order_id": "test-1", "status": "filled"},
                {"order_id": "test-2", "status": "filled"},
            ]
            p = folder / "accounts.json"
            p.write_bytes(worker.encoded(data(start, changed)))
            p.chmod(0o600)
            return "completed"

        self.assertEqual(
            account_cadence.capture_accounts(db, NOW, fetch, root=base), "completed"
        )
        self.assertEqual(
            account_cadence.capture_accounts(db, NOW, fetch, root=base), "completed"
        )
        self.assertEqual(len(called), 1)
        self.assertEqual(src.read_bytes(), worker.encoded(previous))
        self.assertEqual(
            db.execute(
                "SELECT new_rows,overlap_rows,changed_rows FROM account_vintages WHERE role='rolling'"
            ).fetchone(),
            (1, 1, 1),
        )
        self.assertEqual(len(list((base / "scheduled/anchors").rglob("*.json"))), 1)

    def test_broker_pending_never_reads_and_auth_can_resume(self):
        self.store.mkdir(mode=0o700)
        db = worker.open_store(self.store)
        self.addCleanup(db.close)
        calls = []

        def call(args):
            calls.append(args)
            return "completed"

        with patch.object(
            worker,
            "authorization",
            return_value={"auth_status": "authentication_required"},
        ):
            r = worker.broker_cycle(db, NOW, call)
            self.assertEqual(calls, [["health"]])
            self.assertNotIn("account_sync", r)
        with (
            patch.object(worker, "UTCNOW", return_value=NOW),
            patch.object(
                worker,
                "authorization",
                return_value={
                    "auth_status": "authenticated",
                    "recorded_at": NOW.isoformat(),
                },
            ),
            patch.object(worker, "capture_accounts", return_value="completed"),
        ):
            worker.broker_cycle(db, NOW, call)
            worker.broker_cycle(db, NOW, call)
            self.assertEqual(calls.count(["quotes", "--symbol", "US.QQQ"]), 1)

    def test_discovery_retries_without_overwriting_failures_then_caches_success(self):
        self.store.mkdir(mode=0o700)
        db = worker.open_store(self.store)
        self.addCleanup(db.close)
        t = NOW.replace(minute=0)
        with patch.object(
            worker,
            "authorization",
            return_value={"auth_status": "authentication_required"},
        ):
            call = unittest.mock.Mock(
                side_effect=["unavailable", "unavailable", "completed"]
            )
            for minute, expected in ((0, 1), (4, 1), (5, 2), (14, 2), (15, 3), (25, 3)):
                worker.broker_cycle(db, t + timedelta(minutes=minute), call)
                self.assertEqual(call.call_count, expected)
        self.assertEqual(
            [r[0] for r in db.execute("SELECT result FROM broker_runs ORDER BY at")],
            ["unavailable", "unavailable", "completed"],
        )

    def test_premarket_alert_escalates_existing_auth_failure_once(self):
        self.store.mkdir(mode=0o700)
        db = worker.open_store(self.store)
        self.addCleanup(db.close)
        sent = []

        def notify(code, state, **content):
            sent.append((code, state, content))
            return "fixture"

        at = stamp("2026-12-04T02:00:00-05:00")
        codes = ["broker_authentication_required"]
        health = {"quote_book_as_of": "2026-12-03T15:59:00-05:00"}
        worker.alerts(db, self.store, codes, at, notify, health)
        worker.alerts(
            db, self.store, codes, at + timedelta(hours=6, minutes=30), notify, health
        )
        worker.alerts(
            db, self.store, codes, at + timedelta(hours=7, minutes=15), notify, health
        )
        self.assertEqual([r[0] for r in sent], [codes[0], worker.PREMARKET_ALERT])
        self.assertIn(
            "Renew the Equity Research Publisher read-only grant", sent[1][2]["message"]
        )
        self.assertIn("Dec 03 15:59 ET", sent[1][2]["message"])

    def test_market_session_alignment_and_authenticated_legacy_migration(self):
        config = deploy.job(self.store, self.store / "releases" / ("a" * 64))
        self.assertEqual(
            config["StartCalendarInterval"],
            [dict(Hour=h, Minute=m) for h, m in deploy.WALL_CLOCKS],
        )
        observed = [(t["Hour"], t["Minute"]) for t in config["StartCalendarInterval"]]
        self.assertEqual(len(observed), len(set(observed)))
        self.assertEqual(
            set(observed),
            {*[(m // 60, m % 60) for m in range(570, 961, 30)], (12, 46), (15, 46)},
        )
        previous = deploy.job(
            self.store, self.store, next(iter(deploy.TWO_CLOCK_RELEASES))
        )
        self.assertEqual(
            previous["StartCalendarInterval"],
            [dict(Hour=h, Minute=m) for h, m in deploy.SPECIAL_CLOCKS],
        )
        self.assertNotIn(
            "StartCalendarInterval",
            deploy.job(self.store, self.store, deploy.INITIAL_DEPLOY_SHA),
        )
        self.assertEqual(config["StartInterval"], 1800)
        trigger = '\nstream = com.apple.launchd.calendarinterval\nmonitor = UserEventAgent\ndescriptor = {\n"Minute" => 46\n"Hour" => %s\n}\n'
        self.assertEqual(
            deploy.loaded_clocks(trigger % 15 + trigger % 12), deploy.SPECIAL_CLOCKS
        )
        with self.assertRaisesRegex(ValueError, "trigger fields"):
            deploy.loaded_clocks((trigger % 15).replace('"Hour"', '"Weekday"'))
        self.assertEqual(deploy.loaded_clocks("run interval = 1800 seconds"), ())
        self.assertTrue(
            deploy.eastern_host(Path("/usr/share/zoneinfo/America/New_York"))
        )
        self.assertFalse(
            deploy.eastern_host(Path("/usr/share/zoneinfo/America/Los_Angeles"))
        )

    def test_diagnostic_status_is_allowlisted_and_failure_isolated(self):
        target = (
            "experiments.operational_integration.strategy.prospective.scheduled_status"
        )
        with patch(
            target,
            return_value=dict(
                status="not_due", economic_observations=0, private_derived=12
            ),
        ):
            self.assertEqual(
                worker.quote_observation(),
                dict(status="not_due", economic_observations=0),
            )
        with (
            patch.object(deploy, "eastern_host", return_value=False),
            patch(target) as reader,
        ):
            self.assertEqual(
                worker.quote_observation()["status"], "host_timezone_changed"
            )
            reader.assert_not_called()

        def broken():
            raise RuntimeError("private error detail")

        result = worker.run(
            self.store,
            clock=lambda: NOW,
            inputs=Example,
            refresh=lambda *a, **kw: {},
            observe=broken,
            close_report=lambda *a, **kw: dict(status="pending_close"),
            notify=lambda *a, **kw: "fixture",
        )
        self.assertEqual(result["reports"], 3)
        self.assertEqual(result["issues"], ["diagnostic_callback_failed"])
        raw = (self.store / "current.json").read_bytes()
        self.assertNotIn(b"private error detail", raw)
        self.assertEqual(cycle(self.store)["issues"], [])

    def test_duplicate_definition_refuses_before_loading(self):
        agents = self.root / "launch"
        agents.mkdir()
        p = agents / "other.plist"
        p.write_bytes(
            plistlib.dumps(
                dict(
                    Label="alias",
                    ProgramArguments=[
                        "python3",
                        "-m",
                        "experiments.operational_integration.operations.worker",
                    ],
                )
            )
        )
        with patch.object(
            deploy, "ctl", return_value=subprocess.CompletedProcess([], 113, "", "")
        ):
            with self.assertRaisesRegex(ValueError, "duplicate"):
                deploy.deploy(self.store, agents, self.store / "releases" / ("a" * 64))
        self.assertFalse((agents / (deploy.LABEL + ".plist")).exists())


if __name__ == "__main__":
    unittest.main()
