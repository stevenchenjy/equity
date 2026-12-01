# Local assessment host availability

The production Mac runs local research and delivery workers. A saved schedule
does not establish that its host was awake when a slot was due. On October 22,
2026, the macOS power log recorded repeated Maintenance Sleep and DarkWake
transitions during both brief windows, despite the existing AC `sleep=0`
setting. The delivery ledger contained no October 22 SMTP claim or completion.
The morning sender also exhausted its pre-SMTP process budget; source-bound
publication validation and host availability are separate repair requirements.
Its finite child-process allowance is now 180 seconds, with the same final
pre-claim window checks, immutable archives, durable claim and unknown-send
fences. This allowance does not extend the short assessment's ten-minute
analytical budget or authorize a late send.

The dedicated `com.steven.equity_research.sessionawake` LaunchAgent checks
the actual Eastern operating day every minute. On exchange trading days from
08:00 through 16:15 ET it holds a bounded AC `PreventSystemSleep` and idle-sleep
assertion using `/usr/bin/caffeinate -si -t SECONDS`. It leaves the display
alone. The guard's operating period covers the existing full reviews,
collection handoffs, brief windows and last short check; it changes none of
their due gates or expiry rules. Early closes retain availability for the
existing afternoon full review. Weekends and exchange holidays take no
assertion.

After a verified source deployment, install just this guard with:

```sh
/bin/zsh /Users/messssi/LocalRuntime/equity/07_automation/scheduler/install_session_awake.sh
```

This dedicated installer does not restart or invoke either delivery worker.
The ordinary complete scheduler installer also installs the guard for future
reinstallations. Its status check includes the guard, and ordinary scheduler
uninstallation releases it. Confirm the loaded label, matching installed
template and actual `pmset -g assertions` result; a launchd entry alone is not
proof that a power assertion was taken.

This local guard cannot promise service while the Mac is powered off, the
user is logged out, or deliberate manual sleep overrides an assertion. It
also cannot start at 08:00 if the Mac is already asleep overnight: a launchd
interval is not a hardware wake request. October 22 verification found no
owner repeating morning wake in `pmset -g sched`; configuring one was not
possible unattended because `sudo -n` required an administrator password.
Do not request or store that password. On the existing local route, leave the
Mac awake, logged in and Codex running, or have the owner configure a morning
system wake. Hardware wake times use the Mac's local timezone, whereas the
research schedule above uses Eastern Time. Check the actual local timezone
before choosing a wake time. On a Mac in `America/Los_Angeles`, 07:55 ET is
04:55 PT during the November 30, 2026 pre-market window. The corresponding
owner-run command is:

```sh
sudo pmset repeat wake MTWRF 04:55:00
```

For an Eastern-time host, the equivalent local time is 07:55. Re-read
`pmset -g sched` first: `pmset repeat` replaces the repeating set, so
preserve any existing repeating owner requirements. This wake command does
not supply power-on, login or app-launch guarantees. Apple one-shot events
are separate. Future actual automatic claims and sends remain unverified
until their receipts exist.

The guard
does not turn the workflow into a cloud service or replace Codex for analyst
work. An unavailable host retains missed-slot evidence and existing late-send
prohibitions. On resumption it must not replay expired analysis or renew
trading instructions. Actual live claims, completion receipts and exact
SMTP archives remain necessary to prove research and delivery.

## Deadline-bound delivery resource class

October 23 live verification found a second, independent cause of missed
morning delivery: the delivery LaunchAgent used the Darwin background resource
class. Three installed attempts exhausted the 180-second allowance before a
durable SMTP claim. A read-only reproduction of the same five validation
stages took 197.516 seconds in that class and 39.572 seconds at ordinary
priority; both validated the same publication. The host was awake with the
operating-day power assertion active.

The delivery agent therefore uses `ProcessType=Standard`. The existing
180-second sender bound,
actual pre-claim window checks, immutable publication validation, duplicate
protection and unknown-send fences remain effective. A successful validation
or deployed agent is not evidence of SMTP acceptance.

