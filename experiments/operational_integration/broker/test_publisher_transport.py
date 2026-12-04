from io import BytesIO
import unittest
from unittest.mock import patch

from experiments.pilot import broker_auth
from .publisher_transport import PublisherMCP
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

    def test_stream_drops_unrelated_messages_and_checks_response_id(self):
        b = BytesIO(
            b': keepalive\n\ndata: {"id":2,"result":{}}\n\ndata: {"id":3,"result":{"ok":true}}\n\n'
        )
        self.assertEqual(
            PublisherMCP.read_event(b, 3), {"id": 3, "result": {"ok": True}}
        )
