"""Synthetic exchange/receipt clocks and provider errors; these are never live evidence."""

from datetime import datetime, timedelta
import json
import unittest
from unittest.mock import patch

from experiments.operational_integration.broker.transport import BrokerError
from .market import (
    TimedReader,
    classify_quote_permission,
    combo_quotes,
    contract_snapshots,
    provider_sessions,
)
from .market_hours import book_check, net_debit, next_open, validation
from .test_instruments import market

END = datetime.fromisoformat("2026-12-03T15:15:10+00:00")


def fixture(end=END, origin="fixture"):
    data = market()
    start = (end - timedelta(seconds=4)).isoformat()
    received = (end - timedelta(seconds=1)).isoformat()
    book = dict(
        bid=99,
        ask=100,
        bid_size=1,
        ask_size=2,
        venue="example",
        asof=start,
        available_at=received,
    )
    data.update(
        sample_started_at=start,
        completed_at=end.isoformat(),
        provenance=origin,
        request_telemetry={"successful_reads": 3},
    )
    data["assets"]["QQQ"].update(
        book=book,
        mark_basis="broker_snapshot_last_price",
        security_status="NORMAL",
        suspension=False,
    )
    options = data["options"]["QQQ"]
    for leg in options["legs"].values():
        leg.update(
            asof=start,
            received_at=received,
            snapshot_asof=start,
            security_status="NORMAL",
            suspension=False,
            firm_size_source=True,
            standard=True,
            fresh_at_completion=True,
        )
    options["combo"] = {"bid": 3.5, "ask": 4, "received_at": received}
    data["market_states"] = {
        s: {
            "state": "AFTERNOON",
            "date": int(end.strftime("%Y%m%d")),
            "received_at": received,
        }
        for s in ["QQQ", *(v["code"] for v in options["legs"].values())]
    }
    return data


