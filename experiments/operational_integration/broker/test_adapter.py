import json
import unittest

from .adapter import Reader
from .transport import PARAMS, BrokerError


class Stub:
    tools = frozenset(PARAMS)
    auth_status = "authenticated"

    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def call(self, tool, args):
        self.calls.append((tool, args))
        return self.responses.pop(0)


def reply(payload):
    return {"content": [{"type": "text", "text": json.dumps(payload)}]}


class Contracts(unittest.TestCase):
    def test_expired_latches_and_preflight_denies_writes(self):
        transport = Stub([reply({"s": "error", "message": "invalid_token"})])
        adapter = Reader(transport)
        for tool in ["account_authorized_trd_accs", "quote_market_snapshot"]:
            with self.assertRaisesRegex(BrokerError, "authentication_required"):
                adapter.read(tool, {})
        for tool, args in [
            ("trading_order_place", {}),
            ("account_funds", {"unlock": True}),
        ]:
            with self.assertRaisesRegex(BrokerError, "outside_read_allowlist"):
                adapter.read(tool, args)
        self.assertEqual(len(transport.calls), 1)

    def test_rate_limit_and_retry_after(self):
        waits = []
        transport = Stub(
            [
                reply({"ret_code": -11, "ret_msg": "Retry-After: 3"}),
                reply({"ret_code": 0, "data": {}}),
            ]
        )
        reader = Reader(transport, sleep=waits.append)
        reader.read("quote_market_snapshot", {"code_list": ["US.X"]})
        self.assertEqual(waits, [3])
        self.assertEqual(len(transport.calls), 2)
        for code, message, expected in [
            (-12, "daily allowance", "quota_exhausted"),
            (-11, "Retry-After: 90", "throttled"),
            (403, "not entitled", "permission_denied"),
        ]:
            t = Stub([reply({"ret_code": code, "ret_msg": message})])
            r = Reader(t, sleep=waits.append)
            with self.assertRaisesRegex(BrokerError, expected):
                r.read("quote_market_snapshot", {})
            self.assertEqual(len(t.calls), 1)

    def test_cursor_and_exact_long_ids(self):
        row = {
            "deal_id": "9223372036854775807",
            "order_id": 9007199254740993,
            "create_time": 1780400000000123,
            "qty": "0.0001",
            "price": "5.01",
        }

        def page(done, cursor, records):
            return reply(
                {
                    "s": "ok",
                    "d": {
                        "order_fills": records,
                        "page_flag": cursor,
                        "completed": done,
                    },
                }
            )

        t = Stub([page(False, "next", [row]), page(True, "", [row])])
        out = Reader(t).paged("account_fills_history", {})
        self.assertEqual(len(out["rows"]), 1)
        self.assertEqual(out["duplicate_ids"], 1)
        self.assertEqual(out["rows"][0]["order_id"], "9007199254740993")
        self.assertTrue(out["rows"][0]["event_at_utc"].endswith("000123+00:00"))
        self.assertEqual(t.calls[1][1]["page_flag"], "next")
        for second, why in [
            (page(False, "next", [row]), "pagination_incomplete"),
            (page(True, "", [dict(row, qty="3")]), "conflicting_duplicate"),
        ]:
            with self.assertRaisesRegex(BrokerError, why):
                Reader(Stub([page(False, "next", [row]), second])).paged(
                    "account_fills_history", {}
                )
