"""Offline installation, recovery, source verification and scheduler boundary checks."""

from datetime import date, timedelta
import gzip
import json
from pathlib import Path
import plistlib
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from . import demo, health, install, journal, market
from .common import ANCHOR, clock, encode, written
from .collector import REGISTER_COMMIT

REPO = Path(__file__).resolve().parents[3]


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name) / "Application Support/example"
        self.agents = Path(self.tmp.name) / "LaunchAgents"
        self.data = {name: (REPO / name).read_bytes() for name in install.FILES}
        self.release = install.materialize(self.home, "a" * 40, self.data)

    def test_preflight_in_isolated_interpreter_and_manifest_tamper(self):
        done = subprocess.run(
            install.arguments(self.release, "preflight"),
            cwd="/",
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertEqual(json.loads(done.stdout)["release_id"], self.release.name)
        self.assertEqual(
            install.materialize(self.home, "b" * 40, self.data), self.release
        )
        (self.release / "experiments/phase_vi/risk/protocol.json").write_text("{}")
        with self.assertRaisesRegex(ValueError, "release file mismatch"):
            install.verify_release(self.release)

    def test_git_snapshot_rejects_uncommitted_runtime_file(self):
        name = "experiments/phase_v/registry/engine.py"
        with patch.object(install, "FILES", [name]):
            _, data = install.committed_files(REPO)
            self.assertEqual(data[name], self.data[name])
            with patch.object(install, "git", side_effect=[b"a" * 40, b"different"]):
                with self.assertRaisesRegex(ValueError, "uncommitted"):
                    install.committed_files(REPO)

    def test_service_ownership_idempotency_and_safe_stop(self):
        active = {}
        calls = []

        def fake(*args):
            calls.append(args)
            action, target, *extra = args
            if action == "print":
                label = target.rsplit("/", 1)[1]
                return subprocess.CompletedProcess(
                    args,
                    int(label not in active),
                    f"path = {active.get(label, '')}\n",
                    "",
                )
            if action == "bootstrap":
                path = Path(extra[0])
                active[plistlib.loads(path.read_bytes())["Label"]] = str(path)
            elif action == "bootout":
                del active[target.rsplit("/", 1)[1]]
            return subprocess.CompletedProcess(args, 0, "", "")

        with patch.object(install, "ctl", side_effect=fake):
            result = install.activate(self.home, self.agents, self.release)
            self.assertEqual(len(active), 2)
            self.assertTrue(all(r["loaded"] for r in result.values()))
            install.activate(self.home, self.agents, self.release)
            self.assertEqual(sum(a[0] == "bootstrap" for a in calls), 2)
            other = self.agents / "org.equity.research.existing.plist"
            other.write_bytes(b"unrelated service")
            evidence = self.home / "ledger.sqlite3"
            evidence.write_bytes(b"protected fixture")
            install.stop(self.home, self.agents)
            self.assertFalse(active)
            self.assertEqual(other.read_bytes(), b"unrelated service")
            self.assertEqual(evidence.read_bytes(), b"protected fixture")
            self.assertTrue(self.release.is_dir())
            foreign = self.agents / f"{install.LABELS['health']}.plist"
            foreign.write_bytes(
                plistlib.dumps({"WorkingDirectory": "/tmp", "Label": "different"})
            )
            with self.assertRaisesRegex(ValueError, "ownership"):
                install.activate(self.home, self.agents, self.release)
            self.assertFalse(active)


class HealthTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        (self.home / "run.lock").touch()
        self.registered = clock(ANCHOR, 12)
        self.now = clock(ANCHOR, 18, 10)
        self.db, _ = journal.start(
            self.home, self.registered.isoformat(), "prospective", REGISTER_COMMIT
        )
        self.addCleanup(self.db.close)
        journal.head(self.db, self.home)
        self.beat(self.registered)

    def beat(self, wall):
        info = journal.status(self.db)
        written(
            self.home / "last_ok.json",
            encode(dict(finished_utc=wall.isoformat(), **info)),
        )
        written(
            self.home / "last_attempt.json",
            encode(dict(status="ok", at=wall.isoformat())),
        )

    def save_close(self):
        packet = demo.make_packet(ANCHOR)
        packet["mode"] = "prospective"
        for s, source in packet["market"].items():
            bars = source["bars"]
            prices = [r["close"] for r in bars]
            raw = encode(
                {
                    "chart": {
                        "result": [
                            {
                                "meta": dict(
                                    symbol=s,
                                    currency="USD",
                                    instrumentType="ETF",
                                    exchangeTimezoneName="America/New_York",
                                    dataGranularity="1d",
                                ),
                                "timestamp": [
                                    int(
                                        clock(
                                            date.fromisoformat(r["date"]), 12
                                        ).timestamp()
                                    )
                                    for r in bars
                                ],
                                "indicators": {
                                    "quote": [
                                        {
                                            "close": prices,
                                            "volume": [2500000] * len(prices),
                                        }
                                    ],
                                    "adjclose": [{"adjclose": prices}],
                                },
                            }
                        ]
                    }
                }
            )
            record = market.facts(raw, s, ANCHOR, source["available_at"])
            packet["market"][s] = record
            written(
                self.home / "public_sources" / (record["sha256"] + ".json.gz"),
                gzip.compress(raw, mtime=0),
            )
        journal.take(self.db, "close/" + str(ANCHOR), packet)
        journal.head(self.db, self.home)
        self.beat(self.now)
        return packet

    def test_replay_public_sources_cache_and_forced_raw_revalidation(self):
        packet = self.save_close()
        result = health.check(self.home, now=self.now)
        self.assertEqual(result["status"], "ok", result)
        self.assertEqual(
            result["replay"]["market_receipt_references_verified"],
            len(packet["market"]),
        )
        written(self.home / "health.json", encode(result))
        self.assertEqual(
            health.check(self.home, now=self.now)["replay_mode"],
            "same_head_previously_verified",
        )
        target = packet["market"]["SPY"]["sha256"] + ".json.gz"
        (self.home / "public_sources" / target).write_bytes(gzip.compress(b"incorrect"))
        bad = health.check(self.home, now=self.now, force=True)
        self.assertEqual(bad["error"], "source receipt hash mismatch")

    def test_inception_then_calendar_grace_missed_session_and_stale_heartbeat(self):
        before = health.check(self.home, now=self.registered)
        self.assertEqual(before["status"], "ok", before)
        self.assertEqual(before["sessions"], 0)
        self.beat(self.now)
        pending = health.check(self.home, now=self.now)
        self.assertEqual(pending["pending_sessions"], [str(ANCHOR)])
        self.assertEqual(pending["status"], "ok")
        missed = health.check(self.home, now=self.now + timedelta(minutes=21))
        self.assertEqual(missed["missed_sessions"], [str(ANCHOR)])
        self.assertIn("missed_session", missed["issues"])
        stale = health.check(self.home, now=self.now + timedelta(hours=2))
        self.assertIn("stale_collector", stale["issues"])
        (self.home / "head.json").write_bytes(b'{"seq":1,"hash":"other"}')
        self.assertEqual(health.check(self.home, now=self.now)["status"], "failed")

    def test_failed_recent_collector_and_witness_preservation(self):
        self.save_close()
        written(
            self.home / "last_attempt.json",
            encode(dict(at=self.now.isoformat(), status="failed")),
        )
        original = (self.home / "head.json").read_bytes()
        check = health.check(self.home, now=self.now)
        self.assertIn("collector_last_attempt_failed", check["issues"])
        self.assertEqual((self.home / "head.json").read_bytes(), original)
        self.db.execute("UPDATE marks SET mark=1 WHERE symbol='SPY'")
        self.db.commit()
        self.assertIn(
            "independent replay differs",
            health.check(self.home, now=self.now, force=True)["error"],
        )


if __name__ == "__main__":
    unittest.main()