class SessionValidationTests(unittest.TestCase):
    def test_current_separate_books_fixture_and_redaction(self):
        sample = fixture()
        actual = validation(sample, ["QQQ"], END)
        s = actual["subjects"][0]
        self.assertEqual(actual["status"], "fixture_regular_sample")
        self.assertEqual(actual["synchronized_vertical_count"], 1)
        self.assertTrue(s["complete_four_book_set"])
        self.assertTrue(s["greeks_iv_volume_open_interest"])
        self.assertEqual(s["leg_books"]["call"]["source_to_receipt_seconds"], 3)
        self.assertEqual(s["vertical_price_evidence"], "provider_net_indication")
        self.assertIsNone(s["provider_combo_exchange_at"])
        self.assertFalse(s["firm_atomic_quote_verified"])
        self.assertIsNone(s["material_economics_state"])
        for raw_field in ('"bid"', '"ask"', '"strike"', '"account_id"', "private-call"):
            self.assertNotIn(raw_field, json.dumps(actual))
        # Mixed component times remain separately inspectable even when all four pass.
        t = (END - timedelta(seconds=2)).isoformat()
        sample["options"]["QQQ"]["legs"]["call"]["asof"] = t
        self.assertEqual(
            validation(sample, ["QQQ"], END)["subjects"][0][
                "vertical_source_span_seconds"
            ],
            2,
        )

    def test_exchange_age_causality_price_size_and_missing_legs(self):
        original = fixture()["options"]["QQQ"]["legs"]["call"]
        for fields, status in (
            ({"asof": (END - timedelta(seconds=5)).isoformat()}, "fresh"),
            (
                {"asof": (END - timedelta(seconds=5, microseconds=1)).isoformat()},
                "stale",
            ),
            ({"asof": END.isoformat()}, "clock_order_failed"),
            (
                {"received_at": (END + timedelta(microseconds=1)).isoformat()},
                "clock_order_failed",
            ),
            ({"asof": "yesterday"}, "invalid_clock"),
            ({"firm_size_source": False}, "missing_venue_book"),
            ({"ask": original["bid"] - 0.1}, "invalid_two_sided_book"),
            ({"bid_size": 0.5}, "insufficient_contract_size"),
        ):
            with self.subTest(status=status, fields=list(fields)):
                self.assertEqual(
                    book_check(original | fields, END, option=True)["status"], status
                )
        sample = fixture()
        del sample["options"]["QQQ"]["legs"]["put"]
        r = validation(sample, ["QQQ"], END)["subjects"][0]
        self.assertTrue(r["synchronized_underlying_and_vertical"])
        self.assertFalse(r["complete_four_book_set"])
        self.assertFalse(r["complete_standard_contract_terms"])
        self.assertFalse(r["greeks_iv_volume_open_interest"])
        del sample["options"]["QQQ"]["legs"]["higher_call"]
        self.assertFalse(
            validation(sample, ["QQQ"], END)["subjects"][0][
                "synchronized_underlying_and_vertical"
            ]
        )

    def test_calendar_fixtures_cannot_create_a_real_regular_observation(self):
        for end, status, next_day in (
            ("2026-12-02T23:00:00+00:00", "pending_regular_session", "2026-12-03"),
            ("2026-12-03T14:30:02+00:00", "regular_sample_unavailable", "2026-12-04"),
            ("2026-12-24T18:00:01+00:00", "pending_regular_session", "2026-12-28"),
            ("2026-12-25T15:00:00+00:00", "pending_regular_session", "2026-12-28"),
        ):
            dt = datetime.fromisoformat(end)
            sample = fixture(dt)
            actual = validation(sample, ["QQQ"], dt)
            self.assertEqual(actual["status"], status)
            self.assertEqual(actual["synchronized_vertical_count"], 0)
            self.assertTrue(next_open(dt).startswith(next_day))
            self.assertIsNone(actual["subjects"][0]["material_economics_state"])
        self.assertTrue(next_open("2026-12-03T14:29:59Z").startswith("2026-12-03"))

    def test_broad_economics_only_on_synchronized_authenticated_route(self):
        # Exercise the live predicate with synthetic records; no I/O and no durable writes.
        sample = fixture(origin="authenticated_mcp")
        actual = validation(sample, ["QQQ"], END)
        self.assertEqual(actual["status"], "regular_sample_observed")
        self.assertEqual(
            actual["subjects"][0]["material_economics_state"],
            {
                "vertical_debit_fraction_of_width": "25_to_75pct",
                "two_leg_width_fraction_of_strike_width": "above_5pct",
                "quote_basis": "synchronized_separate_venue_books_indicative",
            },
        )
        sample["assets"]["QQQ"]["book"]["asof"] = (
            END - timedelta(seconds=6)
        ).isoformat()
        actual = validation(sample, ["QQQ"], END)
        self.assertIsNone(actual["subjects"][0]["material_economics_state"])
        self.assertFalse(actual["subjects"][0]["synchronized_underlying_and_vertical"])
        sample["issues"]["QQQ/call_book"] = "permission_denied"
        sample["auth_status"] = "authentication_required"
        actual = validation(sample, ["QQQ"], END)
        self.assertEqual(
            actual["entitlement_observations"]["denied_reads"], ["QQQ/call_book"]
        )
        self.assertEqual(actual["status"], "regular_sample_unavailable")
        self.assertFalse(
            actual["entitlement_observations"][
                "opra_tier_or_consolidated_nbbo_verified"
            ]
        )

    def test_partial_batch_preserves_authorized_sibling_and_real_request_counts(self):
        groups = {"ETN": ["C1", "P1"], "CRM": ["C2", "P2"]}

        def sample(_, names):
            if len(names) == 4:
                raise BrokerError("partial_provider_response")
            if "C1" in names:
                raise BrokerError("permission_denied")
            return {name: {"received_at": "example"} for name in names}

        issues = {}
        with patch(
            "experiments.investment_intelligence.instruments.market.snapshot_batch",
            side_effect=sample,
        ) as reads:
            data, saved = contract_snapshots(None, groups, issues)
        self.assertEqual(reads.call_count, 3)
        self.assertEqual(set(data), {"C2", "P2"})
        self.assertEqual(saved, 0)
        self.assertEqual(issues["ETN/contract_snapshots"], "permission_denied")
        with patch(
            "experiments.investment_intelligence.instruments.market.snapshot_batch",
            return_value={"C1": {}, "C2": {}},
        ) as reads:
            _, saved = contract_snapshots(None, groups, {})
        self.assertEqual((reads.call_count, saved), (1, 1))
        for envelope, error in (
            ({"ret_code": -9}, "permission_denied"),
            ({"error": {"code": "permission_denied"}}, "permission_denied"),
            (
                {"s": "ok", "d": {"skipped": [{"reason": "unsupported"}]}},
                "partial_provider_response",
            ),
        ):
            with self.assertRaisesRegex(BrokerError, error):
                classify_quote_permission({"content": [{"text": json.dumps(envelope)}]})
        self.assertEqual(net_debit({"bid": -0.5, "ask": 3}, 10), 3)
        self.assertIsNone(net_debit({"bid": 4, "ask": 3}, 10))

    def test_combo_binding_survives_reordering_and_partial_entitlement(self):
        groups = {
            s: [
                {"code": "US." + s + "1", "side": "BUY", "quantity": 1},
                {"code": "US." + s + "2", "side": "SELL", "quantity": 1},
            ]
            for s in ("ETN", "CRM", "QQQ")
        }
        issues = {}

        def row(s, price, code=0):
            return {
                "legs": groups[s],
                "ask_price": price,
                "bid_price": price - 0.1,
                "rsp_code": code,
            }

        with patch(
            "experiments.investment_intelligence.instruments.market.list_read",
            return_value=("example", [row("QQQ", 1), row("ETN", 3), row("CRM", 2, -9)]),
        ) as fetch:
            data, saved = combo_quotes(None, groups, issues)
        self.assertEqual(fetch.call_count, 1)
        self.assertEqual((data["QQQ"]["ask"], data["ETN"]["ask"], saved), (1, 3, 2))
        self.assertEqual(issues, {"CRM/combo": "permission_denied"})
        with patch(
            "experiments.investment_intelligence.instruments.market.list_read",
            side_effect=[
                BrokerError("partial_provider_response"),
                ("a", [row("ETN", 3)]),
                BrokerError("permission_denied"),
                ("b", [row("QQQ", 1)]),
            ],
        ) as fetch:
            recovered, saved = combo_quotes(None, groups, {})
        self.assertEqual((fetch.call_count, saved, len(recovered)), (4, 0, 2))
        with patch(
            "experiments.investment_intelligence.instruments.market.list_read",
            return_value=("c", [row("ETN", 3), row("ETN", 3)]),
        ):
            data, _ = combo_quotes(None, groups, {})
        self.assertFalse(data)
        sample = fixture()
        sample["options"]["QQQ"]["legs"]["call"]["venue"] = "US"
        actual = validation(sample, ["QQQ"], END)["subjects"][0]
        self.assertFalse(actual["leg_books"]["call"]["individual_venue_identified"])
        self.assertFalse(actual["combo_realtime_read_permission_observed"])

    def test_halt_missing_or_future_provider_state_prevents_material_economics(self):
        for kind in ("halt", "prior_date", "closing", "later_receipt", "missing"):
            data = fixture(origin="authenticated_mcp")
            code = data["options"]["QQQ"]["legs"]["call"]["code"]
            if kind == "halt":
                data["options"]["QQQ"]["legs"]["call"]["suspension"] = True
            elif kind == "prior_date":
                data["market_states"][code]["date"] = 20261202
            elif kind == "closing":
                data["market_states"][code]["state"] = "CLOSED"
            elif kind == "later_receipt":
                data["market_states"][code]["received_at"] = (
                    END + timedelta(seconds=1)
                ).isoformat()
            else:
                del data["market_states"][code]
            actual = validation(data, ["QQQ"], END)["subjects"][0]
            self.assertTrue(actual["synchronized_underlying_and_vertical"])
            self.assertIsNone(actual["material_economics_state"], kind)

    def test_market_state_read_checks_origin_schema_and_symbol_binding(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        from .market import ORIGIN, SERVER

        params = {"code_list": {}, "is_contain_ba": {}}
        tool = "quote_market_state"
        row = {
            "code": "US.QQQ",
            "market_state": "AFTERNOON",
            "time_date": 20261203,
            "trade_section": [
                {
                    "begin_timestamp": int(END.timestamp()) - 60,
                    "end_timestamp": int(END.timestamp()) + 60,
                    "trade_section_type": 12,
                }
            ],
        }
        entry = {
            "httpOrigin": ORIGIN,
            "name": SERVER,
            "authStatus": "oAuth",
            "tools": {
                tool: {"inputSchema": {"properties": params, "required": ["code_list"]}}
            },
        }

        def connection(server, body):
            rpc = Mock()
            rpc.request.side_effect = [
                {"data": [server]},
                {"structuredContent": {"s": "ok", "d": {"market_state_list": body}}},
            ]
            return SimpleNamespace(
                rpc=rpc, tools=set(), auth_status="authenticated", thread="fixture"
            )

        conn = connection(entry, [row])
        with patch(
            "experiments.investment_intelligence.instruments.market.clock",
            return_value=END.isoformat(),
        ):
            read = TimedReader(conn)
            states = provider_sessions(read, ["QQQ"])
        self.assertTrue(states["QQQ"]["regular_section_active"])
        self.assertEqual(read.transport.attempts[tool], 1)
        for bad, code in (
            (
                entry | {"httpOrigin": "https://example.invalid"},
                "unverified_server_origin",
            ),
            (entry | {"tools": {}}, "missing_or_changed_market_state_tool"),
        ):
            conn = connection(bad, [row])
            with self.assertRaisesRegex(BrokerError, code):
                provider_sessions(TimedReader(conn), ["QQQ"])
            self.assertEqual(conn.rpc.request.call_count, 1)
        with self.assertRaisesRegex(BrokerError, "market_state_symbol_binding_failed"):
            provider_sessions(TimedReader(connection(entry, [row, row])), ["QQQ"])

    def test_owner_terminal_preserves_supplied_precision_and_raw_spread_is_transient(
        self,
    ):
        from datetime import UTC
        from . import build, persistable, render

        sample = fixture()
        sample["options"]["QQQ"]["combo"].update(
            bid=3.456789, ask=3.666677, bid_size=19, ask_size=21
        )
        sample["options"]["QQQ"]["legs"]["call"]["vega"] = 0.000461231
        with (
            patch("experiments.investment_intelligence.instruments.CodexMCP") as conn,
            patch(
                "experiments.investment_intelligence.instruments.collect",
                return_value=sample,
            ),
        ):
            conn.return_value.__enter__.return_value.auth_status = "authenticated"
            built = build(datetime.now(UTC), ["QQQ"])
        live = render(built)
        stored = persistable(built)
        for value in ("3.456789", "3.666677", "0.000461231"):
            self.assertIn(value, live)
            self.assertNotIn(value, render(stored))
            self.assertNotIn(value, json.dumps(stored))

    def test_retries_are_metered_and_short_circuited_deadline_is_not_a_request(self):
        class RetryOnce:
            tools = {"quote_market_snapshot"}
            auth_status = "authenticated"
            n = 0

            def call(self, tool, params):
                self.n += 1
                if self.n == 1:
                    raise BrokerError("throttled")
                return {"structuredContent": {"s": "ok", "d": []}}

        reader = TimedReader(RetryOnce())
        reader.sleep = lambda _: None
        reader.read("quote_market_snapshot", {"code_list": ["US.QQQ"]})
        self.assertEqual(sum(reader.transport.attempts.values()), 2)
        self.assertEqual(sum(reader.reads.values()), 1)
        self.assertEqual(sum(reader.successes.values()), 1)
        reader.deadline = 0
        with self.assertRaisesRegex(BrokerError, "sample_deadline"):
            reader.read("quote_market_snapshot", {"code_list": ["US.QQQ"]})
        self.assertEqual(sum(reader.transport.attempts.values()), 2)
