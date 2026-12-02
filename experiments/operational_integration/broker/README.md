# Moomoo read-only research adapter

On December 2, 2026, the owner authorized `quote:read` and `trade:read`. A deterministic process used those grants to read account balances, positions, orders, filled transactions, cash activity, fees, market history, equity and option books, option Greeks/IV and indicative risk terms. The research process submitted zero orders. Business success, freshness, permission for a given field and execution feasibility have distinct evidence. [Dated, value-free results](evidence.json)

## Private operation

```sh
python3 -m experiments.operational_integration.broker.collect health
python3 -m experiments.operational_integration.broker.collect quotes --symbol US.QQQ
python3 -m experiments.operational_integration.broker.collect accounts --start 2026-01-01 --as-of 2026-12-02
python3 -m experiments.operational_integration.broker.marks
```

`health` performs authenticated account-list and equity snapshot reads. `quotes` tests venue depth, a historical sample, one actual listed expiry, two listed calls, their quoted vertical, indicative short and margin terms and an account-linked size query. The default retains status metadata only. `--archive-entitled` is a deliberate operator assertion of private retention rights for a particular source and account. The owner’s observed grant established reads. Numeric archival and redistribution rights for the quote service remain unverified. During the first run both leg books passed freshness. On a later run both failed after the options session. [Market permissions and quotas](https://open.moomoo.com/api/overview/api-authority) · [Field-level risk gates](../../phase_vi_hardening/broker/README.md)

`accounts` writes `accounts.json` in the owner's `~/Library/Application Support/EquityBrokerResearch`. The collector preserves a private normalized copy under `vintages/<sha256>.json`. Each 30-day history window follows the broker's cursor until `completed` is true. Repeated cursors, missing completion flags, conflicting duplicate fill/order identifiers and provider denials are explicit failures. Cash entries lack a broker transaction ID and are preserved individually. US orders and fills use decimal-string account identifiers and provider microsecond event clocks. Cash-log timestamps retain the displayed broker clock because its time zone is unspecified. Current USD funds and positions carry receipt time. Fees are requested per distinct filled order up to a documented `--fee-limit`; the private extract records requested and observed coverage. `health.json` retains the latest authentication result and dates of prior successful business reads. [Account schemas and quote catalog](https://open.moomoo.com/api/biz/mcp/tools)

`marks` reads that private extract, uses US regular-close trading sessions and obtains nominal, unadjusted daily closes with historical K-line parameters `ktype=2`, `autype=0`, `extended_time=0`. It uses the exchange session date and ET regular or early close; the provider's midnight bar label is not the publication clock. A fill after a session close first affects inventory at the next regular close. The collector checks corporate action and dividend dates, compares ending inventory to the measured positions, and derives gross declared distribution receivables separately from cash. A split, unrecognized action, missing held-security close, historical discrepancy or ambiguous dividend terms prevents a complete valuation designation. The portfolio’s `account-marks.json` and private vintage contain derived daily position values and benchmark returns. Raw market prices remain transient. The latest post-close bar lacks an official finality flag. Historical opening inventory is inferred to be zero before the first covered activity, subject to ending-share reconciliation. [Valuation source and exact query](marks.py) · [Moomoo market data](https://open.moomoo.com/cli/market)

## Transport and access

The bundled official Codex CLI opens an ephemeral, read-only app-server thread over process-local stdio. The adapter requests `mcpServerStatus/list` for `moomoo`, verifies the returned HTTPS origin and OAuth-ready tool inventory, then uses `mcpServer/tool/call`. It never starts a model turn. The fixed tool and parameter allowlists accept documented reads. Writes and requests for user interaction are rejected locally. Codex owns the credentials and its supported refresh lifecycle. A rejected/expired token stops subsequent calls on the connection. A controlled fixture exercised this path; the live session remained healthy. The provider’s natural refresh and revocation were not forced. A background job records an authentication failure so the owner can renew using the configured Codex login. [App-server protocol](https://developers.openai.com/codex/app-server) · [Codex OAuth](https://developers.openai.com/codex/mcp) · [Provider authentication](https://open.moomoo.com/mcp-docs/authentication)

Moomoo's own CLI documents a separate local token file and refresh lifecycle. Its WebAPI and OpenD SDK have separate setup and entitlement requirements. The tested App Server path uses the grant already authorized by the owner and requires no new credential material or recurring model inference. Provider errors, including errors in successful HTTP/MCP envelopes, pass through a typed classification. Per-RPC timeouts, finite pagination and bounded retries protect scheduled runs. Quota/permission errors are terminal for the attempted read. A long reported throttle cooldown ends the current attempt. [Moomoo CLI](https://open.moomoo.com/cli/install) · [WebAPI](https://open.moomoo.com/api/overview/api-reference) · [Gateway SDK](https://openapi.moomoo.com/moomoo-api-doc/en/intro/intro.html)

## Research interface and limits

`MoomooResearchView` implements the inherited `BrokerResearchInterface` over one explicitly bound account snapshot. `venue_books` normalizes an observed two-sided venue receipt with positive scaled sizes, payload digest, independent exchange/receipt clocks, and as-of/freshness checks. Indicative short pool and fee fields do not establish a committed locate or recall terms. The margin query does not establish a personal financing APR, fractional eligibility or option strategy approval. A successful two-leg quote allowed a conditional expiry payoff and delta calculation; the tool supplied no evidence of a firm atomic complex-book execution. [Adapter](adapter.py) · [Read-only provider tools](https://open.moomoo.com/mcp-docs/available-tools)

```sh
python3 -B -m unittest -v experiments.operational_integration.broker.test_adapter experiments.operational_integration.broker.test_reconciliation experiments.phase_vi_hardening.broker.test_broker
```

## Scheduled private closing values

The reporting service supplies a private attempt directory, a cumulative normalized `accounts.json` and an offset-aware invocation time after the completed session. The cumulative source carries the original complete-history anchor digest and start date. Its positions and funds must have post-close receipt timestamps for that date. A rolling slice alone cannot pass this check. The existing service controls the daily cadence. [Account source assembly](../operations/account_cadence.py) · [Session and source checks](marks.py)

```sh
python3 -m experiments.operational_integration.broker.marks --private-dir "$attempt_dir" --accounts-file "$attempt_dir/accounts.json" --as-of "$observed_utc"
```

The command seals `account-marks.manifest.json` with the session and hashes of the input and derived valuation. Both documents are retained as private owner-read-only vintages. A duplicate run verifies both hashes; if interrupted after sealing, the same input restores the derived file without another broker call. A missing close, unresolved corporate action or account identity conflict leaves the attempt unsealed. An overnight trade immediately before an ex-date requires the broker-assigned trade date to establish distribution eligibility. The benchmark similarly withholds returns for unresolved adjustment events. A successful authenticated test used a separate temporary owner-private copy of the original anchor. Recovery restored an identical derived file while the original one-time account and mark digests remained intact. [Scheduled regression cases](test_reconciliation.py)
