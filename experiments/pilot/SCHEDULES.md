# Equity operations schedule

Host inspection on December 02, 2026 at 21:49:10 EST. The job inventory combines installed plists, the loaded launchd configuration, individual exit codes, macOS process lifecycle logs, the user crontab, running processes and owner-private report receipts. Times below are Eastern. Interval estimates use the latest completed callback plus its configured interval. Sleep, runtime and launchd coalescing can move the next callback. A successful check can find no work due.

| Job and responsibility | Frequency | Last successful callback | Next callback at inspection | Latest finding |
|---|---|---|---|---|
| **Production decision delivery window** · `com.steven.equity_research.dailydecision` | Every 15 min | Dec 02 21:39:08 | ~21:54:08 | The latest callback found no current delivery purpose. Morning and afternoon publication remain conditional. |
| **Production research refresh** · `com.steven.equity_research.dailyrefresh` | Every 15 min | Dec 02 21:39:49 | ~21:54:49 | The December 2 refresh slots were complete. The next market-date refresh is December 3 at 08:00, with an independent 13:30 run. |
| **Session wake support** · `com.steven.equity_research.sessionawake` | Every 1 min | Dec 02 21:48:49 | ~21:49:49 | Wake policy checked. |
| **Optional LLM evaluation** · `com.steven.equity_research.shadoweval` | Disabled | Nov 16 09:08:52 | None | Explicitly disabled in launchd and excluded from canonical readiness by policy; last logged completion Nov 16 at 09:08:52. |
| **Research volume availability** · `com.steven.equity_research.ssdmount` | Every 1 min and on mount | Dec 02 21:48:35 | ~21:49:35 | Checks every minute and on a mount event. A healthy check can be silent in the application log. |
| **Production swing observation** · `com.steven.equity_research.swingobserver` | Every 3 min | Dec 02 21:48:47 | ~21:51:47 | Conditional whole-market research observation and receipt. |
| **Decision capture and checkpoint evaluation** · `local.equity.research.decision-evaluation-v1` | Every 15 min | Dec 02 21:48:14 | ~22:03:14 | 753 sealed decisions and zero completed checkpoint outcomes at inspection. |
| **Daily investment intelligence, discovery, account, market and performance reports** · `org.equity.research.integration-reports-v1` | Every 30 min and 12:46 / 15:46 daily | Dec 02 21:37:34 | ~22:07:34 | Latest instrument report observed 38 successful authorized reads and one missing or stale venue book. |
| **Private account evidence** · `org.equity.research.local-account-evidence-v1` | Daily at 21:25 | Dec 02 21:25:04 | Dec 3 21:25 | The scheduled capture found zero new source versions; Chase completeness remains unresolved. |
| **Frozen Nasdaq strategy and benchmarks** · `org.equity.research.nasdaq-shadow-v1` | Every 15 min | Dec 02 21:43:54 | ~21:58:54 | One prospective strategy session. The next Nasdaq close becomes collectible Dec 3 at 17:00. |
| **Five shadow portfolio books** · `org.equity.research.phase-vi-collector-v1` | Every 15 min | Dec 02 21:47:00 | ~22:02:00 | December 2 anchor is sealed. December 3 is the first full session. The regular close is 16:00; the collector seals after 18:00. |
| **Five-book health, risk evidence and independent replay** · `org.equity.research.phase-vi-health-v1` | Every 30 min | Dec 02 21:31:50 | ~22:01:50 | Latest health pass found no missed closes or open issues. |
| **Independent Nasdaq witness** · user cron | Minutes 02, 17, 32, 47 each hour | Dec 02 21:47:01 | 22:02 | Independent receipt reports one prospective session, one primary fill and four benchmark fills. |

## Generated reports and due observations

