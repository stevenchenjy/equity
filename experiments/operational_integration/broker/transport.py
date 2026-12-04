"""No-turn read-only client of the official Codex App Server MCP protocol."""

import json
import os
import re
import select
import subprocess
import tempfile
import time
from pathlib import Path

CODEX = Path(
    "/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex"
)
SERVER = "moomoo"
ORIGIN = "https://mcp.moomoo.com"
# Explicit operation and argument allowlists are enforced before any call.
PARAMS = {
    "account_authorized_trd_accs": "",
    "account_funds": "acc_id currency",
    "account_positions": "acc_id",
    "account_orders_history": "acc_id trd_market start end page_size page_flag",
    "account_fills_history": "acc_id trd_market start end page_size page_flag",
    "account_cash_logs": "acc_id begin_time end_time page_size page_flag",
    "account_order_fees": "acc_id order_id",
    "account_trading_info": "acc_id code order_type price",
    "trading_margin_ratio": "security_firm codes",
    "quote_market_snapshot": "code_list",
    "quote_order_book": "code num",
    "quote_history_kline": "symbol start end ktype autype num extended_time",
    "quote_option_expiration_date": "symbol filter_standard",
    "quote_option_chain": "symbol start end filter_standard",
    "quote_corporate_actions_dividends": "symbol",
    "quote_corporate_actions_stock_splits": "symbol",
    "quote_corporate_actions_rehab": "symbol divi_mode",
    "quote_stock_basicinfo": "code_list",
    "quote_combo_option_quote": "combo_list",
}


class BrokerError(Exception):
    def __init__(self, code, retry_after=0):
        super().__init__(code)
        self.code = code
        self.retry_after = retry_after


def allowed(tool, args):
    if (
        tool not in PARAMS
        or not isinstance(args, dict)
        or not set(args).issubset(PARAMS[tool].split())
    ):
        raise BrokerError("outside_read_allowlist")


def classify(err):
    # Never put raw provider messages, records or request arguments in telemetry.
    text = str(err).lower()
    for result, tokens in [
        (
            "authentication_required",
            (
                "401",
                "unauthorized",
                "not logged in",
                "notloggedin",
                "expired token",
                "invalid_token",
                "authentication required",
                "auth required",
            ),
        ),
        (
            "permission_denied",
            (
                "403",
                "forbidden",
                "permission denied",
                "insufficient_scope",
                "not entitled",
            ),
        ),
        ("quota_exhausted", ("quota exhausted", "quota exceeded", "-12")),
        ("throttled", ("429", "rate limit", "too many requests", "-11")),
        (
            "temporary_failure",
            ("503", "502", "504", "timed out", "temporarily unavailable"),
        ),
    ]:
        if any(token in text for token in tokens):
            return result
    return "provider_error"


def business_error(payload):
    code = classify(payload)
    # Some MCP providers include Retry-After in an error's metadata or message.
    # Bound delays; a longer server-requested cooldown is handed to the next run.
    match = re.search(
        r"retry[-_ ]after[\s\x27\":=]+(\d+(?:\.\d+)?)", str(payload), re.IGNORECASE
    )
    return BrokerError(code, float(match.group(1)) if match else 0)


class LineRPC:
    def __init__(self, process, timeout=25):
        self.process = process
        self.timeout = timeout
        self.buffer = bytearray()
        self.counter = 0

    def write(self, message):
        try:
            self.process.stdin.write(
                json.dumps(message, allow_nan=False, separators=(",", ":")).encode()
                + b"\n"
            )
            self.process.stdin.flush()
        except (OSError, ValueError) as exc:
            raise BrokerError("transport_unavailable") from exc

    def request(self, method, params):
        self.counter += 1
        self.write({"id": self.counter, "method": method, "params": params})
        until = time.monotonic() + self.timeout
        while True:
            newline = self.buffer.find(b"\n")
            if newline < 0:
                wait = until - time.monotonic()
                if (
                    wait <= 0
                    or not select.select([self.process.stdout], [], [], wait)[0]
                ):
                    raise BrokerError("transport_timeout")
                piece = os.read(self.process.stdout.fileno(), 65536)
                if not piece or len(self.buffer) + len(piece) > 32 * 1024 * 1024:
                    raise BrokerError("transport_unavailable")
                self.buffer.extend(piece)
                continue
            if time.monotonic() > until:
                raise BrokerError("transport_timeout")
            message = json.loads(self.buffer[:newline])
            del self.buffer[: newline + 1]
            if "method" in message:
                if (
                    "id" in message
                ):  # A consent/elicitation is never accepted by this unattended reader.
                    self.write(
                        {
                            "id": message["id"],
                            "error": {
                                "code": -32601,
                                "message": "Interactive request unavailable",
                            },
                        }
                    )
                continue
            if message.get("id") != self.counter:
                continue
            if "error" in message:
                raise business_error(message["error"])
            if not isinstance(message.get("result"), dict):
                raise BrokerError("invalid_provider_response")
            return message["result"]


