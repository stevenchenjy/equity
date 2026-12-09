# Validated full-universe market backup

Owner authority: October 19, 2026 request to implement and deploy a backup so
Massive publication delays do not consume an otherwise usable research session.
This changes data availability and provenance only. Capital, allocation,
valuation, risk, rotation quantities/prices/deadline, experimental status and
human-only execution remain unchanged. It authorizes no additional email.

## Admission and source basis

Massive Custom Bars with `adjusted=false` remains primary. Each complete primary
batch now retains its entire validated one-year OHLCV history, not merely the
20-bar tactical sidecar. An unavailable/invalid primary batch may use the
credential-free Nasdaq public historical endpoint for **new sessions only**.
This is the only newly adopted backup; other sources remain research comparisons.

Nasdaq historical series are not assumed to have Massive's adjustment basis.
The backup preserves every retained unadjusted historical bar. It requests the
last two retained sessions through the required completed session, requires
every expected date once in descending provider order, then compares both
overlapping closes. A difference greater than $0.005 rejects the batch. This
is half a displayed cent of quote precision, not an investment risk tolerance.
It detects an incompatible adjusted history or an unresolved price conflict;
it does not silently average conflicting prices or treat volume as identical
across feeds. Earlier OHLCV is never replaced by Nasdaq's historical values.
Only the new observed bars extend the retained series, which must then pass
the existing exact one-year session, numerical, OHLCV and coverage checks.

Every configured candidate and every current held-only ticker must pass. A
single missing, malformed, duplicate, stale or conflicting symbol rejects the
entire backup. No partial universe, alternative signal threshold, old date
relabelling or fabricated volume/range is admitted. The source label is
`massive_unadjusted_history_nasdaq_eod_extension`, which explicitly identifies
the composite provenance. Its published price remains EOD context, not a live
execution quote or a separately reconciled official closing-auction price.

### December 2026 trade-date change

