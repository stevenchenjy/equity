import csv
import json
import sqlite3
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from _support import SCRIPT_DIR  # noqa: F401
import account_feedback_store as store
import daily_common as dc
from investment_plans import SCHEMA, evaluate_plans
import held_position_risk as risk
import test_account_feedback_store as feedback_fixture


class PostActionInventoryTests(unittest.TestCase):
    def setUp(self):
        self.owner = feedback_fixture.FeedbackTests()
        self.owner.setUp()
        self.addCleanup(self.owner.doCleanups)
        self.root = self.owner.root
        self.current = datetime.fromisoformat("2026-09-29T18:00:00-04:00")
        with patch.object(store,"datetime",wraps=datetime) as clock:
            clock.now.return_value = self.current
            self.owner.submit(self.owner.payload(ticker="XYZ", shares="2", amount="50"))
            self.owner.submit(self.owner.payload(ticker="ABC", shares="1", amount="100"))
        self.prices = [dict(ticker="XYZ", last_price="55", data_timestamp=self.current.isoformat(),
                       market_session_date="2026-09-29", data_quality_label="ok", data_source="fixture",
                       last_share_change_session="2026-09-22")]
        dc.atomic_write_csv(self.root / risk.MARKET, list(self.prices[0]), self.prices)
        dc.atomic_write_csv(self.root / risk.QUALITY, ["ticker","usable_for_scoring"], [{"ticker":"XYZ","usable_for_scoring":"yes"}])
        self.positions = dc.read_csv(self.root/store.POSITIONS)
        self.position = next(r for r in self.positions if r["ticker"]=="XYZ")
        self.orders = dc.read_json(self.root/store.ORDERS)

    def evaluate(self):
        return evaluate_plans({"schema_version": SCHEMA, "records": []}, self.positions,
                current=self.current, open_orders=self.orders, root=self.root)

    def test_zero_to_open_receipt_and_contiguous_history_support_inventory_only(self):
        context = self.evaluate()
        self.assertNotIn("account_held_share_units_unreconciled",context["global_blockers"])
        self.assertIn("corporate_action_share_units_require_reconciliation",context["ticker_blockers"]["XYZ"])
        self.assertIn("plan_unrecorded",context["ticker_blockers"]["XYZ"])
        p = next(r for r in context["plans"] if r["ticker"]=="XYZ")
        p["historical_order_draft"]={"side":"sell","type":"STOP","stop_price":"60","quantity":"2"}
        with patch.object(risk,"load_plan_context",return_value=context):
            report=risk.build({"market_gate":{"passed":True},"capital_decision":{"decisions":[]}},
                              root=self.root,current=self.current)
        row=next(r for r in report["holdings"] if r["ticker"]=="XYZ")
        self.assertEqual((row["basis_price_change_pct"],row["unrealized_change_usd"]), (10,10))
        self.assertIsNone(row["conditions"][0]["crossed_at_observation"])
        self.assertFalse(row["action_draft_available"])

    def test_corrupt_unapplied_and_incomplete_inputs_do_not_release_marks(self):
        for kind in ("missing_receipt","changed_basis","unapplied","old_fill","missing_transition"):
            with self.subTest(kind=kind):
                files=[self.root/store.POSITIONS,self.root/store.CONFIRMED,self.root/store.JOURNAL,self.root/risk.MARKET]
                prior=[p.read_bytes() for p in files]
                if kind=="missing_receipt":files[2].unlink()
                elif kind=="changed_basis":
                    row=dict(self.position, entry_price="49")
                    dc.atomic_write_csv(files[0], self.positions[0].keys(), [row if x["ticker"]=="XYZ" else x for x in self.positions])
                elif kind=="unapplied":
                    rows=dc.read_csv(files[1])
                    for row in rows:
                        if row["ticker"]=="XYZ":row["canonical_state_applied"]="no"
                    dc.atomic_write_csv(files[1],list(rows[0]),rows)
                elif kind=="old_fill":
                    dc.atomic_write_csv(files[3], self.prices[0].keys(), [dict(self.prices[0],last_share_change_session="2026-09-29")])
                else:
                    with sqlite3.connect(files[2]) as db:
                        db.execute("delete from writes where rowid=(select max(rowid) from writes where path=?)",(store.POSITIONS,))
                self.assertIn("account_held_share_units_unreconciled",self.evaluate()["global_blockers"])
                for path,data in zip(files,prior):path.write_bytes(data)
