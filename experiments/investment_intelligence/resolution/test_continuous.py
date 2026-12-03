from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from ..research import live_source
from ..research.prices import stamp
from . import cases, eligibility, five_below


class ContinuousOperations(unittest.TestCase):
    def build(self, cutoff, tracked=()):
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            return live_source.build(
                cutoff,
                tracked_cases=tracked,
                runtime=root,
                cache=root,
                registry_home=root,
            )

    def test_discovery_is_timed_and_preserves_screening_slots(self):
        at = stamp(five_below.REVIEWED)
        before = self.build(at - timedelta(seconds=1))
        after = self.build(at)
        self.assertEqual(before["instrument_symbols"], after["instrument_symbols"])
        self.assertFalse(any(c["symbol"] == "FIVE" for c in before["opportunities"]))
        found = next(c for c in after["opportunities"] if c["symbol"] == "FIVE")
        self.assertEqual(found["source_cutoff"], at.isoformat())
        self.assertEqual(found["material_filing_accessions"], [five_below.ACCESSION])
        self.assertFalse(found["eligible_for_simulated_entry"])
        n = next(n for n in cases.resolve(after, at) if n["symbol"] == "FIVE")
        self.assertIn("20.85", n["valuation"])
        self.assertEqual(n["status"], "deferred")
        self.assertIn("20.58", n["valuation"])
        rows = eligibility.assess([n])["cases"]
        self.assertEqual(
            rows[0]["interpretation"], "quantified, testable investment uncertainty"
        )
        self.assertFalse(
            any(
                c["symbol"] == "FIVE"
                for c in self.build(at + timedelta(days=50))["opportunities"]
            )
        )

    def test_original_subject_survives_rank_rotation_without_copied_instructions(self):
        case = ("ETN", "operating_conversion", "1–4 quarters")
        p = self.build(stamp(five_below.REVIEWED), [case, case])
        kept = [
            c
            for c in p["opportunities"]
            if (c["symbol"], c["case_family"], c["horizon"]) == case
        ]
        self.assertEqual(len(kept), 1)
        self.assertFalse(kept[0]["eligible_for_simulated_entry"])
        self.assertFalse(kept[0].get("native_terms"))