The canonical Massive custom daily feed uses the Eastern trade date. Through the
December 4 session, the retained custom bars start at midnight ET. Beginning with
the December 7 session, the observed custom bars start at 21:00 ET on the
preceding calendar date. The adapter admits that exact window start and still
requires the complete ordered exchange-session sequence. A same-day Massive
custom bar is eligible from the 20:15 ET end-of-day publication. Its regular-session OHLC and full-day volume follow the provider’s separate field definitions. The required regular
close and the independently dated Nasdaq fallback retain their original clocks.
Massive grouped daily uses its own dated endpoint and timestamp check. The
December 8 grouped QQQ bar carried the 20:00 ET end of the trade date. See the
[Massive cutover notice](https://massive.com/blog/us-equities-move-to-23-5-trading)
and [Nasdaq trading-hours announcement](https://www.nasdaqtrader.com/TraderNews.aspx?id=ETA2026-77).

Current decision and status dates distinguish the required exchange session
from the last source-bound canonical snapshot. A missing or inconsistent
snapshot receipt leaves the validated date unavailable. Archived decisions
retain the rendering in effect when they were created.

## Retention, publication and recovery

`03_source_data/equity_research/market_feed.local/` retains content-addressed
full histories and original Nasdaq JSON responses. The original Massive
baseline is a labelled normalized provider observation, not claimed raw HTTP
bytes. `current.json` binds the selected immutable history and canonical CSV
hash. It and the feed policy participate in final publication fingerprints.
Backup reuse and market-gate composition revalidate source bindings. The
dashboard reads the same publication and displays the backup source separately
from dated action cards. Email provenance belongs in supporting information.

Publication stages snapshot, quality, candidate, history-sidecar and history
pointer bytes under the existing locks. Prior bytes and a prepared receipt
survive failure. A caught error rolls back only this batch's known bytes. The
next collector recovers a crashed prepared transaction only when every file
still matches its recorded before/after hash; an unexpected newer value stops
recovery instead of being overwritten. Failed response attempts remain retained.

An installation without a complete retained baseline cannot invent one from
Nasdaq's possibly adjusted historical series. Initial deployment must validate
a full Massive unadjusted baseline against the retained canonical snapshot
before activating the pointer. Normal successful Massive runs maintain it.
New held-only symbols require complete unadjusted Massive history through the
retained baseline session before Nasdaq can extend their closes. When the
account adds and retires holdings together, the replacement batch can drop
retired held-only rows while preserving the immutable parent history and every
configured candidate. A missing or invalid historical series still prevents
publication of the full batch.

The published transaction receipt records the batch completion clock after the
canonical files pass readback. Point-in-time comparisons bind that clock to
the SHA-256 values of both the history pointer and snapshot. Older batches can
be verified using their retained publication receipts. The acquisition start
and normalized history generation are separately dated observations.

## Freshness and bounded operation

The required session is now the latest completed exchange session at the
exchange close plus fifteen minutes (13:15 ET on shortened sessions and 16:15 ET on regular sessions), including overnight before 08:00. The old helper
name/publication argument remain compatibility identifiers; they no longer
grant a vendor-specific day of lag. Frozen experiment helpers remain archived.

The existing morning/afternoon collector slots, recovery opportunities and
email windows remain. Each slot attempts primary once, then at most one
complete backup batch. Nasdaq requests are sequential, at least one second
apart, eight-second timeouts, no redirect, retry, paging, authentication or
subscription. Existing process timeouts remain finite. Missing primary
credentials may reach the anonymous backup rather than stopping the launcher;
missing baseline or unavailable backup still fails closed. Independent broad
market discovery remains its separate Massive-based advisory worker.

The deployed collector has no email sender or broker path. A full refresh and
normal sender handoff are still required; backup availability does not establish
an attractive company or rotation. Retained experimental outcome coverage is
not replaced by the backup and remains separately reported.

The separately approved [intraday observation overlay](market_intraday_risk.md)
uses Nasdaq Last Sale for held-portfolio short checks. It is not an additional
historical backup or permission to replace the admitted completed-close series.
The EOD admission and freshness requirements above remain unchanged.


## Analytical share basis and action coverage

A canonical publication binds its raw OHLCV, snapshot hash and split ledger in one content-addressed history file. At each split effective date, the analytical projection divides earlier prices by new shares per old share and multiplies earlier volumes by that ratio. The current raw close and the original bars remain available for audit. Active tactical reviews use the `analytic_bars` projection while archived research keeps its existing `bars` input. The scorer records the `phase5r_b2_daily_read_only_v3_split_adjusted` methodology.

The primary reference request covers the full 52-week date range. A paginated response is partitioned into disjoint windows, with the same thirteen-second request pacing and a seven-request cap. Each accepted page has a bounded date range. Page gaps, unknown ratios and contradictory events block analytical admission. The normalized response and its digest are retained under `market_feed.local/splits/`. [Massive splits reference](https://massive.com/docs/rest/stocks/corporate-actions/splits)

When the reference service is unavailable, a saved complete response for the identical interval can be validated again. For a new session the credential-free backup can extend a previously admitted ledger by at most fourteen calendar days using Nasdaq's split calendar. The source must reach the required session, establish an overlap with the retained window and agree on every covered split in that overlap. A new symbol without verified full-window coverage needs a primary baseline. Missing coverage leaves the last publication in place and records `corporate_action_coverage_unverified`. The Nasdaq calendar alone cannot initialize one year of action history. [Nasdaq split calendar](https://www.nasdaq.com/market-activity/stock-splits)

The live exchange calendar version is `XNYS-2024-2028-v2`. Its supported dates include shortened sessions and the January 9, 2025 national day of mourning. Session admission after the coverage horizon requires a calendar update. [NYSE hours and holidays](https://www.nyse.com/trade/hours-calendars) [Nasdaq exceptional closure](https://ir.nasdaq.com/news-releases/news-release-details/nasdaq-announces-closure-its-us-markets-honor-national-day-0)

The recommendation history keeps the current provider close for each previously observed symbol and session. A revised close produces a content-addressed record of the prior and replacement observation under `market_close_corrections.local/` before the history projection changes. Earlier result CSV bytes are retained under `recommendation_outcome_versions.local/`. Recalculation binds each result to the contributing price observations and snapshot. Recommendation returns continue to use observed closes and explicitly require corporate-action review. Historical account quantities, maintained plans and frozen research observations keep their original units and source records.


Each applied correction has one result receipt under `market_close_corrections.local/result_links/`. Its filename identifies the immutable source correction. The receipt names the symbol and session, previous and recalculated result CSV digests, and the previous and recalculated result IDs for each affected recommendation snapshot and horizon. A ticker correction covers the entire return and excursion path. A SPY or QQQ correction covers its benchmark endpoints across all issuers. An empty list records that no matured result depended on the observation.

The tracker retains both result versions before advancing the current view. On restart it completes any prepared publication, replays recorded price corrections, and finishes recalculation before accepting another batch. A conflicting history or active result hash stops recovery and preserves the evidence for review.

## Distribution scope and recorded share units

The canonical signal measures a split-adjusted **price return**. A $100 close followed by a $99 ex-dividend close produces −1% price movement. The cash distribution is excluded. A stock dividend with a supported share ratio changes units like a forward split. Neither the Massive splits endpoint nor Nasdaq's splits calendar provides comprehensive spinoff coverage. Price movement by itself cannot identify a distribution.

A known parent-company spinoff has no supported transformation. A reviewed issuer or exchange notice belongs in the versioned `00_project_control/market_action_notices.json` register. Each positive record identifies `ticker`, `kind` (`spinoff`), `effective_session`, the original HTTPS `source_url`, a retained repository-relative `source_path` and its exact `source_sha256`. The default empty register expresses no positive observations. A covered notice withholds the analytical batch and its active reuse while the effective date is inside the 52-week window. A positive, unexpected spinoff type in a Massive response is also retained by hash and remains blocking on retry. No return includes distributed subsidiary value.

The canonical snapshot identifies the latest covered share-change session for each ticker. After a known split, a prior position or authored threshold remains in its recorded units. The decision and held-risk reads withhold portfolio sizing, basis-relative change and threshold comparisons until the reviewed plan identifies that session in `share_units_reviewed_for_action`, binds the exact current positions CSV in its source list and has a post-effective-open account observation and review with the current quantity. Use the existing source-backed plan update and account intake. No provider event rewrites a holding, cost basis, past ticket, plan or sent artifact. A later edit to the bound inventory requires a new review before its units are reused. The split provider's published window bounds automatic detection. Earlier actions and unreported spinoffs require independent source review.

A completed, owner-recorded opening purchase after the effective day can independently establish the primary account's inventory units. The manual execution, confirmed fill and applied reconciliation must match the exact archived positions before and after the purchase. The opening must start from an absent position, and every later completed journal transition must carry that symbol's recorded shares, basis and opening date into the current inventory bytes. A mutable entry date alone cannot establish this. This proof permits account marks and basis comparisons only. Any outstanding plan review, trigger verification or draft blocker still applies.
