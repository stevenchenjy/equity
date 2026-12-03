# Operational report delivery

A dedicated macOS user job publishes local Markdown and JSON reports. It reads the frozen Nasdaq journal, the Phase V recommendation registry and the five Phase VI shadow books. The publisher never starts any of their collection or simulated execution paths. Routine reporting and allowlisted broker reads use no model turns.

## Operate the job

Run from the integration checkout as the research owner.

```sh
cd "$HOME/Documents/equity/operational-integration"
OP_PY=/Library/Frameworks/Python.framework/Versions/3.13/bin/python3.13
"$OP_PY" -m experiments.operational_integration.operations.deploy activate
"$OP_PY" -m experiments.operational_integration.operations.deploy status
"$OP_PY" -m experiments.operational_integration.operations.deploy audit
```

The LaunchAgent is `org.equity.research.integration-reports-v1`. It runs on load and every 30 minutes in the logged-in user domain. The same job also wakes at every New York half hour from 09:30 through 16:00. These fixed clocks preserve the next scheduled sampling window after an earlier wake resets the interval. The 12:46 and 15:46 clocks on that label serve the registered QQQ quote-cost diagnostic. Activation checks the macOS timezone. The diagnostic runs before the normal report and broker reads, checks the registered exchange session and close, and produces an operational status before any eligible session or whenever independently reviewed market-data rights are missing. A sleeping or unloaded machine can miss a slot. Its dated record prevents later backfill or a duplicate sample. `activate` copies only committed dependencies to a commit-and-content-addressed release in `~/Library/Application Support/EquityOperationalReports/releases/` and imports the installed worker and broker adapter with isolated Python. Each start verifies the release files. Repeating activation reuses an identical service. Use `activate --replace` for an intentional, preflighted update. `stop` unloads only this agent and removes its login schedule while keeping private research state and deliveries. A manual retry of the installed job uses `launchctl kickstart "gui/$(id -u)/org.equity.research.integration-reports-v1"`.

## Verified deployment

On December 2, 2026, launchd delivered a daily, weekly and monthly in-progress report. All three reports retained their original JSON and Markdown hashes across a second invocation, the same-label clock upgrade and another invocation. The 50-file clock release from commit `24bf65dc` completed its second invocation at 16:26:51 New York time with exit code 0. The exchange clocks and the elapsed-time interval were visible in the loaded service. The private status reported authenticated discovery, a completed read probe and account sync, 681 registered decisions, zero sealed recommendation outcomes and zero completed shadow or Nasdaq return sessions. The QQQ diagnostic had zero economic observations before its first possible session. The final 61-file release added the after-close account reconstruction. Its live callback correctly showed `pending_close` at 16:32 New York time. Running that installed calculation twice on the existing genuine marked account pair produced one verified private account and household report. The after-18:00 path was exercised with synthetic evidence. The dated public verification receipt records the checks and hashes. [Deployment evidence](evidence.json)

## Private reports

`~/Library/Application Support/EquityOperationalReports/current.md` and `current.json` contain current sample sizes, broker capability status, open exceptions and registered checkpoint dates or counts. `reports/` contains immutable daily, weekly, monthly, Nasdaq-checkpoint and shadow-checkpoint publications. Every delivery directory holds `report.md`, `report.json` and their SHA-256 receipt. Each period has an initial in-progress edition while its marks accrue. Final daily reports use actual close seals. A week or month becomes final when its final registered exchange session has a sealed valuation. Period-end reporting uses only evidence available by that period's cutoff. Future seals cannot retroactively complete an earlier as-of evaluation. The first completed trading day after registration can still have no prior holding or fill.

Each period summarizes absolute and daily returns, six benchmark comparisons, exposure, drawdowns, financing and execution costs, instrument use, disposition and fill lineage. The instrument table measures return on prior marked positions, charges new fill costs by symbol and shows the cash/funding and basis residual separately in JSON. Registry markouts measure subsequent security returns, SPY and sector excess, close-based excursions and available probability error, grouped by original action and horizon. A period's counts use when a decision or outcome was sealed. The current overview uses the lifetime verified prefix. Small and overlapping samples are descriptive. Separate Nasdaq checkpoints publish the immutable results of the original 20/60/126-session test. The five-book checkpoints use the original 20/60/126/252/756-session records. Publication-time operating context is labeled separately from the investment evidence cutoff.