| Output | Latest sealed cutoff | Verified local publication | Next eligible output |
|---|---|---|---|
| Daily shadow performance | Dec 02 18:01:49 | Dec 02 18:16:37 | Dec 3 preview on the first callback of the market date, then final after its 18:00 evidence gate. |
| Weekly shadow performance | Dec 02 16:21:41 | Dec 02 16:21:41 | Next daily preview Dec 3. First weekly final on the publisher callback after the Dec 4 closing valuation is sealed. |
| Monthly shadow performance | Dec 02 16:21:41 | Dec 02 16:21:41 | Next daily preview Dec 3. First December final on the callback after the Dec 31 closing valuation is sealed. |
| Market and issuer research | Dec 02 19:37:21 | Dec 02 19:37:21 | The next eligible market-date report window opens Dec 3 at 07:00. First genuine regular-session verification is on a callback from 09:30 until close. |

The frozen portfolio-health receipt reported zero open issues. The publisher’s open-issue list was empty. The JSON and Markdown of each displayed report matched their recorded receipt hashes. Weekly and monthly closed-period performance are pending their actual period ends. Owner-private source values stay in the existing report directory.

## Discovery recovery

The December 2 morning run started at 08:08. Its advisory budget guard recorded exit 124 and skipped the broad-market and calendar stages before either could start. Later 08:54, 13:09, 13:52 and 16:33 runs reused validated input snapshots. The last broad rank incorporated in the December 2 publication was November 30.

At 21:54:53 the existing public-market collector finished a single bounded refresh under the production runtime and daily research locks with the established market-data authorization. Reopening its normal private cache through the independent loader verified the December 2 session, 12,713 grouped market rows and 10,907 classified securities. Of those, 1,839 stocks and 587 ETFs passed the screen. The collector retained the ten leading symbols in each group. The previously published daily packet still carries November 30. Adoption of the recovered rank is due at the next canonical research publication; future publications retain their own observation times. The scheduled refresh continues to give required canonical stages priority when an advisory stage exceeds the available time budget. The next regular full public-data slot opens December 3 at 08:00.

A separate calendar scan finished at 15:32:34. It recorded ten non-rate-limit HTTP failures for the ten December 2–15 dates and verified zero days. An independent request to the official December 3 calendar endpoint at 21:52 received HTTP 403. A check of the registered provider policy, both read-only broker adapters and all 153 archived calendar scans found a single configured exchange-calendar source. All 208 archived observations intersecting the ten target dates were recorded as failed. Existing issuer filings and current dossiers remain available for specific companies. Full calendar coverage awaits acceptable responses from the provider on a subsequent scheduled public refresh. The last December 2 instrument report has zero genuine regular-session samples for the pending December 3 window.

The older production labels for daily brief, weekly conviction, weekly catch-up and production LLM shadow are retired. Superseded launchers are archived separately; the optional evaluation-only shadow label above remains disabled. The private integration publisher is the sole scheduled producer of the current daily, weekly and monthly shadow reports. [Production active-state policy](../../00_project_control/active_state_policy.md) · [Report registration and publication](../operational_integration/operations/README.md)

## Live installation and reporting handoff

The independent pilot monitor was added after the inventory above. The existing integration publisher was updated in place. Both loaded releases came from commit `808b2458`. This brings the active inventory to twelve launchd jobs and the independent Nasdaq cron witness. The optional LLM evaluation remains disabled.

| Job | Frequency | Last successful callback at handoff, Eastern | Next estimated callback, Eastern |
|---|---|---|---|
| Pilot qualification, risk suspension, order supervision and reconciliation · `org.equity.pilot.cash-monitor-v1` | Every minute. Flat after-hours accounts receive a full evaluation every 30 minutes. | Dec 02 21:59:05 | ~Dec 02 22:00:05 |
| Existing integration publisher · `org.equity.research.integration-reports-v1` | Every 30 minutes, plus 12:46 and 15:46 | Dec 02 21:57:40 | ~Dec 02 22:27:40 |

The full pilot evaluation at Dec 02 21:57:04 verified the live grant and current account. The updated publisher included its zero eligible strategies, zero orders and zero fills in the current report. All ten previously sealed reports still matched their receipts. The next daily intelligence window opens December 3 at 07:00 Eastern. Regular-hours quote and book evidence, and the five portfolios’ first full close, are pending their actual observations.

[Operational verification](VERIFICATION.md)
