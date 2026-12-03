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

The market-wide ranking was last dated November 30. The existing earnings-calendar source verified zero of ten requested dates. The restricted calendar and ranking coverage limit independent discovery; the system still evaluated current issuer filings and qualifying dossiers. Material revisions enter the existing grouped research queue. The December 2 report records zero contemporaneous regular-session samples for the pending December 3 market-hours window.

The older production labels for daily brief, weekly conviction, weekly catch-up and production LLM shadow are retired. Superseded launchers are archived separately; the optional evaluation-only shadow label above remains disabled. The private integration publisher is the sole scheduled producer of the current daily, weekly and monthly shadow reports. [Production active-state policy](../../00_project_control/active_state_policy.md) · [Report registration and publication](../operational_integration/operations/README.md)
