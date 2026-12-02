"""Observe named Codex MCP registration and read-only tool policy without handling credentials."""

from datetime import UTC, datetime
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import tomllib
from urllib.request import urlopen

CLI = "/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex"
CATALOG = "https://open.moomoo.com/api/biz/mcp/tools"
SERVER = "https://mcp.moomoo.com/mcp"
READS = {
    "quote_market_state",
    "quote_market_snapshot",
    "quote_order_book",
    "quote_stock_basicinfo",
    "quote_stock_quote",
    "quote_history_kline",
    "quote_option_chain",
    "quote_option_expiration_date",
    "quote_option_volatility",
    "quote_combo_option_quote",
    "account_authorized_trd_accs",
    "account_funds",
    "account_positions",
    "account_orders_history",
    "account_fills_history",
    "account_cash_logs",
    "account_order_fees",
    "account_trading_info",
    "account_combo_trading_info",
    "trading_margin_ratio",
    "quote_corporate_actions_rehab",
    "quote_corporate_actions_dividends",
    "quote_corporate_actions_stock_splits",
}


def status():
    config = tomllib.loads((Path.home() / ".codex/config.toml").read_text())[
        "mcp_servers"
    ]["moomoo"]
    scope = set(config["scopes"])
    if (
        config.get("url") != SERVER
        or scope != {"quote:read", "trade:read"}
        or set(config["enabled_tools"]) != READS
    ):
        raise ValueError(
            "Moomoo declared endpoint, scopes or read-only allowlist differs"
        )
    res = subprocess.run(
        [CLI, "-c", 'mcp_oauth_credentials_store="keyring"', "mcp", "list", "--json"],
        capture_output=True,
        check=True,
        text=True,
    )
    entry = next(row for row in json.loads(res.stdout) if row["name"] == "moomoo")
    with urlopen(CATALOG, timeout=15) as response:
        raw = response.read()
    listing = json.loads(raw)["data"]["tools"]
    found = {json.loads(x["httpSchema"]).get("apiId") for x in listing}
    if not READS <= found:
        raise ValueError("read tool absent from public broker catalog")
    return {
        "checked_at": datetime.now(UTC).isoformat(),
        "server": "moomoo",
        "official_endpoint": SERVER,
        "enabled": entry["enabled"],
        "authentication_status": entry["auth_status"],
        "requested_business_scopes": sorted(scope),
        "allowed_read_tools": sorted(READS),
        "granted_read_categories_verified_separately_by_actual_operations": True,
        "login_storage_mode": "Codex OS keyring",
        "cli_version": subprocess.check_output([CLI, "--version"], text=True).strip(),
        "official_catalog_entries": len(listing),
        "official_catalog_sha256": sha256(raw).hexdigest(),
        "source": CATALOG,
        "public_authentication_documentation": "https://open.moomoo.com/mcp-docs/authentication",
    }


if __name__ == "__main__":
    print(json.dumps(status(), sort_keys=True, indent=2))
