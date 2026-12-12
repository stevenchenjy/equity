"""Gross cash and available funds must reconcile to the same complete buy inventory."""
from copy import deepcopy
from datetime import timedelta
from hashlib import sha256
import json
import unittest
from unittest.mock import patch

import test_household_planning as fixtures
import household_planning as hp
from record_household_planning import record


class HouseholdCommitmentTests(unittest.TestCase):
    def setUp(self):
        fixture = fixtures.HouseholdPlanningTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        self.root, self.write = fixture.root, fixture.write
        self.now = fixtures.NOW
        self.stamp = (self.now - timedelta(minutes=5)).isoformat()
        self.observation = fixture.observation
        chase = self.observation["accounts"]["chase"]
        chase["source"].update(positions_and_balances_reported_asof_et=self.stamp,
                               order_status_reported_asof_et=self.stamp)
        chase["balances_usd"].update(committed_to_open_orders="60.00", cash_available_to_trade="40.00")
        self.write("05_risk_and_positions/current_account_state.local.json",
                   {"cash_available": 100, "last_updated": self.stamp})
        self.source = "06_execution_records/dashboard_feedback.local/observations/example.json"
        self.write(self.source, dict(observed_at=self.stamp, feedback=dict(
            status="account", cash="100.00", date=self.stamp[:10], account_observed=True, inventory_complete=True,
            holdings=[dict(ticker="ABC", shares=2)], no_open_orders=False, orders_match=True,
            observed_order_ids=["first", "second"])))
        row = dict(order_id="first", ticker="XYZ", side="buy", status="open", order_type="LIMIT",
                   time_in_force="DAY", session_date=self.stamp[:10], quantity=2, remaining_quantity=2,
                   limit_price=20)
        orders = [row, dict(row, order_id="second", quantity=1, remaining_quantity=1)]
        self.inventory = dict(schema_version="phase5r_open_orders_v1", orders=orders, complete=True,
            as_of=self.stamp, current_inventory_observation=dict(
                as_of=self.stamp, complete=True, orders_shown=deepcopy(orders),
                source=dict(path=self.source, sha256=sha256((self.root/self.source).read_bytes()).hexdigest())))

    def stage(self):
        self.write("05_risk_and_positions/current_open_orders.local.json", self.inventory)
        raw = json.dumps(self.observation).encode()
        digest = sha256(raw).hexdigest()
        source = hp.SOURCE_DIR / (digest + ".json")
        (self.root / source).write_bytes(raw)
        proposal = dict(schema_version="equity_household_planning_input_v1", observed_at=self.now.isoformat(),
                        external_assets_usd="500.00", broker_observation_sha256=digest,
                        broker_observation_path=str(source))
        self.write(hp.MANIFEST, proposal)
        return proposal, self.root / source

    def test_complete_same_day_cash_bridge_is_planning_only_and_writer_checks_it(self):
        args = self.stage()
        scope = hp.planning_context(self.root, self.now)
        self.assertTrue(scope["chase_ledger_matches"])
        self.assertEqual(scope["household_total_usd"], "950.00")
        hp.validate_archive(scope, self.now)
        (self.root / hp.MANIFEST).unlink()
        with patch("record_household_planning.now_et", return_value=self.now):
            self.assertEqual(record(self.root, "assets", *args)["mode"], "preview")
            self.assertFalse((self.root / hp.MANIFEST).exists())
            (self.root / self.source).write_text("{}")
            with self.assertRaisesRegex(ValueError, "must reconcile"):
                record(self.root, "assets", *args)

    def test_rejects_unverified_or_conflicting_commitments(self):
        for case in ("incomplete", "missing_ticket", "different_price", "duplicate", "wrong_commitment",
                     "different_gross", "unbounded", "old", "future", "tampered_source", "trading_cash_only"):
            with self.subTest(case=case):
                original = deepcopy(self.inventory), deepcopy(self.observation)
                observed = self.inventory["current_inventory_observation"]
                cash = self.observation["accounts"]["chase"]["balances_usd"]
                if case == "incomplete": self.inventory["complete"] = False
                if case == "missing_ticket": observed["orders_shown"].pop()
                if case == "different_price": observed["orders_shown"][0]["limit_price"] = 19
                if case == "duplicate": observed["orders_shown"][0]["order_id"] = "second"
                if case == "wrong_commitment": cash["committed_to_open_orders"] = 59
                if case == "different_gross": cash.update(cash_available_to_trade=41, committed_to_open_orders=59)
                if case == "unbounded": self.inventory["orders"][0]["limit_price"] = None
                if case == "old": self.observation["accounts"]["chase"]["source"]["order_status_reported_asof_et"] = fixtures.PREVIOUS
                if case == "future": observed["as_of"] = (self.now + timedelta(hours=1)).isoformat()
                if case == "tampered_source": observed["source"]["sha256"] = "0"*64
                if case == "trading_cash_only": cash["cash_available_to_trade"] = 100
                self.stage()
                self.assertFalse(hp.planning_context(self.root, self.now)["chase_ledger_matches"])
                self.inventory, self.observation = original

    def test_same_rows_cannot_renew_an_old_inventory(self):
        self.stage()
        self.assertFalse(hp.planning_context(self.root, self.now + timedelta(days=1))["chase_ledger_matches"])

    def test_matching_aggregate_alone_cannot_replace_the_account_observation(self):
        original = json.loads((self.root / self.source).read_bytes())
        for mismatch in (dict(cash=40), dict(holdings=[]), dict(observed_order_ids=["other", "second"]),
                         dict(inventory_complete=False), dict(orders_match=False)):
            with self.subTest(mismatch=mismatch):
                self.write(self.source, dict(original, feedback={**original["feedback"], **mismatch}))
                digest = sha256((self.root / self.source).read_bytes()).hexdigest()
                self.inventory["current_inventory_observation"]["source"]["sha256"] = digest
                self.stage()
                self.assertFalse(hp.planning_context(self.root, self.now)["chase_ledger_matches"])
