# Equity Research — Configured-Universe Data and Broad Discovery Policy

## Purpose

The daily market collector supplies checked prices and observations for
[recurring Codex research](ai_operating_decision.md) and the deterministic
household workflow. The owner reviews and executes main Equity trades.
This dataset grants no authority to operate the [separate Pilot](repository_layout.md#moomoo-services).

"Full universe" in legacy B2 filenames means the configured 31 candidates plus
the current local held-only symbols. It does not mean the entire listed market. The separate
market-discovery extension below implements the owner's September 22 request
for independent broad screening, without changing B2's evidence contract.

## Permitted Source and Scope

- Candidate membership comes only from `03_source_data/equity_research/universe_seed.csv`.
- Current local ticker symbols may be appended to the public market snapshot for C9 position-price monitoring. They are not added to the candidate universe or B2 candidate scores.
- Massive Stocks Basic Custom Bars remains the primary B2 source after its QQQ, XLK and SPY preflight. The October 19 owner-approved [validated full-universe backup](market_feed_backup.md) permits Nasdaq's credential-free historical endpoint to extend retained unadjusted history after a primary failure. Every configured and held-only symbol, exact session coverage, overlapping closes and provenance must pass before publication. Yahoo/yfinance and other sources remain outside production fallback authority.
- Massive OHLCV requests use `adjusted=false`. The retained full history, current close, volume and intraday price references use the observed share units. Previous close, relative volume, twenty-session volume average and annual extrema use the final session's share units. The canonical analytics basis is `split_adjusted_to_observed_session_v1`.
- The split ledger covers the complete historical window for all configured and held-only symbols. It records effective dates and share ratios separately from raw bars. This is a price-return basis. Cash dividends, distributions and account share reconciliation require separate evidence. Frozen experimental code receives the raw twenty-session series under its existing key.
- The required `MASSIVE_API_KEY` may be supplied only by the external process runtime. Its value must not be placed in this repository, a `.env` file, a launchd plist, source code, a report, a receipt, or a shell transcript.
- The refresh requests daily historical market data only. B2 itself does not create intraday alerts, a recurring scheduler, an every-15-minute scan, or email delivery.
- The `intraday_change_pct` field represents the latest completed-session change derived from the Massive end-of-day bars.

## Data Handling

- The actual collector uses [Custom Bars REST](https://massive.com/docs/rest/stocks/aggregates/custom-bars),
  whose Basic access is end-of-day. This endpoint has no documented 11:00 ET
  publication guarantee in the verified documentation. The former 11:15
  boundary was inferred from [S3 day aggregate files](https://massive.com/docs/flat-files/stocks/day-aggregates),
  a different product that is not included in Basic. It is retired as a REST
  availability assumption; see [collector timing evidence](../11_archive/project_control_history/collector_timing_20260928.md).
- The required date is the latest completed U.S. exchange session, using the
  actual exchange close plus fifteen minutes (13:15 ET on early-close days and 16:15 ET on regular days). The October 19 backup adoption removes the former
  provider-specific overnight lag, including before 08:00. This calendar target
  is not a publication promise; missing expected bars fail even after HTTP 200.
- A bounded Custom Bars diagnostic at 20:35 ET on September 28 requested the
  completed September 28 session. HTTP 200 / DELAYED returned 250 of the 251
  expected daily bars, ending September 25 and missing September 28. A control
  ending September 25 returned HTTP 200 / OK and all 251 expected bars. Exactly
  two requests were made; no canonical data changed and no provider response
  body or credential was retained. This establishes neither morning
  availability nor a fixed publication time. The older September 1 grouped
  endpoint diagnostic remains historical evidence for that separate endpoint.
- Massive Stocks Basic is limited to five API calls per minute. The adapter enforces a conservative minimum request interval and performs no automatic retries. Paginated split responses use smaller disjoint date windows, capped at seven paced requests. OHLCV still requires one complete response per ticker.
- The production candidate set remains the exact approved 31 symbols. Added, missing, replaced or duplicate candidate symbols block before client construction, including no-network reuse. The September 24 held-position repair allows valid, unique ticker symbols from the current local positions file to extend price monitoring only; sold held-only symbols are no longer required. These rows receive the same complete Massive history, quality, freshness and atomic-trio checks, without admission to candidate scoring. Existing request pacing, no-retry behavior and bounded child runtime remain unchanged; an oversized or slow refresh fails visibly rather than loosening validation.
- The benchmark preflight runs before any full-universe retrieval.
- A successful preflight requires a current and prior close for QQQ, XLK, and SPY.
- A recognized Massive rate limit is recorded only as the finite code `massive_rate_limited`; response text, URLs, headers, and credentials are never persisted.
- On any failed required benchmark, B2 stops the remaining benchmark probes immediately, preserves the prior coherent output trio when available, and exits nonzero. It never performs an immediate, looped, or alternate-source retry.
- Provider availability is established by an accepted complete response, not
  merely market close or a scheduled time. There is no night-before email
  relying on the just-completed close: the observed Basic response lacked it.
  No live price, next-day DAY validity or entry trigger is inferred from EOD
  data.
- Under the daily wrapper, bounded morning requests run at 08:00, 08:30,
  09:00 and 09:45 ET, with remaining morning recovery attempts suppressed
  after a fully passed refresh. An independent afternoon refresh at 13:30,
  with 14:00 recovery, updates the research/plan chain before the owner's
  afternoon attention window. A passed morning run does not consume the
  afternoon opportunity to reassess. Final daily-decision recomposition uses
  `--reuse-validated-snapshot` and never fetches an alternate market source.
- The scheduler durably reserves each attempt before starting the child. A
  crash, timeout, provider failure or later deterministic-step failure cannot
  repeat that attempt on an intervening 15-minute tick; only the next
  configured recovery slot may retry. Success suppresses later recovery
  slots within its own morning or afternoon group.
- Snapshot reuse makes no public-source request, rewrites none of the B2 snapshot/quality/candidate artifacts, and succeeds only when the entire prior trio is coherent and every covered ticker has the exact expected prior-session date. A reuse failure is nonzero and remains a freshness block for provider and email paths.
- An explicit operator-only `--recompose-current-coverage` mode can recover a local current-close trio after a held-only symbol leaves the account. Under the daily pipeline lock it first validates the entire original wider trio, then validates a staged projection containing exactly the unchanged 31 candidates and current holdings. It only removes obsolete held-only rows; missing, stale, malformed, duplicated or inconsistent data still blocks. Original artifacts and input hashes are preserved in ignored `market_coverage_recompositions.local/` before any canonical write, with a dated receipt. Candidate bytes, retained prices, provenance and observation timestamps remain unchanged. A previously bound tactical sidecar is projected and rebound only when each retained series passes the existing historical-bar validator against the original snapshot; unverified history is preserved without rebinding. This is local recomposition, never a new market observation or an automatic retry; normal reuse remains read-only.
- During this one-way migration, an existing coherent trio labeled with the former local yfinance provenance may be read only to validate, preserve byte-for-byte after a Massive failure, or validate no-network reuse. It never authorizes a Yahoo/yfinance request, an alternate remote source, re-dating, a successful current refresh, or a substitution for Massive data.
- The full refresh requests a one-year daily history to calculate the latest close, prior close, latest volume, 20-session average volume, latest day range, and observed one-year range. The returned session-date sequence must exactly cover every expected U.S. market session in that window; gaps, duplicate session dates, or a truncated history reject the row.
- A completed download is not committed merely because the provider call returned. Before any B2 snapshot, quality, or candidate output is written, the response must have exact ticker coverage, valid core fields, coherent provenance, and the required completed market-session date for every covered ticker. A partial, empty, stale, malformed or price-basis-conflicting row rejects the entire response. Original failure facts are retained when the independently validated backup recovers the batch; backup failure never contributes partial canonical rows.
- Rejected full-universe responses never contribute partial live data. The existing B2 output trio remains byte-for-byte unchanged whether it is coherent, stale, or already invalid; downstream gates continue to reject it until a complete valid Massive batch replaces it. No fallback market value or signal is invented.
- Scoring independently compares each candidate row with the latest published market session and emits `insufficient_data` rather than an actionable-looking score for a preserved stale row.

## Scoring

The daily research score is:

`0.30 * trend_score + 0.25 * volume_score + 0.20 * catalyst_score + 0.15 * quality_score - 0.10 * risk_penalty`

Scores are research prioritization only. They are not investment advice, an order instruction, a broker signal, or a replacement for independent review.

As of September 22, `catalyst_score` is neutral at 5 for every B2 row: a theme
label is not a verified event. The legacy trend field is a one-session measure;
the quality field is a manually assigned liquidity-tier proxy. This score
describes configured-watchlist monitoring, not a market-wide investment rank.

## Safety Boundary

- No broker libraries, brokerage accounts, order placement, order routing, or execution automation.
- No credential or API-key value may be stored, printed, logged, hashed, persisted, or loaded from a repository file, `.env` file, or launchd plist. The exact external-runtime `MASSIVE_API_KEY` boundary is permitted solely for the active Massive adapter.
- No archived legacy files. For current-position price monitoring, B2 may read ticker symbols only from `05_risk_and_positions/current_positions.local.csv`; it must not use stored weights, notes, account values, or actions.
- Each generated ticket requires a human confirmation and explicitly prohibits broker connection and real-order capability.
- Phase 5R-C is outside this phase.

## Tactical research extension (September 22, 2026)

After a complete validated batch, retain the last 20 daily OHLCV bars in an ignored local sidecar, bound by SHA-256 to the canonical snapshot. A failed batch preserves prior artifacts; old or mismatched history cannot authorize a tactical draft. QQQM and XLI are ETFs exempt from company XBRL valuation. Separately, the
October 19 owner allocation amendment approves QQQM alongside SPY for the
combined index-core sleeve; XLI remains outside that approval. Company-XBRL
exemption alone never establishes core membership. The deterministic daily plan uses completed published data and cannot verify live entry triggers.

## Independent broad-market discovery extension (September 22, 2026)

The owner explicitly broadened discovery beyond their watchlist. For this
separate read-only layer, Massive Stocks Basic may additionally retrieve
`/v3/reference/tickers` (bounded, same-origin complete pagination) and
`/v2/aggs/grouped/locale/us/market/stocks/{date}` (all-market daily OHLCV).
Official references: [All Tickers](https://massive.com/docs/rest/stocks/tickers/all-tickers)
and [Daily Market Summary](https://massive.com/docs/rest/stocks/aggregates/daily-market-summary).
This is a reviewed exception to the B2 Custom Bars-only scope above, not
permission to alter B2's approved candidate set or use another market provider.

The extension screens active, exchange-listed US common stocks and ETFs, with
explicit exclusions and coverage counts. It excludes OTC, non-common-stock
security types, insufficient history, sub-$5 prices and less than $20 million
average daily dollar turnover. Liquidity thresholds are research assumptions,
not backtested optimal settings. Leveraged/inverse/option-related ETF name
filters are conservative heuristics; every remaining ETF still requires issuer
structure review before it becomes a researched setup. ADRs are outside the
initial CS/ETF reference-type scope and must be disclosed as a limitation.

Use `include_otc=false` and `adjusted=true` on grouped data. Split-adjusted
discovery and canonical indicators both use split-adjusted prices. B2 retains the raw account price and builds its own source-bound historical projection;
never substitute discovery bars for canonical order-price evidence. Retain 21
published sessions and cache reference metadata. Rank stocks and ETFs separately
using measured strength/volume inputs, without watchlist, theme or held-status
bonuses. Portfolio fit and position sizing come after discovery. The heuristic
score is not an expected return, confirmed catalyst or validated trading edge.

Use only the existing external-runtime Authorization header. No keys in query
strings, files or diagnostics; no redirects; bounded response sizes, request
counts and timeouts; at least 13 seconds between requests and no immediate
retry. Run beneath the existing runtime lock. Bootstrap through the explicit
no-send discovery entrypoint, then incrementally refresh during existing EOD
publication slots. No new scheduler, subscription or email recipient is added.
Local-only refresh cycles make no discovery network requests.

Cache/output files live in ignored `market_discovery.local/`. Complete metadata
and published-session validation are required before claiming full configured
discovery coverage. Missing/stale/failed data must be reported, never masked by
the legacy watchlist. Discovery outputs feed a separate watch-only report with
zero cleared shares, not the canonical eligible-order list. Broad screening
does not imply fundamental or catalyst diligence on every listed company.
