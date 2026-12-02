"""Real opening receipt and synthetic interruption/late-observation tests."""

import copy
from datetime import timedelta
import hashlib
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import witness
from install_witness import desired, TAG

PARENT = Path(__file__).resolve().parents[2] / "phase_iii/forward"
sh = witness.registered(PARENT)
from test_shadow import fixture_sources


class WitnessTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.src = Path(cls.temp.name) / "src"
        shutil.copytree(PARENT / "receipts/initial", cls.src)
        (cls.src / "collector.lock").touch()
        anchor = sh.read_chain(cls.src)[0]
        inputs = [anchor["record"]]
        dates = sh.schedule()
        for i, d in enumerate(dates[1:], 1):
            stamp = sh.at(d, 18)
            if i == 9:  # observation acquired at the next open is late
                stamp = sh.at(dates[i + 1], 9, 30)
            sources = fixture_sources(cls.src, dates[i - 1], d, i, stamp)
            inputs.append(
                dict(session=str(d), sealed_utc=stamp.isoformat(), sources=sources)
            )
        cls.records = []
        parent = sh.SPEC_HASH
        for rec in sh.compile_records(cls.src, inputs):
            env = sh.envelope(rec, parent)
            cls.records.append(env)
            parent = env["sha256"]
        cls.now = sh.at(dates[-1], 20)

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def test_registered_calendar_real_anchor_and_checkpoint_recalculation(self):
        self.assertEqual(self.records[0]["sha256"], witness.ANCHOR_HASH)
        summary = witness.audit(self.records, sh, self.now)
        self.assertEqual(summary["sessions_after_anchor"], 126)
        self.assertEqual(
            summary["late_dates_including_anchor"], [str(sh.schedule()[9])]
        )
        self.assertGreater(summary["fills"]["nasdaq_126"], 0)
        self.assertEqual(summary["fills"]["cash"], 0)
        corrupt = copy.deepcopy(self.records)
        corrupt[-1]["record"]["accounts"]["nasdaq_126"]["checkpoint"][
            "excess_total_return"
        ]["qqq"] += 0.01
        with self.assertRaisesRegex(ValueError, "reconstruction mismatch"):
            witness.audit(corrupt, sh, self.now)

    def test_clock_and_fill_causality(self):
        with self.assertRaisesRegex(ValueError, "future seal"):
            witness.audit(self.records, sh, sh.REGISTERED)
        corrupt = copy.deepcopy(self.records[:2])
        corrupt[-1]["record"]["accounts"]["nasdaq_126"]["executions"][0][
            "order_id"
        ] = "unsealed"
        with self.assertRaisesRegex(ValueError, "unmatched"):
            witness.audit(corrupt, sh, self.now)

    def test_witness_replay_interrupted_copy_and_truncation(self):
        with tempfile.TemporaryDirectory() as td:
            private = Path(td)
            src = private / "src"
            shutil.copytree(self.src, src)
            dest = private / "copy"
            # Model a crash after copying only one of the opening market-source bodies.
            (dest / "sources").mkdir(parents=True)
            ref = (
                next(iter(self.records[0]["record"]["sources"].values()))["sha256"]
                + ".gz"
            )
            shutil.copy2(src / "sources" / ref, dest / "sources" / ref)
            one = witness.preserve(sh, src, dest, self.now)
            self.assertEqual(one["head"], witness.ANCHOR_HASH)
            two = self.records[1]
            path = src / "ledger" / (two["record"]["session"] + ".json")
            sh.atomic(path, sh.serialized(two), immutable=True)
            second = witness.preserve(sh, src, dest, self.now)
            self.assertEqual(second["head"], two["sha256"])
            self.assertEqual(second, witness.preserve(sh, src, dest, self.now))
            path.unlink()
            with self.assertRaisesRegex(ValueError, "shorter"):
                witness.preserve(sh, src, dest, self.now)

    def test_gui_absence_due_threshold_and_deduplication(self):
        due = sh.earliest(sh.schedule()[1])
        self.assertFalse(
            witness.due_for_takeover(sh, self.src, False, due - timedelta(seconds=1))
        )
        self.assertTrue(witness.due_for_takeover(sh, self.src, False, due))
        self.assertFalse(witness.due_for_takeover(sh, self.src, True, due))
        self.assertTrue(
            witness.due_for_takeover(sh, self.src, True, due + timedelta(minutes=45))
        )

    def test_logout_path_with_missing_then_available_source(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            state = root / "state"
            dest = root / "mirror"
            shutil.copytree(PARENT / "receipts/initial", state)
            (state / "collector.lock").touch()
            day = sh.schedule()[1]
            observed = sh.earliest(day) + timedelta(minutes=3)
            with (
                patch.object(witness, "ROOT", root),
                patch.object(witness, "DEST", dest),
                patch.object(witness, "SCRIPT_DIR", PARENT),
                patch.object(
                    witness.subprocess,
                    "run",
                    return_value=SimpleNamespace(returncode=3),
                ),
                patch.object(sh, "wall", return_value=observed),
            ):
                with patch.object(
                    sh, "fetch", side_effect=ConnectionError("missing market source")
                ):
                    with self.assertRaises(ConnectionError):
                        witness.run("scheduled")
                self.assertEqual(len(sh.read_chain(state)), 1)
                self.assertEqual(len(sh.read_chain(dest)), 1)
                with patch.object(
                    sh,
                    "fetch",
                    side_effect=lambda s, p, d: fixture_sources(s, p, d, 1, observed),
                ):
                    first = witness.run("scheduled")
                    again = witness.run("scheduled")
                self.assertTrue(first["used_frozen_collector"])
                self.assertFalse(again["used_frozen_collector"])
                self.assertEqual(first["fills"]["nasdaq_126"], 1)
                self.assertEqual(sh.read_chain(state), sh.read_chain(dest))

    def test_keep_adjacent_cron_jobs(self):
        adjacent = "# settings\n3 3 * * * /bin/true\n"
        entry = "2,17,32,47 * * * * /bin/true " + TAG
        table = desired(adjacent, entry)
        self.assertEqual(table, adjacent + entry + "\n")
        self.assertEqual(desired(table, entry), table)
        with self.assertRaises(ValueError):
            desired(table + entry + "\n", entry)
