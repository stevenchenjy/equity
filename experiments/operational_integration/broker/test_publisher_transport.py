from io import BytesIO
import unittest
from unittest.mock import patch

from experiments.pilot import broker_auth
from .publisher_transport import PublisherMCP
from . import collect
from .transport import BrokerError


class PublisherTransportTests(unittest.TestCase):
    def test_grant_rejects_write_scope_and_changed_account(self):
        previous = {"scope": "quote:read trade:read accid:123"}
        response = dict(
            access_token="fixture",
            token_type="bearer",
            expires_in=600,
            refresh_token="fixture",
            scope=previous["scope"],
        )
        with broker_auth.publisher_grant():
            self.assertEqual(
                broker_auth.checked_token(response, previous)["scope"],
                "accid:123 quote:read trade:read",
            )
            for scope in (
                "quote:read trade:read trade:write accid:123",
                "quote:read trade:read accid:456",
            ):
                with self.assertRaises(broker_auth.Unavailable):
                    broker_auth.checked_token(dict(response, scope=scope), previous)
        with self.assertRaises(broker_auth.Unavailable):
            broker_auth.checked_token(response, previous)

    def test_only_allowlisted_reads_for_bound_account(self):
        c = PublisherMCP()
        c.auth_status = "authenticated"
        c.tools = {"account_funds"}
        with (
            patch.object(c, "rpc", return_value={"fixture": True}) as rpc,
            patch(
                "experiments.operational_integration.broker.publisher_transport.grant",
                return_value={"scope": "quote:read trade:read accid:123"},
            ),
        ):
            for tool, args in (
                ("account_funds", {"acc_id": "456"}),
                ("place_order", {}),
            ):
                with self.assertRaises(BrokerError):
                    c.call(tool, args)
            rpc.assert_not_called()
            c.call("account_funds", {"acc_id": "123", "currency": "USD"})
            rpc.assert_called_once()

    def test_health_requires_a_book_only_in_the_scheduled_quote_window(self):
        for at, require_book in (
            ("2026-12-04T20:00:00-05:00", False),
            ("2026-12-07T09:15:00-05:00", True),
            ("2026-12-07T15:30:00-05:00", True),
            ("2026-12-24T13:00:00-05:00", False),
            ("2026-12-05T12:00:00-05:00", False),
        ):
            with (
                self.subTest(at=at),
                patch.object(
                    collect,
                    "snapshot",
                    return_value={"rows": [{"code": "US.QQQ"}], "received_at": at},
                ),
                patch(
                    "experiments.investment_intelligence.instruments.market.book",
                    side_effect=BrokerError("missing_or_stale_venue_book"),
                ) as book,
            ):
                fields = {}
                if require_book:
                    with self.assertRaisesRegex(
                        BrokerError, "missing_or_stale_venue_book"
                    ):
                        collect.health_reads(None, "dedicated_moomoo_mcp", fields)
                    book.assert_called_once()
                else:
                    collect.health_reads(None, "dedicated_moomoo_mcp", fields)
                    book.assert_not_called()
                    self.assertEqual(
                        fields["quote_book_probe"], "outside_scheduled_quote_window"
                    )

    def test_stream_drops_unrelated_messages_and_checks_response_id(self):
        b = BytesIO(
            b': keepalive\n\ndata: {"id":2,"result":{}}\n\ndata: {"id":3,"result":{"ok":true}}\n\n'
        )
        self.assertEqual(
            PublisherMCP.read_event(b, 3), {"id": 3, "result": {"ok": True}}
        )
