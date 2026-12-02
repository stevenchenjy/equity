from datetime import datetime, timedelta
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from experiments.operational_integration.broker.adapter import time_windows
from experiments.phase_vi.execution.calendar_clock import NY
from experiments.phase_vi_hardening.reporting import custody
from . import close_account as c

NOW = datetime(2026, 12, 2, 18, 5, tzinfo=NY)
FIRST = NOW.date().replace(month=11, day=1)
OK = {"account_sync": "completed"}


def sample(start, at, add=False):
    data = dict(
        schema_version=1,
        source="authenticated_mcp",
        history_market="US",
        complete_history=True,
        recorded_at=at.isoformat(),
        range_start_et=str(start),
        range_end_et=str(at.date()),
    )
    hist = {k: [] for k in c.HISTORY}
    for i, (lower, upper) in enumerate(time_windows(start, at.date(), at)):
        for k in c.HISTORY:
            value = dict(start_us=lower, end_us=upper, complete=True, rows=[])
            if (i == 0 and start == FIRST) or add:
                oid = "new" if add else "old"
                value["rows"] = [{"order_id": oid, "fixture": True}]
            hist[k].append(value)
    who = dict(
        account={"acc_id": "synthetic"},
        history=hist,
        order_fees={("new" if add else "old"): {"rows": {}}},
        funds=dict(received_at=at.isoformat()),
        positions=dict(received_at=at.isoformat()),
    )
    return {**data, "accounts": [who]}


class Interrupted(BaseException):
    pass


class CloseReports(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.calls = []
        self.anchor = c.raw(sample(FIRST, NOW.replace(hour=13)))
        h = sha256(self.anchor).hexdigest()
        dest = custody.private_directory(
            self.root, self.root / "scheduled/anchors/2026", create=True
        )
        custody.publish(dest / (h + ".json"), self.anchor, private=True)

    def fetch(self, args):
        self.calls.append("account")
        folder = Path(args[args.index("--private-dir") + 1])
        start = NOW.date().fromisoformat(args[args.index("--start") + 1])
        custody.publish(
            folder / "accounts.json", c.raw(sample(start, NOW, True)), private=True
        )
        return "completed"

    def marks(self, folder, at):
        self.calls.append("marks")
        p = folder / "accounts.json"
        values = c.private_json(p)
        self.assertEqual(values["full_history_start_et"], str(FIRST))
        self.assertEqual(
            values["full_history_anchor_sha256"], sha256(self.anchor).hexdigest()
        )
        self.assertEqual(len(values["accounts"][0]["history"][c.HISTORY[0]]), 2)
        self.assertEqual(set(values["accounts"][0]["order_fees"]), {"old", "new"})
        out = dict(
            accounts_sha256=sha256(p.read_bytes()).hexdigest(),
            covered_market_date="2026-12-02",
            accounts=[{"complete_position_values": True}],
        )
        custody.publish(folder / "account-marks.json", c.raw(out), private=True)

    def report(self, folder, dest, key):
        self.calls.append("report")
        out = custody.private_directory(self.root, dest / key, create=True)
        custody.publish(out / "REPORT.md", b"fixture account report\n", private=True)
        return out

    def run_at(self, at, report=None, fetch=None):
        return c.refresh(
            at,
            OK,
            fetch or self.fetch,
            root=self.root,
            marks=self.marks,
            report=report or self.report,
        )

    def test_due_gate_overlap_crash_replay_and_corruption(self):
        self.assertEqual(self.run_at(NOW.replace(hour=17))["status"], "pending_close")
        self.assertEqual(self.calls, [])

        def crash(folder, dest, key):
            self.report(folder, dest, key)
            raise Interrupted()

        with self.assertRaises(Interrupted):
            self.run_at(NOW, report=crash)
        r = self.run_at(NOW + timedelta(hours=1))
        self.assertEqual(r["status"], "completed")
        self.assertEqual(self.calls.count("account"), 1)
        before = list(self.calls)
        self.assertEqual(self.run_at(NOW + timedelta(hours=2)), r)
        self.assertEqual(self.calls, before)
        self.assertEqual(len(list((self.root / "scheduled/nav").rglob("REPORT.md"))), 1)
        Path(r["private_report"]).write_text("changed")
        with self.assertRaisesRegex(ValueError, "fingerprint"):
            self.run_at(NOW + timedelta(hours=2))

    def test_failures_retry_by_hour_and_reject_page_gaps(self):
        def bad(args):
            self.calls.append("failed_fetch")
            return "unavailable"

        self.assertEqual(
            self.run_at(NOW, fetch=bad)["status"], "account_report_unavailable"
        )
        self.run_at(NOW + timedelta(minutes=25), fetch=bad)
        self.assertEqual(self.calls, ["failed_fetch"])
        self.assertEqual(self.run_at(NOW + timedelta(hours=1))["status"], "completed")
        book = sample(FIRST, NOW)
        book["accounts"][0]["history"][c.HISTORY[0]][0]["start_us"] += 1
        with self.assertRaisesRegex(ValueError, "sections"):
            c.checked(book)
        nextday = NOW + timedelta(days=1)
        self.assertFalse(
            self.run_at(nextday.replace(hour=15))["previous_session_missing"]
        )
        self.assertTrue(
            self.run_at(nextday.replace(day=4, hour=15))["previous_session_missing"]
        )


if __name__ == "__main__":
    unittest.main()
