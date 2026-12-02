# Operating the Phase VI shadow portfolios

One macOS user job collects inputs and advances the five simulated books. A second user job checks the resulting ledger independently. Both run only while the user launchd domain is available. The collector reads the Phase V decision registry through a read-only SQLite connection and retrieves public closing bars. The release contains the research simulator and no broker integration. The operating status at a particular moment is available from the commands below.

## Stage and activate

Run these commands from the research checkout under the macOS account that owns the research state. `stage` copies the exact committed bytes of the 30 runtime dependencies, records each SHA-256 digest and the source commit, and imports the result in a separate isolated process. The name of the release directory is the SHA-256 of the canonical file-digest mapping. An edit to a dependency must be committed before staging. Stage can be repeated on the same tree.

```sh
cd /Users/messssi/Documents/equity/phase-vi-research
PHASE_VI_PY=/Library/Frameworks/Python.framework/Versions/3.13/bin/python3.13
"$PHASE_VI_PY" -m experiments.phase_vi.shadow.install stage
"$PHASE_VI_PY" -m experiments.phase_vi.shadow.install activate
"$PHASE_VI_PY" -m experiments.phase_vi.shadow.install status
"$PHASE_VI_PY" -m experiments.phase_vi.shadow.install audit
```

`activate` also stages the release and is idempotent for an already loaded matching service. On first load each job starts immediately. The collector's first run seals the actual registration time and policy digests. An audit just after startup can see the jobs before the first collector transaction completes. Repeat the audit once `last_attempt` is available. Registration, a completed market session and a simulated fill have separate counters. Before the December 2 anchor becomes due, a valid audit can have one registration, zero close packets, zero completed sessions and zero fills.

| User LaunchAgent | Interval | Private outputs |
| --- | --- | --- |
| `org.equity.research.phase-vi-collector-v1` | 15 minutes | Ledger, market receipts, inception and head witnesses, last attempt and success |
| `org.equity.research.phase-vi-health-v1` | 30 minutes | `health.json`, independent replay and diagnostics |

Launchd reads two matching property lists from `~/Library/LaunchAgents`. Both use the absolute Python 3.13 interpreter above with `-I -B` and a working directory under `~/Library/Application Support/EquityMultiHorizonResearch/releases/<digest>`. The runner verifies every packaged file before dispatch. The installed jobs run directly from Application Support, including the Phase IV/V dependencies, which avoids background access to the research checkout in Documents or Desktop. Public quote retrieval invokes the system curl executable. The install, capture and health processes use a private umask. The health reader uses a consistent SQLite snapshot and holds the collector's lock only while aligning the database head with the filesystem witnesses.

## Read the evidence

The private research home is `~/Library/Application Support/EquityMultiHorizonResearch`. `ledger.sqlite3` contains the immutable event sequence and derived indexes. `public_sources/` retains the compressed response bytes, keyed by the SHA-256 of the uncompressed bytes. `inception.json` and `head.json` independently witness the registered inception and chain head. Preserve the complete private directory, including any SQLite WAL files, together for recovery. A backup made after stopping the two jobs avoids a torn copy.

`install status` reads both launchd registrations, the release hashes, last collector attempt and the separate health receipt. The field `loaded` shows registration with launchd. A periodic job can be loaded and waiting between invocations. `health_report_stale` becomes true when the independent report is missing, more than 90 minutes old or over one minute in the future. `last_exit_code` and `runs` are returned when launchd supplies them.

`install audit` invokes the verified installed health code offline and returns a nonzero exit code on a failed, busy or attention state. Every health check verifies SQLite, the full event chain, the two witnesses, registered policy digests, actual close/intraday clocks and the due-session sequence. It compares collector status against committed state. A new chain head triggers a replay into a fresh temporary database, comparing archived event bodies, state and derived mark/watch tables. Each archived public market reference is also rebuilt from the raw response and its captured timestamp. At an identical chain head the scheduler can reuse a successful deep result for up to 24 hours. `install audit` always forces both replay and raw receipt reconstruction. A missing quote source, broken witness or unexpected release file warrants investigation. Only the separate health receipt and private operating logs are written by the audit.

A close appears under `pending_sessions` at 18:00 New York time and under `missed_sessions` if still absent at 18:30. A collector success older than one hour, a failed last attempt, or a missing verified decision source in the latest packet appears in `issues`. Late recovery increments `late_reconstructed_closes`. A busy writer gets a bounded wait, a retry classification and independent heartbeat check. A machine asleep or a user logged out cannot run either service. Check the age of the health report after returning. There is no off-machine alert or automatic rerun of real orders.

```sh
PHASE_VI_HOME="$HOME/Library/Application Support/EquityMultiHorizonResearch"
tail -n 30 "$PHASE_VI_HOME/collector.err.log"
tail -n 30 "$PHASE_VI_HOME/health.err.log"
cat "$PHASE_VI_HOME/last_attempt.json" "$PHASE_VI_HOME/health.json"
launchctl print "gui/$(id -u)/org.equity.research.phase-vi-collector-v1"
launchctl print "gui/$(id -u)/org.equity.research.phase-vi-health-v1"
```

## Recover, stop or resume

The next scheduled capture retries a failed session, processing at most five due closes per invocation in chronological order. Registration, order decisions, late flags and packet acquisition timestamps persist. SQLite rolls back an interrupted transaction. A committed packet with an older head witness is reconciled on startup only if the witness still exists on the same chain. The collector rejects an orphaned or conflicting witness. Retain the prior evidence directory for investigation if hashes disagree. The exchange calendar ends in 2028 and requires an updated published schedule before the first unsupported date.

To stop both jobs and remove their login schedules while preserving all release files and evidence, run the following from the checkout.

```sh
/Library/Frameworks/Python.framework/Versions/3.13/bin/python3.13 -m experiments.phase_vi.shadow.install stop
/Library/Frameworks/Python.framework/Versions/3.13/bin/python3.13 -m experiments.phase_vi.shadow.install status
```

Both jobs should report `loaded: false` and absent plist releases. A repeated stop is safe. Resume from the same committed release with `install activate`, then run `install audit`. For a different release, inspect the change and registration compatibility first. The installer requires the old jobs to be stopped before a release switch and checks ownership before modifying either job. It recognizes only the two Phase VI labels and its own expected property lists.

## Offline verification

The operations tests materialize a release in a temporary Application Support tree, preflight it using the absolute isolated interpreter, exercise simulated launchd responses, and verify public-response reconstruction, replay, receipt corruption, derived-table tampering, failed heartbeats, session grace and missed closes. The neighboring integration suite exercises journal retry and shadow book behavior.

```sh
/Library/Frameworks/Python.framework/Versions/3.13/bin/python3.13 -m unittest \
  experiments.phase_vi.shadow.test_operations experiments.phase_vi.shadow.test_independent -v
```
