import json
import sys
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from capture import (
    add_source,
    build,
    db_open,
    extract,
    insert,
    safe_root,
    sha,
    store_blob,
)
from measurement import (
    combined,
    covered,
    interval_result,
    measures,
    period_mwr,
    snapshot,
)
from sources import packet, statement_windows

A = "2025-01-02T16:00:00-05:00"
B = "2025-01-03T16:00:00-05:00"
C = "2025-01-06T16:00:00-05:00"


def account(k, at, nav):
    return snapshot(
        k,
        at,
        nav,
        nav - 40,
        [{"symbol": "DEMO", "units": 1, "value": 40, "basis": 35}],
        "after_close",
    )


def window(k, a=A, b=C):
    return {"account": k, "start": a, "end": b}


class AccountMeasurementTests(unittest.TestCase):
    def test_flow_adjustment_and_realized_basis(self):
        a, b = account("primary", A, 100), account("primary", C, 132)
        a.update(realized=7, basis_id="USD-YTD")
        b.update(realized=10, basis_id="USD-YTD")
        flow = {
            "account": "primary",
            "id": "D",
            "at": B,
            "amount": 20,
            "kind": "external",
            "pre_nav": 110,
        }
        o = measures(a, b, [flow])
        self.assertEqual(o["economic_pnl"], 12)
        self.assertAlmostEqual(o["twr"], 1.1 * 132 / 130 - 1)
        self.assertTrue(0.10 < o["mwr_period"] < 0.12)
        self.assertEqual(o["realized_period"], 3)
        self.assertEqual(o["unrealized_end"], 5)
        b["basis_id"] = "changed"
        self.assertIsNone(
            measures(a, b, [{k: v for k, v in flow.items() if k != "pre_nav"}])["twr"]
        )
        self.assertIsNone(measures(a, b, [])["realized_period"])

    def test_no_flows_absent_proof_and_date_only(self):
        a, b = account("primary", A, 100), account("primary", C, 102)
        self.assertFalse(covered(A, C, [window("primary", A, B)]))
        self.assertEqual(
            interval_result(a, b, [], [])["status"], "activity_coverage_missing"
        )
        o = interval_result(
            a, b, [], [window("primary", A, B), window("primary", B, C)]
        )
        self.assertAlmostEqual(o["twr"], 0.02)
        self.assertAlmostEqual(o["mwr_period"], 0.02)
        f = {"at": C, "amount": 1, "date_only": True}
        b["quality"] = "intraday"
        self.assertEqual(
            interval_result(a, b, [f], [window("primary")])["status"],
            "flow_endpoint_order_unverified",
        )
        self.assertIsNone(
            period_mwr(
                A,
                C,
                100,
                100,
                [
                    {"at": B, "amount": -500},
                    {"at": "2025-01-04T16:00:00-05:00", "amount": 300},
                ],
            )
        )

    def test_household_requires_all_accounts_transfer_ids_and_matching_signs(self):
        keys = ("primary", "secondary")
        a = {k: account(k, A, v) for k, v in zip(keys, [100, 100])}
        b = {k: account(k, C, v) for k, v in zip(keys, [75, 130])}
        w = {k: [window(k)] for k in keys}
        legs = [
            {
                "account": k,
                "at": B,
                "amount": v,
                "kind": "interaccount",
                "transfer_id": "t",
            }
            for k, v in zip(keys, [-25, 25])
        ]
        out = combined(a, b, legs, w, keys)
        self.assertEqual(out["external_flow"], 0)
        self.assertEqual(out["economic_pnl"], 5)
        self.assertAlmostEqual(out["twr"], 0.025)
        self.assertEqual(
            combined(a, b, legs[:1], w, keys)["status"], "unmatched_transfer"
        )
        self.assertEqual(
            combined(a, {"primary": b["primary"]}, [], w, keys)["status"],
            "missing_account_observations",
        )
        legs[0]["kind"] = "account_only"
        self.assertEqual(
            combined(a, b, legs, w, keys)["status"], "flow_type_unresolved"
        )
        b["secondary"]["at"] = B
        self.assertEqual(
            combined(a, b, [], w, keys)["status"], "valuation_times_differ"
        )

    def test_evidence_inbox_is_idempotent_and_conflicts_stay_visible(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = safe_root(Path(tmp))
            inbox = root / "inbox"
            inbox.mkdir()
            db = db_open(root)
            source = inbox / "source.txt"
            source.write_text("Example evidence")
            raw = {
                "schema": "performance-evidence-v1",
                "currency": "USD",
                "source": {"file": source.name, "sha256": sha(source.read_bytes())},
                "snapshots": [
                    {
                        "account": "primary",
                        "at": A,
                        "complete": True,
                        "quality": "after_close",
                        "nav": 100,
                        "cash": 60,
                        "positions": [
                            {"symbol": "A", "units": 1, "value": 40, "basis": 30}
                        ],
                    },
                    {
                        "account": "primary",
                        "at": C,
                        "complete": True,
                        "quality": "after_close",
                        "nav": 105,
                        "cash": 60,
                        "positions": [
                            {"symbol": "A", "units": 1, "value": 45, "basis": 30}
                        ],
                    },
                ],
                "windows": [
                    {
                        "account": "primary",
                        "start": A,
                        "end": C,
                        "all_external_and_interaccount_flows": True,
                        "flow_ids": [],
                    }
                ],
            }
            path = inbox / "p.json"
            path.write_text(json.dumps(raw))
            t = datetime.now(UTC)
            with db:
                self.assertTrue(add_source(db, "packet", path, root, inbox, t))
            self.assertFalse(add_source(db, "packet", path, root, inbox, t))
            self.assertAlmostEqual(build(db)[1][0]["twr"], 0.05)
            raw["flows"] = [
                {
                    "id": "bad",
                    "account": "primary",
                    "at": B,
                    "kind": "external",
                    "amount": 5,
                }
            ]
            path.write_text(json.dumps(raw))
            with self.assertRaises(ValueError), db:
                add_source(db, "packet", path, root, inbox, t)
            self.assertEqual(extract(db, "flows"), [])
            raw["source"]["sha256"] = "0" * 64
            path.write_text(json.dumps(raw))
            with self.assertRaises(ValueError), db:
                add_source(db, "packet", path, root, inbox, t)
            db.close()

    def test_benchmark_anchor_must_match(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = db_open(safe_root(Path(tmp)))
            h = store_blob(db, b"fixture")
            insert(db, {"benchmarks": [{"date": "2025-01-02", "level": 100}]}, h)
            bad = {
                "date": "2025-01-03",
                "level": 102,
                "previous_date": "2025-01-02",
                "previous_level": 90,
            }
            with self.assertRaises(ValueError):
                insert(db, {"benchmarks": [bad]}, h)
            bad["previous_level"] = 100
            insert(db, {"benchmarks": [bad]}, h)
            self.assertEqual(len(extract(db, "benchmarks")), 2)
            db.close()

    def test_statement_admits_verified_full_days_and_excludes_capture_day(self):
        with tempfile.TemporaryDirectory() as t:
            d = Path(t)
            activity = b"transaction_type,security_or_broker_code,broker_display_description,trade_date_et,amount_usd_displayed\nBNK,ACH,ACH PULL,2026-11-24,100\nBNK,ACH,ACH PULL,2026-11-27,20\nDBS,QACDS,SWEEP,2026-11-25,-50\n"
            (d / "act").write_bytes(activity)
            h = sha(activity)
            account = {
                "currency": "USD",
                "source": {
                    "positions_and_balances_reported_asof_et": "2026-11-27T15:00:00-05:00"
                },
                "positions": [],
                "balances_usd": {"account_value": "100", "cash_and_sweep_funds": "100"},
                "transactions": {
                    "filter": "All transactions",
                    "sha256": h,
                    "broker_reported_and_captured_row_count": 3,
                    "filter_coverage_start": "2026-11-24",
                    "filter_coverage_end": "2026-11-27",
                },
            }
            original = json.dumps({"accounts": {"chase": account}}).encode()
            (d / "obs").write_bytes(original)
            w = {
                "rows": 3,
                "first_date": "2026-11-24",
                "account_as_of": account["source"][
                    "positions_and_balances_reported_asof_et"
                ],
                "observation": {"path": "obs", "sha256": sha(original)},
                "activity": {"path": "act", "sha256": h},
            }
            result = statement_windows(d, {"windows": [w]}, lambda _: None)
            self.assertEqual([r["amount"] for r in result["flows"]], [100])
            self.assertEqual(result["windows"][0]["end"][:10], "2026-11-26")
            (d / "act").write_bytes(activity + b"extra")
            with self.assertRaises(ValueError):
                statement_windows(d, {"windows": [w]}, lambda _: None)

    def test_no_deposit_inference_from_nav_or_trading_cash(self):
        begin, end = account("primary", A, 100), account("primary", C, 150)
        result = interval_result(begin, end, [], [])
        for field in ["external_flow", "twr", "mwr_period"]:
            self.assertNotIn(field, result)

    def test_nav_failures(self):
        with self.assertRaises(ValueError):
            snapshot(
                "primary", A, 111, 60, [{"symbol": "X", "value": 40}], "after_close"
            )
        with self.assertRaises(ValueError):
            snapshot("primary", "2025-02-01", 100, 100, [], "intraday")
        with self.assertRaises(ValueError):
            packet({"schema": "bad"})


if __name__ == "__main__":
    unittest.main()
