"""Point-in-time capture, economic deduplication, source binding and durable delivery."""

from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import os
import unittest

from experiments.operational_integration.operations import worker
from . import journal, publisher


def fixture(start, view):
    case = {
        "symbol": "TEST",
        "status": view.get("status", "defer"),
        "horizon": "multi-week",
        "decision_key": "thesis-v1",
        "thesis": "Demand must be confirmed.",
        "source_cutoff": start.isoformat(),
        "citations": [{"source": "fixture", "as_of": start.isoformat()}],
    }
    return {
        "portfolio": {"accounts": {}, "household": {}},
        "research": {"market": {}, "opportunities": [case]},
        "instruments": {"symbols": []},
        "instrument_symbols": ["TEST", "QQQ"],
        "allocation": {"alternatives": []},
        "frozen": {
            "shadow_sessions": 0,
            "shadow_fills": {},
            "nasdaq_sessions": 0,
            "nasdaq_fills": 0,
            "registry_decisions": 0,
            "sealed_outcomes": 0,
        },
        "detail_markdown": {
            name: "# Synthetic evidence\n" for name in publisher.DETAILS
        },
    }


class Publishing(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        os.chmod(self.home, 0o700)
        self.db = worker.open_store(self.home)
        self.addCleanup(self.db.close)
        self.at = journal.stamp("2026-12-03T14:35:00Z")

    def issue(self, at, **kw):
        def capture(a, v):
            return fixture(a, {"status": kw.get("status", "defer")})

        return publisher.scheduled(
            self.db,
            self.home,
            at,
            {},
            collector=capture,
            clock=lambda: at + timedelta(seconds=2),
            fail=kw.get("fail", lambda x: None),
        )

    def test_registration_calendar_and_late_start(self):
        self.assertIsNone(journal.slot("2026-12-02T15:00:00Z"))
        self.assertIsNone(journal.slot("2026-12-05T15:00:00Z"))
        self.assertIn("premarket", journal.slot("2026-12-03T13:40:00Z"))
        self.assertIn("regular", journal.slot("2026-12-03T15:01:00Z"))
        self.assertIn("postmarket", journal.slot("2026-12-24T18:01:00Z"))
        with self.assertRaises(ValueError):
            journal.slot("2026-12-03T15:00:00")

    def test_bundle_and_all_decisions_commit_together_and_restore(self):
        def stop(stage):
            if stage == "intelligence_after_commit":
                raise RuntimeError(stage)

        with self.assertRaises(RuntimeError):
            self.issue(self.at, fail=stop)

        def no_fetch(*args):
            self.fail("repeated slot fetched newer research")

        result = publisher.scheduled(
            self.db, self.home, self.at, {}, collector=no_fetch
        )
        self.assertEqual(result["status"], "already_published")
        self.assertTrue(Path(result["private_report"]).is_file())
        dest = Path(result["private_report"]).parent
        report = json.loads((dest / "report.json").read_bytes())
        self.assertEqual(report["observations"][0]["observation"], "initial")
        for filename in publisher.DETAILS:
            self.assertTrue((dest / filename).is_file())
        self.assertEqual(publisher.audit(self.db, self.home)["reports"], 1)
        (dest / "company-research.md").write_text("changed")
        with self.assertRaisesRegex(ValueError, "detail differs"):
            publisher.audit(self.db, self.home)

    def test_repeated_snapshot_and_return_to_prior_disposition(self):
        for i, state in enumerate(("defer", "defer", "reject", "defer")):
            self.issue(self.at + timedelta(minutes=30 * i), status=state)
        a = publisher.audit(self.db, self.home)
        self.assertEqual(
            (a["reports"], a["distinct_decisions"], a["monitoring_repeats"]), (4, 3, 1)
        )
        last = self.db.execute(
            "SELECT body FROM bundles ORDER BY rowid DESC LIMIT 1"
        ).fetchone()
        p = json.loads(last[0])
        self.assertEqual(
            p["period_quality"]["week"]["counts"],
            {"initial": 1, "monitor": 1, "revision": 2},
        )
        self.assertEqual(
            p["period_quality"]["month"]["decision_states"], {"defer": 2, "reject": 1}
        )

    def test_new_report_rolls_back_on_duplicate_subject(self):
        def repeated(a, v):
            p = fixture(a, v)
            p["research"]["opportunities"] *= 2
            return p

        with self.assertRaisesRegex(ValueError, "ambiguous"):
            publisher.scheduled(
                self.db,
                self.home,
                self.at,
                {},
                collector=repeated,
                clock=lambda: self.at,
            )
        self.assertEqual(
            self.db.execute("SELECT COUNT(*) FROM bundles").fetchone()[0], 0
        )
        self.assertEqual(
            self.db.execute("SELECT COUNT(*) FROM research_observations").fetchone()[0],
            0,
        )

    def test_future_source_clock_cannot_register_an_observation(self):
        def future(start, view):
            p = fixture(start, view)
            p["research"]["opportunities"][0]["source_cutoff"] = (
                start + timedelta(days=1)
            ).isoformat()
            return p

        with self.assertRaisesRegex(ValueError, "source cutoff"):
            publisher.scheduled(
                self.db, self.home, self.at, {}, collector=future, clock=lambda: self.at
            )
        self.assertEqual(
            self.db.execute("SELECT COUNT(*) FROM bundles").fetchone()[0], 0
        )

    def test_market_failure_keeps_available_research_with_visible_issue(self):
        def unavailable(start, view):
            p = fixture(start, view)
            p["instruments"] = {"scope": "broker_read_unavailable", "symbols": []}
            return p

        r = publisher.scheduled(
            self.db,
            self.home,
            self.at,
            {},
            collector=unavailable,
            clock=lambda: self.at,
        )
        self.assertTrue(r["market_read_unavailable"])
        self.assertTrue(Path(r["private_report"]).is_file())

    def test_rank_limits_quoted_sources(self):
        self.assertEqual(
            publisher.selected_symbols(
                {"instrument_symbols": ["CRM", "CRM", "ETN", "NDAQ", "QQQ"]}
            ),
            ["CRM", "ETN", "QQQ"],
        )
