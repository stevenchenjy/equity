# December 3 operational verification

Inspected at Dec 03 15:33:14 Eastern. Twelve launchd jobs were loaded and their last exits were successful. Interval times below are estimates from recorded process exits. The overnight account job uses its capture receipt. The session-awake job is intentionally long-running. One additional registered LLM shadow evaluation remains disabled by policy.

| Responsibility | Service | Cadence | Last successful completion, ET | Next scheduled or estimated wake, ET |
|---|---|---|---|---|
| Decision delivery | `com.steven.equity_research.dailydecision` | 15 min | Dec 03 15:32:03 | ~Dec 03 15:47:03 |
| Research refresh | `com.steven.equity_research.dailyrefresh` | 15 min | Dec 03 15:25:02 | ~Dec 03 15:40:02 |
| Session wake support | `com.steven.equity_research.sessionawake` | 1 min | Dec 03 07:59:52 | Active wake through 16:15; next check ~16:16 |
| Research volume availability | `com.steven.equity_research.ssdmount` | 1 min and on mount | Dec 03 15:32:14 | ~Dec 03 15:33:14 |
| Production swing observer | `com.steven.equity_research.swingobserver` | 3 min | Dec 03 15:32:07 | ~Dec 03 15:35:07 |
| Decision registry | `local.equity.research.decision-evaluation-v1` | 15 min | Dec 03 15:28:27 | ~Dec 03 15:43:27 |
| Pilot qualification and risk | `org.equity.pilot.cash-monitor-v1` | 1 min | Dec 03 15:32:37 | ~Dec 03 15:33:37 |
| Investment intelligence and performance publisher | `org.equity.research.integration-reports-v1` | 30 min plus 16 scheduled market clocks | Dec 03 15:32:28 | ~Dec 03 15:46:00 |
| Private account evidence | `org.equity.research.local-account-evidence-v1` | Daily at 21:25 | Dec 02 21:25:04 | Dec 03 21:25 |
| Frozen Nasdaq rotation | `org.equity.research.nasdaq-shadow-v1` | 15 min | Dec 03 15:30:56 | ~Dec 03 15:45:56 |
| Five shadow portfolios | `org.equity.research.phase-vi-collector-v1` | 15 min | Dec 03 15:32:51 | ~Dec 03 15:47:51 |
| Shadow portfolio health | `org.equity.research.phase-vi-health-v1` | 30 min | Dec 03 15:32:39 | ~Dec 03 16:02:39 |
| Independent Nasdaq witness | User cron | Minutes 02, 17, 32 and 47 | Dec 03 15:32:02 | Dec 03 15:47:00 |

## Market and reporting evidence

The existing publisher verified 30 sealed reports, including today's daily, weekly and monthly previews. Its latest successful callback completed at 15:32:28 ET. The current Markdown and JSON matched their receipt digests. The most recent sealed regular-session report was `intelligence/2026-12-03/regular-1530`, completed at 15:30:14 ET.

The regular session had 13 successful authenticated observations, 18 complete subject-level book sets and 18 synchronized underlying/vertical observations with 18 provider-confirmed usable verticals. Firm atomic combination quotes observed numbered 0. Individual leg prices, timestamps, Greeks, volatility, open interest, displayed two-sided fields, availability of margin estimates and symbol-specific short-cost indications were evaluated. A net combination indication alone cannot establish an executable spread price. At 15:17 ET the publisher recorded 36 successful broker reads and no failed requests. Some contract books went stale in earlier samples. The source-clock and quote-age assessments remain in each original report.

At the 15:17 session cutoff, all 18 research rows were deferred or no-action, with zero executable native entry or exit instructions. Salesforce's October 31 filing has been incorporated. The model's adopted price target and horizon are still absent. Broker venue observations for Salesforce were timestamped 15:17:24 ET. The latest completed broad screen uses December 2 data. Zero of ten market-wide earnings-calendar dates were verified. The current counterfactual registry has 70 distinct decisions, 0 matured measurements and its next unresolved endpoint on 2026-12-04.

