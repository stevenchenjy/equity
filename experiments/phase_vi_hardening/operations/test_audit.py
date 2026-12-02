from contextlib import closing
from datetime import datetime
import os
import shlex
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from .audit import (
    account_proof,
    registered_witness,
    pending_calendar_reviews,
    HOMES,
    REPO,
    install,
    role_for,
    sha,
    unique_schedule,
    ROLES,
    cadence_ok,
    loaded_arguments,
    calendar_descriptor,
)
from .storage import FILES, rollover, sizes


class Custody(unittest.TestCase):
    def test_recognizes_duplicate_command_alias_and_secondary_witness(self):
        self.assertEqual(
            role_for(
                "/user/EquityMultiHorizonResearch/releases/X/install.py _run collector"
            ),
            "portfolios",
        )
        self.assertEqual(
            role_for("python -m experiments.phase_vi.shadow.collector"), "portfolios"
        )
        self.assertEqual(
            role_for("/EquityNasdaqShadowWitness/releases/X/witness.py scheduled"),
            "witness",
        )
        self.assertIsNone(
            role_for("python /EquityDecisionResearch/releases/X/run.py verify")
        )
        self.assertIsNone(
            role_for(
                "python /EquityMultiHorizonResearch/releases/X/install.py _run audit"
            )
        )

    def test_witness_pins_entry_release_output_and_schedule(self):
        root = HOMES["witness"]
        digest = sha((REPO / "experiments/phase_iv/forward/witness.py").read_bytes())
        script = root / "releases" / digest / "witness.py"
        tokens = [
            "2,17,32,47",
            "*",
            "*",
            "*",
            "*",
            str(install.PYTHON.with_name("python3")),
            str(script),
            "scheduled",
            ">>",
            str(root / "cron.log"),
            "2>&1",
        ]
        tag = " # equity-research-phase-iv-nasdaq-witness"
        self.assertEqual(registered_witness(shlex.join(tokens) + tag), script)
        for idx, change in [
            (0, "0"),
            (5, "/other/interpreter"),
            (7, "verify"),
            (9, "/other/log"),
        ]:
            mutated = tokens.copy()
            mutated[idx] = change
            with self.assertRaises(ValueError):
                registered_witness(shlex.join(mutated) + tag)

    def test_calendar_maintenance_flags_release_deadline_in_exchange_timezone(self):
        def due(at):
            return sum(
                item["due"]
                for item in pending_calendar_reviews(
                    datetime.fromisoformat(at)
                ).values()
            )

        self.assertEqual(due("2028-11-09T03:00:00+00:00"), 0)
        self.assertEqual(due("2028-11-09T05:00:00+00:00"), 1)
        self.assertEqual(due("2028-12-29T05:00:00+00:00"), 2)

    def test_schedules_require_exactly_one_original_role(self):
        ready = {k: [v] for k, v in ROLES.items()} | {"witness": ["user_cron"]}
        self.assertTrue(unique_schedule(ready))
        self.assertFalse(unique_schedule(ready | {"health": []}))
        self.assertFalse(
            unique_schedule(ready | {"witness": ["user_cron", "another cron job"]})
        )
        self.assertFalse(
            unique_schedule(ready | {"portfolios": ["unrecognized label"]})
        )

    def test_equivalent_module_commands_and_frozen_cadence(self):
        for role, name, action in [
            ("account", "phase_iv.account.capture", ""),
            ("decisions", "phase_v.registry.run", "collect"),
            ("nasdaq", "phase_iii.forward.shadow", "collect"),
            ("witness", "phase_iv.forward.witness", "scheduled"),
        ]:
            self.assertEqual(
                role_for("python -m experiments." + name + " " + action), role
            )
        self.assertIsNone(
            role_for(
                "python -m experiments.phase_iv.account.capture --from-vintage original --state scratch"
            )
        )
        cfg = dict(RunAtLoad=True, StartInterval=900)
        self.assertTrue(cadence_ok("decisions", cfg, {"run interval = 900 seconds"}))
        self.assertFalse(
            cadence_ok(
                "decisions", dict(cfg, StartInterval=60), {"run interval = 60 seconds"}
            )
        )
        self.assertFalse(
            cadence_ok(
                "decisions", dict(cfg, KeepAlive=True), {"run interval = 900 seconds"}
            )
        )
        self.assertFalse(
            cadence_ok(
                "account",
                {
                    "RunAtLoad": True,
                    "StartCalendarInterval": {"Hour": 21, "Minute": 25},
                },
                set(),
            )
        )

    def test_loaded_arguments_preserve_order_and_all_calendar_restrictions(self):
        example = 'arguments = {\n /python\n /path with space\n _run\n health\n}\ndescriptor = {\n "Weekday" => 4\n}'
        self.assertEqual(
            loaded_arguments(example), ["/python", "/path with space", "_run", "health"]
        )
        self.assertEqual(calendar_descriptor(example), [['"Weekday" => 4']])
        with self.assertRaises(ValueError):
            loaded_arguments(example + example.replace("arguments", "\narguments"))

    def test_private_vintage_and_raw_hashes(self):
        with TemporaryDirectory() as raw:
            home = Path(raw)
            v = home / "vintages"
            v.mkdir()
            db = sqlite3.connect(home / "performance.sqlite3")
            data = b"synthetic blob"
            db.execute("create table blobs(hash text,body blob)")
            db.execute("insert into blobs values(?,?)", (sha(data), data))
            for name in (
                "baseline",
                "sources",
                "facts",
                "parsed",
                "snapshot_supplements",
            ):
                db.execute("create table " + name + "(value int)")
                db.execute("insert into " + name + " values(1)")
            db.execute("create table runs(checked_utc text)")
            db.execute("insert into runs values('2026-12-02T03:00:00Z')")
            db.commit()
            cp = v / "2026-12-01.sqlite3"
            with closing(sqlite3.connect(cp)) as dest:
                db.backup(dest)
            cp.with_suffix(".sha256").write_text(sha(cp.read_bytes()))
            at = datetime.fromisoformat("2026-12-02T20:00:00+00:00")
            check = lambda: account_proof(home, at, {"Hour": 21, "Minute": 25})
            self.assertTrue(check()["fresh"])
            db.execute("update facts set value=2")
            db.commit()
            with self.assertRaisesRegex(ValueError, "prefix"):
                check()
            db.execute("update blobs set body=?", (b"changed",))
            db.commit()
            with self.assertRaisesRegex(ValueError, "digest"):
                check()
            db.close()

    def test_retention_preserves_open_writer_and_protected_evidence(self):
        with TemporaryDirectory() as raw:
            home = Path(raw)
            for key in FILES:
                (home / key).mkdir()
            root = home / "EquityMultiHorizonResearch"
            ledger = root / "ledger.sqlite3"
            ledger.write_bytes(b"immutable")
            p = root / "collector.log"
            with p.open("wb") as running:
                running.write(b"original\n")
                running.flush()
                self.assertEqual(len(rollover(home, threshold=8)), 1)
                running.write(b"late from same writer\n")
            self.assertEqual(p.read_bytes(), b"")
            archived = list((root / "diagnostic-archives").glob("collector.log.*"))
            self.assertEqual(
                archived[0].read_bytes(), b"original\nlate from same writer\n"
            )
            self.assertEqual(ledger.read_bytes(), b"immutable")
            self.assertEqual(rollover(home, threshold=8), [])
            self.assertGreater(sizes(home)[0][root.name]["diagnostic_archive_bytes"], 0)

    def test_rollover_rejects_symlink_or_shared_inode(self):
        with TemporaryDirectory() as raw:
            home = Path(raw)
            for key in FILES:
                (home / key).mkdir()
            root = home / "EquityMultiHorizonResearch"
            p = root / "collector.log"
            record = root / "ledger.sqlite3"
            record.write_bytes(b"state")
            p.symlink_to(record)
            with self.assertRaisesRegex(ValueError, "symlink"):
                rollover(home, 1)
            p.unlink()
            os.link(record, p)
            with self.assertRaisesRegex(ValueError, "regular user-owned"):
                rollover(home, 1)
            self.assertEqual(record.read_bytes(), b"state")
