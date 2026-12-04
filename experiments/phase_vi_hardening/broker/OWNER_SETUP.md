# Moomoo read-only setup for the owner

As of December 2, 2026, Moomoo publishes a hosted MCP service for AI clients, a REST/WebSocket OpenAPI for applications, and a separate OpenD gateway with language SDKs. Codex can use the hosted HTTP MCP service directly. The research checkout contains an offline adapter and contract tests. Its six synthetic examples passed. The owner's broker entity, grants, market-data rights, charges and account capabilities are unverified. [MCP quick start](https://open.moomoo.com/mcp-docs/quick-start) · [REST OpenAPI](https://open.moomoo.com/api/overview/getting-started) · [OpenD and SDK](https://openapi.moomoo.com/moomoo-api-doc/en/intro/intro.html) · [Local contract](README.md)

## Select the access boundary

| Interface | When to use it | Minimum permission |
|---|---|---|
| Hosted MCP | Owner-interactive quote inspection through Codex. The live tool list may differ by client, region and consent. | Request `quote:read`. Add a separate account-read connection only if the owner authorizes account data to enter that client. [Published tools](https://open.moomoo.com/mcp-docs/available-tools) · [MCP scopes](https://open.moomoo.com/mcp-docs/authentication) |
| REST OpenAPI | A separately approved, private bridge can archive licensed source bytes, preserve exchange clocks and field-level status, and expose sanitized research evidence. REST requires no SDK. | `quote:read` for market data. `trade:read` for specifically approved funds, positions, order and fill history. Keep these account records in owner-controlled storage. [OAuth and request conventions](https://open.moomoo.com/api/overview/getting-started) |
| OpenD + SDK | An alternative local gateway where the owner specifically needs its supported SDK or streaming features. It requires installing and signing into OpenD. | Review gateway authorization and market entitlements separately. Hosted MCP and REST operate without OpenD. [Gateway prerequisites](https://openapi.moomoo.com/moomoo-api-doc/en/intro/intro.html) |
| Broker paper environment | Read the available practice accounts privately after account-read authorization. Paper submissions are a separate workflow. | Paper account-list requires `trade:read`. Placing a paper order requires `trade:write`, which exceeds this mandate. The local simulator already exercises fills without that grant. [Paper accounts](https://open.moomoo.com/api/sim-trade/account-list) · [Paper order scope](https://open.moomoo.com/api/sim-trade/input-order) |

The owner needs a Moomoo ID, an eligible brokerage entity and an authorized account for any account queries. Select the intended entity, enabled market and cash or margin account explicitly. Product approvals, options strategy level, multi-leg and short permissions, fractional eligibility and session restrictions vary by account and symbol. A protocol scope permits a category of reads. Each product still requires separate evidence. [Account selection](https://open.moomoo.com/api/trading/account/get-accounts) · [Market and product restrictions](https://open.moomoo.com/api/trading/trade/place-order)

## Codex setup after quote-only authorization

1. Use a private, owner-controlled Codex environment separate from the collectors and production. On this Mac the desktop application's bundled executable reports **0.171.0-alpha.13.2** and supports named HTTP servers and comma-separated OAuth scopes. The Homebrew wrapper on this host currently fails during Node startup. From the same private shell, select the bundled executable and verify its local help.

~~~sh
CODEX_BROKER_REVIEW_CLI='/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex'
"$CODEX_BROKER_REVIEW_CLI" --version
"$CODEX_BROKER_REVIEW_CLI" mcp --help
"$CODEX_BROKER_REVIEW_CLI" mcp login --help
~~~

2. In the owner's **private** Codex configuration, add the example below. Creating the entry with the allowlist and explicit scopes already set avoids an automatic initial login with broader default scopes. The top-level credential-store setting must appear outside any TOML table. On this Mac it requests the OS keyring. Verify Keychain is available before login. [Codex MCP configuration](https://developers.openai.com/codex/mcp) · [Credential-store settings](https://developers.openai.com/codex/config-reference)

~~~toml
mcp_oauth_credentials_store = "keyring"

[mcp_servers.moomoo_quotes_ro]
url = "https://mcp.moomoo.com/mcp"
scopes = ["quote:read"]
enabled_tools = ["quote_market_snapshot", "quote_order_book", "quote_option_expiration_date", "quote_option_chain", "quote_combo_option_quote"]
~~~

3. The five allowlisted identifiers and their parameter names matched the broker’s public tool catalog. A particular client or grant may expose fewer tools. [Dated catalog check](catalog_evidence.json) · [Moomoo public catalog](https://open.moomoo.com/api/biz/mcp/tools)

   Run the commands below privately after approval. Authenticate only in the broker's browser consent flow. Verify the broker domain, named account if relevant, and **only quote-read business permission**. Decline any watchlist write, trading write, trading unlock or unwanted account access. Codex may request an OAuth refresh capability such as `offline_access`. Approve persistent sessions only if intended. Inspect the actual granted scopes and available read tools before the first query. If the provider requires a broader grant or callback registration fails, end the attempt and record the blocker. [Moomoo setup](https://open.moomoo.com/mcp-docs/quick-start) · [OAuth lifecycle and revocation](https://open.moomoo.com/mcp-docs/authentication) · [Codex OAuth behavior](https://developers.openai.com/codex/mcp)

~~~sh
"$CODEX_BROKER_REVIEW_CLI" mcp get moomoo_quotes_ro
"$CODEX_BROKER_REVIEW_CLI" mcp login moomoo_quotes_ro --scopes quote:read
~~~

4. In a fresh owner-private Codex session, inspect MCP status with `/mcp`. Request only the named quote tests below. The local configuration check verifies registration alone. A successful, correctly timestamped, entitled response verifies a particular read. Missing tools can be checked in the official catalog or separately authorized REST read. Never test the write boundary by attempting an order. To retire access, use `"$CODEX_BROKER_REVIEW_CLI" mcp logout moomoo_quotes_ro`, revoke the grant in Moomoo's console, then remove the private config entry. [Client commands](https://developers.openai.com/codex/mcp) · [Moomoo FAQ](https://open.moomoo.com/mcp-docs/faq)

For private REST use after separate authorization, register a public OAuth client and exact loopback redirect, use an unpredictable state and PKCE S256, validate state on callback, exchange the one-use code with its verifier, and check the returned scope list. Keep access and refresh tokens in the owner's OS credential store. Moomoo also documents asymmetric signed AppKeys. A private signing key belongs in the owner's dedicated secure store. Neither credentials, authorization codes, account IDs, receipts containing private positions, nor token-bearing command lines belong in chat, research artifacts, shell history or production logs. Moomoo documents typical two-hour access tokens and reauthorization after extended inactivity. Recheck current terms at setup. [REST authentication](https://open.moomoo.com/api/overview/getting-started) · [MCP token lifecycle](https://open.moomoo.com/mcp-docs/authentication)

## Entitlements, costs and throughput

The API entitlement matrix distinguishes real-time, delayed, venue depth and historical quotas. App access can differ. US stock data promotions and OPRA options rights have separate conditions. Verify the owner's **specific** brokerage, professional status, subscription or promotion expiry, automation/non-display use and archival/redistribution rights. Obtain written entitlements where the response omits license terms. Record a dated owner-side fee quote before purchasing data. API documentation describes no incremental transaction fee over the app, while normal brokerage, exchange, regulatory, option, financing and borrow charges may apply. The Phase VI research fee model is a simulation assumption. [API entitlements and quotas](https://open.moomoo.com/api/overview/api-authority) · [API fees and regional fee schedules](https://open.moomoo.com/api/overview/api-fee) · [Entitlement read fields](https://open.moomoo.com/api/quote/basic-data/permissions)

Published REST gateways for quotes, trading, crypto and simulation each have a 100 requests/minute per-IP entry ceiling. Shared dynamic limits can be lower. Subscription slots, historical seven-day symbol quotas and the options pool are separate. No independent MCP throughput is established here. Inspect HTTP status and business status even on HTTP 200. Record throttle `-11`, quota exhaustion `-12`, and unavailable quota metadata `-13` distinctly. Respect `Retry-After`, restrict bounded retries to confirmed read operations and never substitute cached values that fail the freshness gate. [Rate policy](https://open.moomoo.com/api/overview/rate-limit) · [Quota policy](https://open.moomoo.com/api/overview/api-authority)

## Exact acceptance sequence after authorization

Start during the regular US session. For every test, retain only pass/fail, allowed data category, normalized clocks, source identity, scope and typed blocker in the shareable report. Capture originals privately only when the license permits. The REST paths below follow the official WebAPI and are request specifications for a future authorized private client. The checkout has no credential-taking command.

| Test | Run in the authorized private client | Required result |
|---|---|---|
| 1. Quote scope | REST `GET /api/v1.0/quote/permissions`. In Codex inspect the granted quote-only scope and tool allowlist. | `open_api_granted`, US equity and US option tier, delay status, venue flags, `updated_at` and `from_cache` agree with the documentable entitlement. A positive total quota alone proves little. [Permissions](https://open.moomoo.com/api/quote/basic-data/permissions) |
| 2. Equity mark and depth | MCP `quote_market_snapshot` for `US.QQQ`, then `quote_order_book` for `US.QQQ`, one level. REST equivalents are `POST /api/v1.0/quote/snapshot` with `{"code_list":["US.QQQ"]}` and `POST /api/v1.0/quote/order-book` with `{"code":"US.QQQ","num":1}`. | Verify returned symbol, exchange, book flags, positive noncrossed sides, size scaling, exchange time and local receipt. A venue-specific equity book must retain its venue label. A missing exchange time fails preflight. [Snapshot](https://open.moomoo.com/api/quote/realtime/market-snapshot) · [Book](https://open.moomoo.com/api/quote/realtime/order-book) |
| 3. Options and spreads | `GET /api/v1.0/quote/US.QQQ/option-expiration?filter_standard=STANDARD`, select one unexpired standard expiry, then `GET /api/v1.0/quote/US.QQQ/option-chain?start=<expiry>&end=<expiry>&filter_standard=STANDARD`. Request snapshot and book for two actual same-expiry calls from this response. For a debit vertical, query `POST /api/v1.0/quote/combo-option-quote` with `combo_list=[{"legs":[{"code":<lower>,"side":"BUY","quantity":1},{"code":<higher>,"side":"SELL","quantity":1}]}]`. | Match strikes, underlying, multiplier, deliverable, style, settlement, clocks, NBBO/size, IV and Greek units. Validate the returned leg echo, per-combo `rsp_code=0`, no skipped leg, firm net debit and size. The published combo response fields do not establish an exchange timestamp or an atomic complex-book source. Seek independent evidence for both or retain the theoretical result. The chain caps a request at 20 expiries and excludes SPX/NDX. [Expirations](https://open.moomoo.com/api/quote/derivatives/option-expiration) · [Chain](https://open.moomoo.com/api/quote/derivatives/option-chain) · [Combo fields](https://open.moomoo.com/api/quote/derivatives/combo-option-quote) |
| 4. Account reads, separately authorized | In an owner-private client granted `trade:read`, `GET /api/v1.0/accounts/authorized_trd_accs`. Select the intended entity and account privately, preserve its ID as a decimal string, then `GET /api/v1.0/accounts/<id>/funds?currency=USD`. | Reconcile USD NAV, settled/spendable cash, buying power, account type, positions and any liabilities against a same-time statement or broker view. Funds and stock permissions alone cannot verify margin or options approval. [Accounts](https://open.moomoo.com/api/trading/account/get-accounts) · [Funds](https://open.moomoo.com/api/trading/account/get-funds) |
| 5. Margin, fractions and shorts | `GET /api/v1.0/margin_ratio?security_firm=<chosen-entity>&codes=US.QQQ`. For one hypothetical regular-hours limit, query `GET /api/v1.0/accounts/<id>/acctradinginfo?code=US.QQQ&order_type=LIMIT&price=<fresh-ask>&session=RTH`. | Validate symbol, market buy/short permissions, max size, initial and maintenance ratios. Reconcile the owner's debit tier, day count, fees, allowed fraction/increment, short availability, rate convention and terms. The displayed pool is indicative. A confirmed locate and dated recall/buy-in terms remain separate requirements. [Margin and short fields](https://open.moomoo.com/api/trading/trade/get-margin-ratio) · [Size query](https://open.moomoo.com/api/trading/trade/get-max-qty) |
| 6. Paper visibility and failure checks | Optionally, with separate account-read consent, `GET /api/v1.0/sim-trade/accounts`. Run the offline tests below to exercise permission denial, zero-quote, stale/late receipt, crossed book, missing locate and throttling. | Verify the returned private practice account or record empty/denied. Revoke/logout and check that the session requires renewed authorization before a future read. Paper fill behavior, order support and brokerage execution remain untested. [Practice accounts](https://open.moomoo.com/api/sim-trade/account-list) · [Read-only test source](test_broker.py) |

Research verification from the isolated checkout:

~~~sh
python3 -m unittest -v experiments.phase_vi_hardening.broker.test_broker experiments.phase_vi.execution.test_execution_vi
python3 -m experiments.phase_vi_hardening.broker.fixtures
~~~

## Scheduled publisher credential

The December 4 publisher uses a dedicated Moomoo OAuth grant with `quote:read` and `trade:read` for one account. It stores the grant in macOS Keychain, serializes token refresh, and connects directly to Moomoo's hosted MCP endpoint. The same connection serves the market-wide scanner, event-aware scanner, investment intelligence and scheduled account evidence. The consent flow runs from the maintained integration checkout.

```sh
python3.13 -B -m experiments.pilot.broker_auth authorize-publisher --renew
```

Use the browser consent page to select the existing research account. The publisher verifies account discovery, a QQQ snapshot and a timestamped QQQ book. Scheduled checks run at 8:30 and 9:15 a.m. Eastern before trading opens. Persistent failures surface in the private operating report and trigger an actionable desktop notification. Transient failures retry on subsequent eligible publisher runs after bounded delays. A successful check is cached for its scheduled window. Check the latest pilot report after the publisher records recovery. The pilot has its own credential and consumes only sealed publisher evidence for research decisions.
