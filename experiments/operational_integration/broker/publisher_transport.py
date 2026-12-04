"""The publisher's dedicated Moomoo MCP session over HTTPS."""

import json
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, build_opener

from experiments.pilot import broker_auth
from .transport import BrokerError, ORIGIN, PARAMS, allowed, business_error

MODE = "dedicated_moomoo_mcp"
LIMIT = 32 * 1024 * 1024


def grant(**kwargs):
    with broker_auth.publisher_grant():
        try:
            return broker_auth.credential(**kwargs)
        except broker_auth.Unavailable as exc:
            if str(exc) in {
                "moomoo_response_unavailable",
                "moomoo_http_429",
                "moomoo_http_502",
                "moomoo_http_503",
                "moomoo_http_504",
                "another_authorization_in_progress",
            }:
                raise BrokerError("temporary_failure") from None
            raise BrokerError("authentication_required") from None
        except (KeyError, ValueError, TypeError):
            raise BrokerError("authentication_required") from None


class PublisherMCP:
    transport_name = MODE

    def __init__(self):
        self.tools = set()
        self.market_state = False
        self.auth_status = "unverified"
        self.session = None
        self.protocol = "2025-03-26"
        self.counter = 0
        self.operator = build_opener(broker_auth.NoRedirect())

    def __enter__(self):
        try:
            result = self.rpc(
                "initialize",
                dict(
                    protocolVersion=self.protocol,
                    capabilities={},
                    clientInfo={"name": "Equity Research Publisher", "version": "1.0"},
                ),
            )
            version = result.get("protocolVersion")
            if version not in {"2025-03-26", "2025-06-18", "2025-11-25"}:
                raise BrokerError("invalid_provider_protocol")
            self.protocol = version
            self.rpc("notifications/initialized", {}, notification=True)
            cursor = None
            seen = set()
            for _ in range(8):
                page = self.rpc("tools/list", {"cursor": cursor} if cursor else {})
                for tool in page["tools"]:
                    name = tool["name"]
                    if name in PARAMS:
                        self.tools.add(name)
                    if name == "quote_market_state":
                        schema = tool.get("inputSchema") or {}
                        params = {"code_list", "is_contain_ba"}
                        self.market_state = (
                            set(schema.get("required", ()))
                            <= params
                            <= schema.get("properties", {}).keys()
                        )
                cursor = page.get("nextCursor")
                if not cursor:
                    self.auth_status = "authenticated"
                    return self
                if cursor in seen:
                    break
                seen.add(cursor)
            raise BrokerError("pagination_incomplete")
        except BrokerError as exc:
            if exc.code != "authentication_required":
                raise
            self.tools.clear()
            self.auth_status = exc.code
            return self
        except (KeyError, ValueError, TypeError, AttributeError):
            raise BrokerError("invalid_provider_response") from None

    def __exit__(self, *_):
        # The provider owns idle session expiry. The application sends no DELETEs.
        self.session = None

    def rpc(self, method, params, *, notification=False):
        self.counter += 1
        ident = self.counter
        body = {"jsonrpc": "2.0", "method": method, "params": params}
        if not notification:
            body["id"] = ident
        key = grant()
        for attempt in range(2):
            headers = {
                "Authorization": "Bearer " + key["access_token"],
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
                "MCP-Protocol-Version": self.protocol,
            }
            if self.session:
                headers["Mcp-Session-Id"] = self.session
            try:
                req = Request(
                    ORIGIN + "/mcp",
                    json.dumps(body, allow_nan=False).encode(),
                    headers,
                    method="POST",
                )
                with self.operator.open(req, timeout=12) as res:
                    if method == "initialize":
                        self.session = res.headers.get("Mcp-Session-Id")
                    if notification:
                        return {}
                    if res.headers.get_content_type() == "text/event-stream":
                        message = self.read_event(res, ident)
                    else:
                        raw = res.read(LIMIT + 1)
                        if len(raw) > LIMIT:
                            raise BrokerError("invalid_provider_response")
                        message = json.loads(raw)
            except HTTPError as exc:
                if exc.code == 401 and attempt == 0:
                    key = grant(rejected=key["access_token"])
                    continue
                raise business_error(str(exc.code)) from None
            except TimeoutError:
                raise BrokerError("transport_timeout") from None
            except (URLError, OSError):
                raise BrokerError("transport_unavailable") from None
            except (ValueError, TypeError):
                raise BrokerError("invalid_provider_response") from None
            if (
                not isinstance(message, dict)
                or type(message.get("id")) is not int
                or message["id"] != ident
            ):
                raise BrokerError("invalid_provider_response")
            if "error" in message:
                raise business_error(message["error"])
            if not isinstance(message.get("result"), dict):
                raise BrokerError("invalid_provider_response")
            return message["result"]
        raise BrokerError("authentication_required")

    @staticmethod
    def read_event(stream, ident):
        used = 0
        data = []
        deadline = time.monotonic() + 12
        while time.monotonic() < deadline:
            line = stream.readline(LIMIT - used + 1)
            used += len(line)
            if not line or used > LIMIT:
                break
            if line.startswith(b"data:"):
                data.append(line[5:].strip())
            elif not line.strip() and data:
                message = json.loads(b"\n".join(data))
                if isinstance(message, dict) and message.get("id") == ident:
                    return message
                data.clear()
        raise BrokerError("transport_timeout")

    def call(self, tool, args):
        allowed(tool, args)
        return self._read(tool, args, tool in self.tools)

    def market_sessions(self, args):
        if (
            set(args) != {"code_list", "is_contain_ba"}
            or args["is_contain_ba"] is not True
        ):
            raise BrokerError("outside_read_allowlist")
        return self._read("quote_market_state", args, self.market_state)

    def _read(self, tool, args, present):
        if self.auth_status != "authenticated":
            raise BrokerError(self.auth_status)
        if not present:
            raise BrokerError("missing")
        if (
            "acc_id" in args
            and "accid:" + str(args["acc_id"]) not in grant()["scope"].split()
        ):
            raise BrokerError("permission_denied")
        return self.rpc("tools/call", {"name": tool, "arguments": args})
