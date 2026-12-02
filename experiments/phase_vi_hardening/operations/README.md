# Operating verification

Run the following from the hardening checkout under the macOS user that owns the research services. The audit reads loaded jobs, their installed code, the current user crontab, private evidence and verified status. The JSON output contains aggregate counts, timestamps and code identities. It also works between callbacks while all six roles are idle. The detailed production and account data stays under its existing custody.

~~~sh
python3.13 -m experiments.phase_vi_hardening.operations.audit
python3.13 -m experiments.phase_vi_hardening.operations.storage audit
python3.13 -m unittest experiments.phase_vi_hardening.operations.test_audit
~~~

| Research role | Installed path and checks |
|---|---|
| Phase III Nasdaq collector | User LaunchAgent. Its ten-member content-addressed package must match Git. The inherited verifier replays the frozen inputs, checks the anchor and each appended record, and compares the complete live chain with the independent mirror. Its own status supplies the next eligible close, actual collection timestamp and fills. |
| Phase IV Nasdaq witness | One user-cron entry at minutes 2, 17, 32 and 47. Its digest must match the executable and scheduled receipt. It copies and checks the original evidence. During a qualifying outage its fallback acquires the same primary collector lock. The two roles share one primary ledger. |
| Phase IV account capture | User LaunchAgent at 21:25 local time, including weekends, and at load. Each installed file must match Git. The audit opens both the retained local checkpoint and the current database read-only, checks original blob hashes, seven preserved tables and foreign keys, and verifies capture since the most recently due scheduled run. Source coverage and account performance are distinct from this heartbeat. Pending account inputs are mutable workflow state. |
| Phase V decisions | Independent 15-minute LaunchAgent. The maintained receipt reader checks the verified release, original inception, chain head, recent completed attempt and price errors. The audit confirms that the earlier sealed prefix still exists in the growing registry. |
| Phase VI portfolios | One 15-minute LaunchAgent advances A–E. The installed 30-file hash manifest, recorded code commit, exact command and registered flags, original inception, session clock and last successful attempt are inspected. |
| Phase VI health | One 30-minute LaunchAgent on the same verified release. The audit checks the scheduled heartbeat age and forces a current independent replay of the evidence into a disposable database. Raw market receipts and derived projections are checked. |

The scheduler check inventories the current user's LaunchAgents, machine-wide LaunchAgents and LaunchDaemons, the current user's crontab, loaded research labels, and executing Python commands for the registered roles. It distinguishes an extra schedule from an idle loaded job. Arbitrary opaque wrapper scripts, another user's private scheduler and independent cloud systems are outside this local inventory. Six neighboring production job definitions are accounted for separately, including the previously unloaded shadow-evaluation label. The installed account capture has its established read-only source dependency on the runtime. A hardening command does not start or restart production. [Dated operating receipt](../evidence/operations.json) · [Local boundaries](../evidence/isolation.json)

## Failure and recovery

The installed health job writes local status. It marks an uncollected close pending at 6:00 p.m. Eastern and missed at 6:30 p.m. Eastern. These tools send no off-host notification. Re-run the on-demand audit when checking current operations or after a restart. Its calendar section gives both maintenance deadlines and returns an attention status once a review is due for the pinned release.

A nonzero exit from the audit, a missed session, stale heartbeat, changed release, source error, failed deep replay or changed witness warrants investigation. Read the private stderr and latest attempt for the affected role and compare its last verified head. A stale machine needs its user session restored and the normal callback retried. Preserve the original timestamps. Phase VI retries at most five due closes per invocation, flags late observations and rejects a fresh inception after the original deadline. Its unit tests kill a process inside a transaction and verify that replay resumes exactly once. Nasdaq recovery verifies the independent copy before falling back. Account restart tests retain the first accepted fact and conflicting supplements, and compare restored private vintages. A host administrator can rewrite local data and witnesses. External custody and physical disaster recovery require independent copies. [Phase VI recovery](../../phase_vi/shadow/OPERATIONS.md) · [Nasdaq custody](../../phase_iv/forward/README.md) · [Account recovery](../../phase_iv/account/README.md)

To reproduce the verified local restore of the December 1 account vintage, run the following from the research checkout. It calls the installed restore-only path in a temporary owner-only directory and publishes aggregate checks. [Restore receipt](../evidence/restore.json)

~~~sh
python3.13 -m experiments.phase_vi_hardening.operations.restore_check
~~~

## Disk and logs

The receipt measures all five private research roots, the eleven named stdout/stderr or cron logs and remaining filesystem space. Research state, release files, account records, price receipts and historical witnesses have indefinite evidence retention. The original jobs do not configure size-based rollover for these diagnostic paths. This branch adds an on-demand check at 16 MiB per log and a low-space flag below 2 GiB. These are maintenance indications and have no investment meaning. At the audit all logs were below the threshold. [Inventory and rotation implementation](storage.py)

~~~sh
python3.13 -m experiments.phase_vi_hardening.operations.storage audit
python3.13 -m experiments.phase_vi_hardening.operations.storage roll
~~~

The second command rolls only named diagnostic logs at or above the threshold. The archived file stays under the same private research root. A process that already has the old inode open can finish writing. The next open uses the newly created owner-only file. Tests exercise a late write, repeated rolls, symlink and hard-link rejection, and preservation of the ledger. Rollover retains bytes and does not reclaim disk space. If space becomes scarce, first copy closed diagnostic archives to approved private storage and verify their hashes before an owner-approved deletion. No additional schedule or automatic purge was installed.