The delivery agent has `RunAtLoad=false` and retains `StartInterval=900`.
Installing or logging in does not immediately invoke the sender; its first
normal poll can occur up to 15 minutes later. Use the dedicated delivery-agent
installer only while that job is idle. It synchronizes through the existing
runtime procedure, checks the exact no-immediate-run template and reloads only
this agent. It does not restart the refresh worker or replay a closed brief
window. The normal scheduler continues to own both mandatory briefs and only
otherwise eligible action or priority alerts.

```sh
/bin/zsh /Users/messssi/LocalRuntime/equity/07_automation/scheduler/install_dailydecision_scheduler.sh
```

Verify the actual loaded resource class, unchanged interval and subsequent
natural run receipts. Preserve any missed morning outcome; this repair does
not authorize a late catch-up message.

## Refresh resource class and isolated installation

The October 26 refresh repair also gives the refresh agent
`ProcessType=Standard`, preserving its 900-second interval and
`RunAtLoad=true`. This removes the avoidable Darwin background resource
restriction from the deadline-bound refresh. The delivery timing comparison
above does not establish an equivalent refresh speedup, and this resource
change alone does not prove that a failed stage, redundant market fetch or
missed short assessment is repaired. Actual stage, publication and subsequent
scheduled claim receipts remain required.

After verified source deployment, install only an idle refresh agent with:

```sh
/bin/zsh /Users/messssi/LocalRuntime/equity/07_automation/scheduler/install_dailyrefresh_scheduler.sh
```

This dedicated installer checks the target before and after runtime
synchronization and preflight, validates the exact template, and replaces only
the refresh launcher and LaunchAgent. It refuses a running or unknown target
state; it never restarts or invokes the delivery agent. Existing runtime locks,
source validation, stage failure states, email windows and duplicate protection
remain effective.

Because refresh retains `RunAtLoad=true`, bootstrap can immediately invoke its
existing due-state scheduler. An installation-time run is operator-initiated;
it is not evidence of a later natural scheduled run. Install while idle, then
separately inspect the loaded resource class, unchanged interval and actual
natural run receipts. An after-window no-op verifies neither a market recovery
nor a short assessment. Live scheduled verification remains pending until the
applicable actual receipts exist; closed windows are never replayed.

## Release-bound host heartbeat and failover

Each existing verified daily scheduler wake records a local redacted heartbeat.
A full refresh records its owned child exit and a successful handoff only after
its retained worker state, required source session, accepted generation, live
account-input version and rendered publication validate together. Later polls
keep the original worker and analyst clocks. The host uses at most three seconds
for a poll. After a successful refresh, full publication validation can use up to
60 seconds of the existing supervisor deadline's remaining time. A failed refresh
can use up to 12 remaining seconds to record its failure. Budget exhaustion
produces unverified status.

The private mode-0600 receipt is
`00_project_control/run_logs/runtime_heartbeat.local.json`. It contains the
release and qualification digests, heartbeat and worker clocks, expected and
observed short-review work, latest independently retained short-analyst
completion time, unresolved incident count, source session and publication
generation. It excludes account balances, positions, tickers, trade drafts,
owner messages and recipient details. The analyst clock covers the typed short
review ledger. Other analyst work requires its own independently verified
receipt.

The existing external equity monitor may evaluate a heartbeat received through
an authenticated channel. This repository provides the producer and read-only
receiver. A deployment operator must separately establish the authorized
transport and verify independent receipt. The receiver requires the expected
release, a pulse within two scheduler intervals, a fresh accepted publication
after the reported outage, current account inputs, resolved operational
incidents and external reconciliation for the same generation. An elapsed
short review that required analysis also needs a verified analyst receipt. A stale pulse means the observer lacks recent evidence. It cannot
establish whether the Mac lost power, went to sleep, lost its network, or had
a worker failure. The verdict grants no trade or notification authority and
does not change the existing monitor or its schedule.

```sh
python3 09_scripts/equity_research/runtime_heartbeat.py \
  --received "$trusted_received_file" --expected-release "$accepted_commit" \
  --fallback-since "$outage_started_at" --reconciled-generation "$reviewed_generation"
```
