import importlib.util
import json
from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
spec = importlib.util.spec_from_file_location(
    "phase_v_account_audit", HERE / "audit.py"
)
loaded = importlib.util.module_from_spec(spec)
spec.loader.exec_module(loaded)
account_key_links = loaded.account_key_links
from archive import AX, E, PLANS, canonical


class FakeArchive:
    def __init__(self):
        record = {
            "plan_id": "abc",
            "version": 1,
            "ticker": "FAKE",
            "action": "hold",
            "recorded_at": "2020-10-08T12:00:00-04:00",
        }
        record["record_hash"] = canonical(record)
        leg = {
            "execution_id": "fill1",
            "ticker": "FAKE",
            "side": "sell",
            "order_status": "filled",
            "canonical_state_applied": "yes",
            "fill_date": "2020-10-05",
            "shares": "2",
            "fill_price": "10",
            "fees": "0",
        }
        self.data = {
            PLANS: {"records": [record]},
            AX + "confirmed_execution_report.csv": [leg],
            E + "daily_delivery_ledger.csv": [],
            "feedback_records.json": [
                {
                    "execution_id": "fill1",
                    "production_effect": True,
                    "stage": "applied",
                    "recorded_at": "2020-10-09T12:00:00-04:00",
                    "feedback": {"date": "2020-10-05"},
                    "plan": {
                        k: record[k] for k in ["plan_id", "version", "record_hash"]
                    },
                }
            ],
        }
        self.manifest = {}

    def obj(self, k):
        return self.data[k]

    def csv(self, k):
        return self.data[k]


class AccountVTests(unittest.TestCase):
    def test_after_fill_is_a_later_association(self):
        actual, rows = account_key_links(FakeArchive())
        self.assertEqual(len(actual), 1)
        self.assertEqual(rows[0]["binding_timing"], "after_fill")

    def test_matching_symbol_and_date_never_create_a_link(self):
        x = FakeArchive()
        x.data["feedback_records.json"][0].pop("plan")
        self.assertEqual(account_key_links(x)[1], [])

    def test_wrong_plan_hash_fails_closed(self):
        x = FakeArchive()
        x.data["feedback_records.json"][0]["plan"]["record_hash"] = "0" * 64
        with self.assertRaises(ValueError):
            account_key_links(x)

    def test_public_coverage_reconciles(self):
        c = json.loads((HERE / "coverage.json").read_text())
        self.assertEqual(
            c["unlinked_confirmed_fills"] + c["feedback_fill_ids_with_source_links"],
            c["historical_confirmed_fills"],
        )
        self.assertEqual(
            sum(c["link_chronology"].values()), c["feedback_fill_ids_with_source_links"]
        )
        self.assertEqual(c["coverage"]["phase_iii_daily_marks_preserved"], 42)
        self.assertEqual(c["prior_interval_rows_reproduced"], 13)
