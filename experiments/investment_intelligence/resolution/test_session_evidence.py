"""Offline regular-session windows, original-order lineage, and immutable report receipts."""

from hashlib import sha256
import json
import sqlite3
import unittest

from experiments.operational_integration.operations.sources import (
    SPEC,
    nasdaq_execution_trace,
    shadow_activity,
)
from experiments.investment_intelligence.journal import slot
from .session_evidence import daily


def packet(at, *, end=None, origin=None, rows=None):
    end = end or at
    p = {"started_at": at, "sealed_at": end, "slot": slot(at)}
    if origin:
        subj = {
            "symbol": "QQQ",
            "leg_books": {"call": {"status": "fresh"}},
            "synchronized_underlying_and_vertical": True,
            "vertical_regular_session_confirmed": True,
            "vertical_reported_security_states_usable": True,
            "vertical_price_evidence": "provider_net_indication",
            "firm_atomic_quote_verified": False,
        }
        p["instruments"] = {
            "auth_status": "authenticated",
            "sample_started_at": at,
            "completed_at": end,
            "request_telemetry": {"successful_reads": 1},
            "market_hours_validation": {
                "provenance": origin,
                "status": "regular_sample_observed",
                "sample_within_session": True,
                "subjects": rows if rows is not None else [subj],
                "cutoff": end,
            },
        }
    return p


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.db.execute(
            "CREATE TABLE bundles (slot text,body blob,sha text,published int)"
        )
        self.addCleanup(self.db.close)

    def write(self, p, bad=False):
        raw = json.dumps(p).encode()
        self.db.execute(
            "INSERT INTO bundles VALUES (?,?,?,1)",
            (p["slot"], raw, "bad" if bad else sha256(raw).hexdigest()),
        )

    def test_pending_then_partial_regular_then_postmarket_and_following_day(self):
        before = daily(self.db, packet("2026-12-02T23:00:00Z"))
        self.assertEqual(
            before["december_3_validation"]["status"], "pending_regular_open"
        )
        denied = packet("2026-12-03T14:33:00Z")
        self.write(denied)
        new = packet("2026-12-03T15:04:00Z", origin="authenticated_mcp")
        r = daily(self.db, new)["current_session"]
        self.assertEqual(
            (
                r["regular_publications"],
                r["authenticated_regular_samples"],
                r["provider_confirmed_usable_verticals"],
                r["firm_atomic_quotes"],
            ),
            (2, 1, 1, 0),
        )
        self.write(new)
        for after in ("2026-12-03T22:31:00Z", "2026-12-04T14:11:00Z"):
            target = daily(self.db, packet(after))["december_3_validation"]
            self.assertEqual(target, r)
        # The current packet can also be read from the store during an independent audit.
        self.assertEqual(daily(self.db, new)["current_session"], r)

    def test_later_stale_set_preserves_earlier_success_and_missing_field_names(self):
        from experiments.investment_intelligence.instruments.market_hours import (
            missing_leg_fields,
        )
        from experiments.investment_intelligence.instruments.test_market_hours import (
            fixture,
        )

        m = fixture()
        leg = m["options"]["QQQ"]["legs"]["put"]
        leg.update(delta=0, vega=None, volume=0, open_interest=0)
        missing = missing_leg_fields(leg)
        self.assertIn("vega", missing)
        self.assertFalse({"volume", "open_interest", "delta"} & set(missing))
        self.assertIn("bid", missing_leg_fields(None))
        first = packet("2026-12-03T15:04:00Z", origin="authenticated_mcp")
        late = packet("2026-12-03T17:37:00Z", origin="authenticated_mcp")
        subj = late["instruments"]["market_hours_validation"]["subjects"][0]
        subj.update(
            synchronized_underlying_and_vertical=False,
            missing_fields_by_leg={"put": missing},
        )
        self.write(first)
        self.write(late)
        saved = daily(self.db, packet("2026-12-04T22:00:00Z"))["december_3_validation"]
        self.assertEqual(
            [s["provider_confirmed_usable_verticals"] for s in saved["sample_index"]],
            [1, 0],
        )
        self.assertEqual(saved["first_verified_slot"], first["slot"])
        self.assertEqual(
            saved["latest_verified_sample"]["subjects"][0]["missing_fields_by_leg"][
                "put"
            ],
            missing,
        )

    def test_denials_fixtures_future_seals_and_past_cutoffs_cannot_be_regular_evidence(
        self,
    ):
        p = packet("2026-12-03T14:43:00Z", origin="fixture")
        self.write(p)
        self.write(packet("2026-12-03T16:45:00Z", origin="authenticated_mcp", rows=[]))
        late = packet(
            "2026-12-03T17:08:00Z",
            end="2026-12-03T22:00:00Z",
            origin="authenticated_mcp",
        )
        self.write(late)
        r = daily(self.db, packet("2026-12-03T17:44:00Z"))["current_session"]
        self.assertEqual(
            (r["regular_publications"], r["authenticated_regular_samples"]), (3, 0)
        )
        self.assertEqual(r["status"], "regular_checks_without_verified_sample")
        with self.assertRaisesRegex(ValueError, "crosses"):
            daily(self.db, packet("2026-12-03T23:30:00Z"))
        self.db.execute("DELETE FROM bundles WHERE slot=?", (late["slot"],))
        self.assertEqual(
            daily(self.db, packet("2026-12-03T23:31:00Z"))["current_session"]["status"],
            "session_closed_without_verified_sample",
        )

    def test_sealed_digest_or_slot_swap_is_an_integrity_failure(self):
        self.write(packet("2026-12-03T15:03:00Z"), bad=True)
        with self.assertRaisesRegex(ValueError, "digest"):
            daily(self.db, packet("2026-12-03T22:00:00Z"))
        self.db.execute("DELETE FROM bundles")
        mismatch = packet("2026-12-04T15:03:00Z")
        mismatch["slot"] = slot("2026-12-03T15:03:00Z")
        self.write(mismatch)
        with self.assertRaisesRegex(ValueError, "window"):
            daily(self.db, packet("2026-12-07T22:00:00Z"))

    def test_primary_and_benchmark_fills_cannot_borrow_another_books_order(self):
        books = ["nasdaq_126", *SPEC["benchmarks"]]
        a = {
            "session": "2026-12-01",
            "sealed_utc": "2026-12-02T03:00:00Z",
            "accounts": {},
        }
        b = {
            "session": "2026-12-02",
            "sealed_utc": "2026-12-02T23:00:00Z",
            "accounts": {},
            "sources": {
                "QQQ": {"observed_utc": "2026-12-02T22:05:00Z", "sha256": "sample"}
            },
            "marks": {"QQQ": 100},
        }
        for name in books:
            a["accounts"][name] = {
                "orders": [],
                "executions": [],
                "signal": {"QQQ": 0.5},
            }
            b["accounts"][name] = {"orders": [], "executions": []}
        for name in ("nasdaq_126", "qqq"):
            oid = name + "/2026-12-01/QQQ"
            a["accounts"][name]["orders"].append(
                {"id": oid, "symbol": "QQQ", "eligible_close": b["session"]}
            )
            b["accounts"][name]["executions"].append(
                {
                    "symbol": "QQQ",
                    "order_id": oid,
                    "signal_date": a["session"],
                    "date": b["session"],
                    "side": "buy",
                    "observation_quality": "timely",
                    "mark": 100,
                    "units": 1,
                    "notional": 100,
                    "spread_cost": 1,
                    "slippage_cost": 1,
                    "commission": 1,
                    "transaction_cost": 3,
                }
            )
        result = nasdaq_execution_trace([a, b])
        self.assertEqual((result["primary_fills"], result["benchmark_fills"]), (1, 1))
        b["accounts"]["qqq"]["executions"][0]["order_id"] = a["accounts"]["nasdaq_126"][
            "orders"
        ][0]["id"]
        with self.assertRaisesRegex(ValueError, "lacks"):
            nasdaq_execution_trace([a, b])

    def test_real_status_layer_keeps_pending_simulated_requests_and_rejections_separate(
        self,
    ):
        dt = "2026-12-02T23:00:00Z"
        eligible = "2026-12-03T21:00:00Z"

        def order(b, key, status):
            return {
                "sealed_at": dt,
                "body": {
                    "book": b,
                    "request": {"id": key, "eligible_at": eligible},
                    "status": status,
                },
            }

        trail = {
            "fill": [],
            "assessment": [],
            "order": [order("A", "one", "accepted"), order("B", "two", "rejected")],
            "order_outcome": [],
            "valuation": [],
        }
        ev = {
            "trail": trail,
            "registration": {"portfolios": {"A": "A", "B": "B"}, "registered_at": dt},
            "collector": {},
        }
        x = shadow_activity(ev)["books"]
        self.assertEqual(x["A"]["next_order_eligible_at"], eligible)
        self.assertEqual(
            (x["B"]["order_states"], x["B"]["open_simulated_orders"]),
            ({"rejected": 1}, 0),
        )
        trail["order_outcome"].append(order("A", "one", "expired"))
        x = shadow_activity(ev)["books"]["A"]
        self.assertEqual(
            (x["orders"], x["open_simulated_orders"], x["order_states"]),
            (1, 0, {"expired": 1}),
        )