The source collectors can operate and advance while this job is stopped. On restart, the publisher enumerates sealed market closes and checkpoints and publishes missing eligible final bundles. An individual report is committed in private SQLite before either format is published. A restart recreates the original committed contents. Each report name is unique and no-replace publication rejects conflicting bytes. This provides consistent recovery after interruption between writing JSON and Markdown. Current summaries are replaceable pointers to the latest working observation.

## Broker reads and private account history

The publisher runs read-only official Codex MCP discovery once per hour. Under verified recent authentication it schedules a bounded QQQ quote/capability probe and account synchronization once per New York calendar day. A failed read can retry in a later hour. Market-data archive entitlement is never passed by the scheduler. Account data stays in the existing private broker root. The scheduled collector preserves the initial full year-to-date extract by content digest under `EquityBrokerResearch/scheduled/anchors/` and writes each new account/position/history capture separately under `scheduled/captures/`. The rolling range overlaps the last successful end date by six calendar days and widens after downtime. The operating database counts exact repeated rows, new identities and changed versions. Rows lacking stable identity support exact-row matching only. Incomplete reads stay partial. An accepted discovery receipt alone does not establish executable quotes or independent consolidated NBBO. Broker failures leave the portfolio reporting path available.

### After-close account reconstruction

On each exchange session the same publisher runs a second, private account reconciliation on its first callback after 18:00 New York time. It requires a same-day post-cutoff funds and positions receipt and full authenticated US history. It keeps earlier verified sections from the original year-to-date anchor or the last completed reconstruction, refreshes the entire final overlapping broker section, and checks consecutive microsecond coverage for cash, orders and fills. It carries historical order-fee evidence and uses the latest fees from the refreshed section. An incompatible account set or page grid requires a new full-range read. Incomplete reads retry in a later hour.

Each session has a private folder in `EquityBrokerResearch/scheduled/nav/YYYY-MM-DD/`. Its `completed.json` identifies the matched account extract, derived closing marks and private reconciliation. The current operating report links to the reconciliation. Each marks file binds the account digest and exchange date. A restart can recover a staged source, verified marks and an already completed report. A missed prior session is identified in operating status. A subsequently reconstructed history retains its actual observation time. Before the daily cutoff the report shows `pending_close`. The machine must be awake and the owner session loaded for a callback to run.

## Error reporting and maintenance

`last_attempt.json` describes the latest run. `notifications/current.json` and the numbered private notification receipts persist incident openings and recoveries. For each transition, the job also attempts a generic local macOS Notification Center banner. A successful submission cannot verify human display or receipt. No email, chat or other external notification is sent. The current report checks health timestamps, missed sessions, decision-source errors, the Nasdaq witness, registered job loading, broker authentication, deadlines for settlement evidence and the next exchange calendar. A stopped or sleeping computer cannot send a local banner. The separate audit includes the age of the last delivery.

```sh
"$OP_PY" -m unittest experiments.operational_integration.operations.test_operations experiments.operational_integration.operations.test_account_close -v
```

Tests exercise a real process exit after SQLite commit and partial file publication, restart, duplicate suppression, concurrent execution, incident opening and recovery, account history overlap, read-permission gating, duplicate job definitions, original checkpoint scheduling and instrument P&L reconciliation. All brokerage inputs in those tests are synthetic.

## Recommendation source compatibility

The recommendation job reads the production delivery ledger, which includes standalone risk-review notices and mandatory status-only briefs. Its December 3 adapter verifies each notice against its content hash, fingerprint, delivery purpose, fields and receipt before excluding it from the recommendation history. Ordinary recommendations keep the archived parser. Malformed or unidentified evidence still sets the collector to partial. The registered protocol, decisions ledger and check-point horizons use their original identities.

Run `python3.13 -B -m experiments.operational_integration.registry.compatibility verify` from the current research worktree to attest the installed collector against the frozen source and committed input adapter. The same command with `install` registers the compatibility release on the existing 15-minute job. The host audit includes its authoritative receipt.