class CodexMCP:
    def __new__(cls):
        # Historical readers use this entry point. The scheduled publisher selects
        # its dedicated client explicitly, preserving the registered scanner source.
        if os.environ.get("EQUITY_PUBLISHER_MOOMOO") == "dedicated":
            from .publisher_transport import PublisherMCP

            return PublisherMCP()
        return super().__new__(cls)

    def __init__(self):
        self.process = None
        self.scratch = None
        self.tools = set()
        self.auth_status = "unverified"

    def __enter__(self):
        self.scratch = tempfile.TemporaryDirectory()
        try:
            self.process = subprocess.Popen(
                [str(CODEX), "app-server", "--listen", "stdio://"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                cwd=self.scratch.name,
            )
            self.rpc = LineRPC(self.process)
            self.rpc.request(
                "initialize",
                {
                    "clientInfo": {
                        "name": "equity_research_reader",
                        "title": "Equity research reader",
                        "version": "1.0",
                    }
                },
            )
            self.rpc.write({"method": "initialized"})
            thread = self.rpc.request(
                "thread/start",
                {
                    "ephemeral": True,
                    "cwd": self.scratch.name,
                    "sandbox": "read-only",
                    "approvalPolicy": "never",
                },
            )
            self.thread = thread["thread"]["id"]
            self.discover()
        except (OSError, KeyError, ValueError) as exc:
            self.__exit__()
            raise BrokerError("transport_unavailable") from exc
        except BaseException:
            self.__exit__()
            raise
        return self

    def discover(self):
        params = {
            "threadId": self.thread,
            "serverName": SERVER,
            "detail": "toolsAndAuthOnly",
            "limit": 20,
        }
        seen = set()
        for _ in range(8):
            page = self.rpc.request("mcpServerStatus/list", params)
            for entry in page.get("data", []):
                if entry.get("name") != SERVER:
                    continue
                if entry.get("httpOrigin") != ORIGIN:
                    raise BrokerError("unverified_server_origin")
                status = entry.get("authStatus")
                tools = entry.get("tools", {})
                if status == "notLoggedIn":
                    self.auth_status = "authentication_required"
                elif (
                    status == "oAuth"
                    and isinstance(tools, dict)
                    and tools
                    and not entry.get("toolsError")
                ):
                    self.auth_status = "authenticated"
                    self.tools = set(tools) & PARAMS.keys()
                return
            cursor = page.get("nextCursor")
            if not cursor:
                return
            if cursor in seen:
                raise BrokerError("pagination_incomplete")
            seen.add(cursor)
            params["cursor"] = cursor
        raise BrokerError("pagination_incomplete")

    def call(self, tool, args):
        allowed(tool, args)
        if self.auth_status != "authenticated":
            raise BrokerError(
                "authentication_required"
                if self.auth_status == "authentication_required"
                else "unverified"
            )
        if tool not in self.tools:
            raise BrokerError("missing")
        return self.rpc.request(
            "mcpServer/tool/call",
            {
                "threadId": self.thread,
                "server": SERVER,
                "tool": tool,
                "arguments": args,
            },
        )

    def __exit__(self, *_):
        if self.process is not None:
            self.process.stdin.close()
            try:
                self.process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=2)
            self.process.stdout.close()
        if self.scratch:
            self.scratch.cleanup()
