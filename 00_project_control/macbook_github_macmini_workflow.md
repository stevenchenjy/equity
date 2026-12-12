# Equity Research — MacBook → GitHub → Mac mini workflow

## Main Equity production boundary

This release process governs the household pipeline. [Separate Moomoo
installations](repository_layout.md#moomoo-services) have their own release
manifests. The [recurring assignments](ai_operating_decision.md#recurring-assignments)
live in Codex and verify the selected household policy at assignment start.
Changing the source checkout does not rewrite a saved assignment.

| Role | Path or service | Purpose |
|---|---|---|
| MacBook / iCloud authoring | `/Users/messssi/Desktop/equity` | Normal editing, Codex work, commits, and pushes |
| GitHub | `stevenchenjy/equity`, branch `main` | Authoritative committed code history |
| Mac mini iCloud copy | `/Users/messssi/Desktop/equity` | Authoring/reference copy only; never a scheduled runtime |
| Mac mini production runtime | `/Users/messssi/LocalRuntime/equity` | Authoritative scheduled execution working copy |

The runtime clone has its own `.git` directory and mutable files. Nothing in
it is symlinked to Desktop, Documents, Mobile Documents, CloudStorage, or the
safety snapshot. iCloud synchronization is not a deployment mechanism.

## Normal authoring and deployment

Review the candidate, including strategy bindings and changes to the release
workflow and tests. Push its exact commit to a branch under
`release-candidate/`. The Release acceptance workflow runs the complete
portable suite on Linux, independently runs macOS native checks, and tests
adapter admission and a representative composed, rendered and validated
publication. Use a full-history checkout. A pull-request merge SHA differs
from the source SHA. The release command checks a push run for the actual
candidate and both required job conclusions via GitHub's API.

From a trusted, reviewed copy of the release command on the production Mac,
qualify the exact 40-character SHA before advancing the production branch.

```bash
py=/Library/Frameworks/Python.framework/Versions/3.13/bin/python3
release=/Users/messssi/Desktop/equity/09_scripts/equity_research/release_acceptance.py
source_repo=/Users/messssi/Desktop/equity
runtime=/Users/messssi/LocalRuntime/equity
"$py" "$release" qualify --source "$source_repo" --revision "$candidate_sha"
```

Qualification creates a fresh clone, runs the complete native suite and each
installer independently, validates four strategy adapters and records the
representative JSON, text and HTML digests. The receipt records SHA-256 values
for the active config, strategy registry, CI workflow, installed refresh
launcher and the two daily job plists. Configure `gh` with read access to the
repository's Actions runs. Native logs and qualification receipts are retained
in the mode-0700 sibling directory `.equity-release-acceptance` outside Git.
Retain the qualification receipt digest printed by this command. Qualification
alone authorizes no worker or promotion.

For initial migration, ensure both legacy jobs are idle, record their installed
plists and loaded state, and unload those two jobs before changing remote
`main`. A waiting legacy process may already have imported the ungated sync
implementation. The bootstrap command checks that both services are unloaded.
Preserve the previous Git identity and protected-record snapshots. Advance
remote `main` by fast-forward to the reviewed SHA, then let its exact-SHA CI
finish. Bootstrap from the trusted source command while the two services are
unloaded. The command fetches the configured production origin under the
shared runtime lock. It revalidates the receipt, CI and installed files before
updating the checkout. Restore the two prior jobs using their retained installed
plists after successful bootstrap. Refresh retains its existing RunAtLoad
behavior. The decision job retains its existing scheduled windows.

```bash
"$py" "$release" select --bootstrap --revision "$candidate_sha" \
  --receipt "$qualification_sha256" --expected-head "$recorded_old_runtime_sha"
```

After bootstrap, newer remote commits can wait on `main` while the selected
revision continues to run. Promote a qualified SHA under the same lock.

```bash
"$py" "$release" select --revision "$candidate_sha" \
  --receipt "$qualification_sha256" --expected-head "$recorded_old_runtime_sha"
"$py" "$release" status
```

To roll back, read the exact previous revision and receipt from `status`.
Check private records and reconcile active evidence first. Select the recorded
pair under the runtime lock and verify the real scheduler/publication before
closing the incident.

```bash
"$py" "$release" select --rollback --revision "$previous_accepted_sha" \
  --receipt "$previous_receipt_sha256" --expected-head "$current_accepted_sha"
```

The first bootstrap has no accepted predecessor. If that migration fails
before activation, restore the two legacy services only when upstream still
matches the original deployment. With a newer upstream and a legacy wrapper,
keep the jobs unloaded until a qualified replacement can run. A code
rollback leaves financial records, generated publications and delivery
history at their current versions. If the prior code cannot safely read
current state or cannot validate retained inputs, qualify a forward repair.

Do not edit the production runtime to author code. Both daily
LaunchAgents use the shared wrapper through their configured entrypoints.

```text
/Users/messssi/LocalRuntime/equity/09_scripts/equity_research/run_runtime_scheduler.py
```

The wrapper obtains
`/Users/messssi/LocalRuntime/.locks/equity-research-runtime.lock` before it
inspects Git. The same advisory `flock` remains open through the scheduler
process, including any normal child pipeline. This serializes both schedulers
and prevents a later scheduled invocation from changing checked-out code
under an active run. A normal exit or crash closes the file descriptor, so no
stale PID file can permanently block execution. Because both LaunchAgents have
the same 900-second cadence, a contending invocation waits up to one hour for
the bounded active run to release the lock. It then evaluates its own cumulative
due state immediately instead of discarding the check and waiting another 15
minutes. A one-hour timeout is reported explicitly as an abnormal stuck-holder
condition; it does not mark a refresh slot complete or consume a decision
attempt. If a contended handoff or preflight crosses the ET cycle-date boundary,
the wrapper also fails explicitly and records that condition instead of letting
the scheduler silently reinterpret the queued check as a new day's work. The
wrapper passes the expected ET date through `exec`, and each production
scheduler validates it before reading or writing due state, closing the final
process-start boundary.

While holding the lock, the wrapper verifies all of the following:

1. the runtime is a normal clone with a private `.git` directory;
2. the top-level directory, `main` branch, `origin/main` upstream, and exact
   GitHub origin are correct;
3. code, configuration, and every non-evidence path are clean; the only
   permitted working-tree changes are append-only SEC ledger/audit/
   reconciliation rows, strictly named versioned acceptance extensions, and
   source-bound acceptance corrections with their exact content-addressed raw
   proofs; complete chains, audit bindings, issuer identity and raw hashes must
   validate;
4. `origin/main` can be fetched non-interactively, except for the bounded public-refresh-only verified-deployment fallback below;
5. local and remote ancestry is safe.

The selected revision must be reachable from the fetched upstream main
history. An unchanged accepted checkout can continue with validated
append-only evidence. Ahead or divergent history blocks execution. Changes to
the selected revision require a clean, reconciled tree and the registered
prior HEAD. Promotion uses `git merge --ff-only --no-overwrite-ignore`.
Explicit rollback uses a guarded branch checkout of the previous accepted
commit with the same protection for ignored files. Both operations recheck
the resulting revision and worktree.

Before starting the scheduler, the wrapper durably records the job and exact
commit in ignored local file
`00_project_control/run_logs/runtime_execution_log.csv`. The runtime
lock and this ledger are not committed.

## Failure behavior

| Condition | Result |
|---|---|
| GitHub has a newer descendant and the operator has retained the current pin | Record the accepted identity and continue on that revision |
| A qualified descendant has been selected | Fast-forward to that exact commit and revalidate |
| Valid append-only SEC evidence exists and HEAD equals `origin/main` | Validate file safety, extension hashes, chain continuity, and audit bindings; then run without altering HEAD |
| The operator requests a transition while runtime evidence is pending | Retain the current accepted revision and require evidence reconciliation |
| Any other tracked file is dirty, a permitted evidence file rewrites prior bytes, or an unknown untracked file exists | Fail closed before fetch; do not run |
| Runtime is ahead or histories diverge | Fetch the remote-tracking ref, leave local HEAD/worktree unchanged, do not run |
| Another run holds the runtime lock | Wait for the active bounded run, acquire the same lock, then evaluate this job's due state; after one abnormal hour, exit 75 with `runtime_lock_wait_timeout` without changing due state |
| Lock handoff or preflight crosses midnight ET | Fail closed with an explicit cycle-date error and do not reinterpret the prior check as current-day work |
| Explicit DNS or network-connectivity failure during public `dailyrefresh` | Continue only on the unchanged, wholly clean, previously verified deployment for at most 24 hours; see the bounded fallback below |
| Authentication, TLS/certificate, permission, unknown fetch error, or generic command timeout; any sender or sync-only fetch failure | Fail closed; the verified-deployment fallback cannot authorize these cases |
| Origin, branch, upstream, root, or `.git` is unexpected | Fail closed and do not run |

Failures go to the existing per-agent launchd error logs and, when the local
ledger can be opened safely, a fixed failure code is appended there. No
credential value is logged.

The wrapper intentionally excludes Git-ignored files from its status check.
That is what lets scheduler state, logs, market/evidence snapshots, decisions,
email briefs, locks, and other mutable artifacts survive a fast-forward.
Non-ignored untracked files are rejected except for the exact versioned SEC
acceptance-extension/correction filename patterns and content-addressed SEC
proofs explicitly referenced by a fully validated correction chain. An unbound
proof, a changed prior correction, or changed prior proof is rejected. Extensions
still require full chain and audit validation. See
[SEC acceptance corrections](sec_acceptance_corrections.md). If a future tracked path would overwrite
a local ignored file, Git itself refuses the fast-forward and the wrapper fails
closed.

## Bounded collection continuity during network failure

A successful online synchronization of a wholly clean runtime records the exact
root, origin, branch, deployed commit, and aware verification time in the ignored,
owned mode-0600 file
`00_project_control/run_logs/verified_deployment.local.json`.

Only the live `dailyrefresh` public-data job can reuse that verified deployment
when Git reports an explicit DNS or network-connectivity failure. Its receipt
must be no more than 24 hours old and cannot be from the future. Local HEAD,
cached `origin/main`, the selected release, and the connectivity receipt commit must all match. Full repository
identity and cleanliness checks run again; even valid but uncommitted SEC
evidence appends prevent this conservative fallback. Receipt links, unexpected
ownership/permissions, changed origin/branch, dirty files, unknown untracked
files, known newer remote state, or a changed local commit remain blocking.

The execution log records `verified_deployment_network_fallback`, so a successful
collection does not imply Git synchronization succeeded. The fallback never
renews its receipt age, merges code, changes credentials, resets due-state,
weakens data freshness checks, or sends email. Online synchronization is retried
normally on the next launch. The daily decision/sender and operator `--sync-only`
paths always retain strict online synchronization. Authentication, certificate,
TLS, permission and unknown errors are never treated as DNS failure.

This keeps bounded public collection available on a known deployment; it cannot
make unavailable data providers succeed or authorize publishing stale decisions.

## Runtime operations

Safe checks (no fetch, pipeline, provider, SMTP send, broker access, or order):

```bash
/Library/Frameworks/Python.framework/Versions/3.13/bin/python3 \
  /Users/messssi/LocalRuntime/equity/09_scripts/equity_research/run_runtime_scheduler.py \
  --job dailyrefresh --safe-check
/Library/Frameworks/Python.framework/Versions/3.13/bin/python3 \
  /Users/messssi/LocalRuntime/equity/09_scripts/equity_research/run_runtime_scheduler.py \
  --job dailydecision --safe-check
```

Operator-requested sync without scheduler execution:

```bash
/Library/Frameworks/Python.framework/Versions/3.13/bin/python3 \
  /Users/messssi/LocalRuntime/equity/09_scripts/equity_research/run_runtime_scheduler.py \
  --job dailyrefresh --sync-only
```

Status:

```bash
/bin/zsh /Users/messssi/LocalRuntime/equity/07_automation/scheduler/check_daily_scheduler_status.sh
```

Installed logs remain outside both repositories:

```text
/Users/messssi/Library/Logs/equity_research_dailyrefresh.out.log
/Users/messssi/Library/Logs/equity_research_dailyrefresh.err.log
/Users/messssi/Library/Logs/equity_research_dailydecision.out.log
/Users/messssi/Library/Logs/equity_research_dailydecision.err.log
```

Do not repair a dirty, ahead, or divergent production clone automatically.
Inspect it, preserve any evidence, and resolve it as an explicit maintenance
operation. The verified safety snapshot is not part of this workflow and must
remain untouched.

## Absolute-path audit

The two active daily plist templates and their installer/status tooling point
to `LocalRuntime`. Phase5R Python runtime paths derive `ROOT` from the checked
out script location and therefore work in both authoring and runtime clones.
The [historical recovery index](../11_archive/README.md) records retired
launchers and their original paths. They are excluded from production entrypoints.