## Repaired operational failures

At 11:14 ET the production email ledger recorded a genuine standalone risk-review notice. Its archive has no recommendation field. The old input reader classified it as a malformed capital decision and the pilot suspended purchases. The adapter verifies its archived content digest, receipt fingerprint, risk-only schema and scope markers. Both neighboring capital publications went through the existing reader. Malformed decisions still fail closed. Existing research input, the frozen parser, its protocol, the original ledger and all portfolio specifications were preserved.

The decision service's 15:16:36 callback completed with zero input or price errors and 1,249 sealed decisions. The original verifier checked 1,250 linked ledger records and the original inception receipt. The local publisher cleared the incident at 15:17:55, followed by the pilot monitor at 15:18:42. The latest registry count at this inspection was 1249.

The 15:06:24 pre-upgrade ledger receipt was independently located at its exact original chain hash at sequence 1,181. A second compatibility check replayed all 25 archived status-only briefs and 9 standalone risk notices from their original delivery rows and content. All were correctly classified. The 166 in-window recommendation records remained available, and the mixed-input regression continued to reject malformed capital decisions and mismatched notice receipts.

The previous interval clock produced successive intelligence packets at 12:33 and 13:16 ET because a 12:46 diagnostic wake restarted the timer during a previously published slot. The native paper sleeve recorded 7 unavailable-packet callbacks and an inter-observation gap of 8.39 minutes. December 3 cannot count toward that sleeve's 20 complete sessions. Closing NAV can still be measured. The repaired publisher retains its 30-minute interval and the 12:46/15:46 diagnostic clocks. It now also has fixed 09:30–16:00 Eastern half-hour clocks under the same launchd label. The host independently verified all 16 installed wall clocks. This preserves the actual missed interval in the prospective record.

## Prospective books and due outputs

At inspection the five frozen shadow portfolios had their December 2 anchors and zero completed full sessions or simulated fills. Their December 3 closing evidence becomes due after 18:00. The frozen Nasdaq ledger had one prior completed session and one primary simulated trade. Its net return was +0.00973%, versus +0.00540% on the matched benchmark, with 0% drawdown. Four benchmark fills remain separate. December 3 Nasdaq collection becomes due after 17:00. The native cash DAY-limit trial had its December 2 anchor and zero simulated trades. The original seven remain separately evaluated. The $20 operational sleeve uses its own records.

The first actual 15:30 wall-clock publication sealed at 15:30:14 ET. All 36 broker reads in that slot succeeded. GEV, CRM and QQQ each had a complete subject-level book set with a synchronized underlying and vertical. The account-linked short-cost field was available for CRM and QQQ and absent for GEV. No firm executable atomic quote was verified. The publisher and minute pilot were subsequently verified on the same installed source revision `22bff488`. That revision passed all 58 installed pilot tests. At 15:32:36 the grant, account and controls were current, zero of seven original strategies qualified, and the $20 sleeve had zero eligible decisions and zero dispatchable intents. The two automated pilots together had zero submitted orders, fills and allocated capital. Separately directed owner activity is outside both pilot ledgers.

A simultaneous health publication at 15:28:27 temporarily hid the latest decision-registry receipt from a slightly earlier as-of read. The repaired service can acquire one new current snapshot when a healthy receipt is timestamped inside the actual read interval. All unrelated critical conditions continue to apply. A read-only replay across that exact receipt retained the unrelated Nasdaq freshness warning and cleared only the decision-registry overlap. Historical timestamps and journal records were preserved.

The report issuer maintains the daily, weekly and monthly previews locally. The next weekly final requires December 4 closing evidence and the December monthly final requires December 31 closing evidence. Completion of each future observation depends on its real source and a logged-in, awake Mac. Production remains at `0b68725d`. The full operational integration suite passed all 50 tests, including the malformed-receipt and clock-migration regressions.

[Operational guide](../operational_integration/operations/README.md) · [Frozen strategy and cash pilot rules](README.md)
