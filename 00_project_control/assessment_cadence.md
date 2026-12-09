# Daily reviews, short assessments and delivery

Owner approval: October 21, 2026. The new delivery and short-assessment
contract takes effect October 22, Eastern Time. Deployment and future
execution are separate claims; consult the actual runtime receipts.

## Research cadence

Keep the substantive reviews at 08:45 and 13:45 ET on weekdays. They own the
longer company valuation, countercase, allocation and maintained-plan work.
Short assessments supplement this work at 09:30, 11:00, 12:30, 14:00 and
15:30 ET, a 90-minute cadence beginning at the regular market open. The
existing exchange-session and early-close calendar suppresses short checks
on holidays and after the actual close. A late wake does not replay a day's
missed assessments or renew an expired instruction.

Each short assessment has a ten-minute budget and selects one or two useful
items: urgent held risk, new official company evidence, approaching earnings,
changed account records, or a precise unfinished analytical task. Preserve
durable partial work and its next step. Unchanged inputs may support further
analysis of an unfinished case; they do not justify repeating a completed
narrative or the same unavailable external dependency at every wake.

The short worker uses nonblocking runtime/pipeline admission, durable slot
reservations and source-bound completion receipts. It does not wait an hour
behind another refresh, overlap an active assessment, refetch the full EOD
universe at every wake, send mail or execute trades. Bounded official-news
and earnings-calendar checks supply fresh public context. Their success is
not analyst completion. The October 22 owner-approved
[intraday observation and risk overlay](market_intraday_risk.md) additionally
collects all held symbols during a real admitted claim. It validates original
Nasdaq Last Sale responses, explicit current trade clocks, complete coverage
and a bound canonical prior close. These dated observations supplement the
completed-close decision; they never replace its price history or entry gates.
Missing, partial or expired marks cannot establish a current portfolio loss.

Accepted research still uses the existing writers and lock order. Release
mutation locks, run the full operator-safe no-send recomposition after an
accepted amendment, and inspect current final outputs. A failed or expired
claim retains its history. The deterministic capital engine remains the
only source of eligible quantities, prices and portfolio-changing drafts.

Public collection can change exact publication bindings even when its news
or calendar meaning is unchanged. A short claim reports this separately as
`publication_recomposition_required`; it cannot retire itself as unchanged
or complete a no-action result while those bindings are stale. For public-only
changes with unchanged account, market and analyst stores, release mutation
locks and use the claim-bound offline publication refresh:

```sh
/Library/Frameworks/Python.framework/Versions/3.13/bin/python3 /Users/messssi/LocalRuntime/equity/09_scripts/equity_research/run_short_publication.py --root /Users/messssi/LocalRuntime/equity --claim-id CLAIM_ID
```

This rebuilds the existing downstream incorporation, valuation, portfolio,
decision, risk and final publication closure without repeating SEC network
collection, objective research, escalation or experiments. It preserves the
ten-minute deadline and has a separate receipt; it is not a passed full research
refresh or completed company analysis. Every final gate and exact email binding
still passes. Changed account/market bytes, actual analyst amendments, corrupt
sources or rewritten collector history cannot use this route. The opportunity
journal is mixed: only append-only events passing the full existing source,
hash-chain, owner and timestamp validation count as collector observations.
Real analyst transitions still require accepted record receipts and the
full declared no-send refresh stage set, including the offline intraday risk
projection. Completion checks derive that required set from the deployed code,
not an older fixed stage count. An elapsed claim becomes durably expired on the next
claim/completion entry, including an out-of-window wake, without replay.

The short closure and exact post-delivery closure pass `--publication-only`
to the existing decision composer. Its capital decisions, holding risk,
decision readiness and source-validated coverage remain current. Optional
swing, benchmark and earnings-survival studies explicitly show
`deferred_to_full_review`; this path does not run their experiments or append
study observations. The ordinary full review still performs those stages.
Publication and analytical completion re-read the actual clock after their
final expensive validations and refuse success at or after claim expiry.

Read-only journal validation still checks every event, transition, historical
clock and source receipt. When a caller needs only validation, it omits the
historical result copies that would otherwise be discarded. Direct file-hash
lookups check the file identity each time. A transaction proves each distinct
journal source locator once and rechecks its resolved path and file identity at
exit. Every receipt still validates its own clock and expected digest. Intake
and objective work may reuse byte digests across transactions within one
invocation when the complete file identity matches. Each transaction keeps its
final mutation check. Each short publication child has a 75-second limit except
decision composition, which may use up to 150 seconds. The December 9 production
decision took 122 seconds. The extended allowance reserves 125 seconds for the
four remaining stages, final validation and analyst completion. Nineteen
December 1–8 completed claims took a median 122 seconds from the end of
decision composition to the accepted analyst receipt. Late retries retain the
ordinary allowance of up to 75 seconds. The worker recomputes each allowance
against the original ten-minute claim expiry. Calendar row-order changes alone
do not append a new research
observation. A changed raw issuer-row digest still requires review.

A truthful degraded, zero-order full publication can document the
remaining public-data failure for a no-action result; it is not a passing
research refresh or an accepted analytical amendment. Accepted amendments
retain their stricter completion requirements.

The local host also needs actual operating-day availability; see
[Local session availability](session_host_availability.md). An installed active
schedule is not proof that a sleeping host ran or that SMTP accepted a message.

## Refresh recovery and short-slot protection (October 26 repair)

The scheduled refresh validates a separate immutable market-stage admission
receipt before choosing the existing snapshot-reuse path. The receipt binds the
complete configured and current held-symbol coverage, exact latest completed
session, canonical output bytes, retained unadjusted history and source lineage.
Every reuse revalidates those inputs. Changed, missing, corrupt or stale evidence
requires normal collection; a saved readiness flag never establishes success.
Market admission does not pass research, complete a company model or authorize
publication or email. Interrupted and failed downstream stages remain failed.
Normal scheduled full refreshes still perform their bounded public news,
calendar, discovery and objective work independently of EOD snapshot reuse; an
unchanged close is not evidence that company or event research is current.

Before news collection or reserving a refresh slot, the refresh scheduler checks
whether its bounded run could overlap an exchange-open short-assessment slot or
that slot's existing admission and work budget. A conflict returns promptly with
a durable deferral and consumes no refresh slot. A later normal poll can perform
still-due refresh work inside its existing useful window. This does not replay
short checks, extend their grace or change either daily brief window. Actual
host and app availability remain necessary for an automatic analyst wake.

Full refreshes retain incremental stage progress, an internal total work budget
and a separate final reporting allowance within the unchanged parent bound.
An unrun required stage is recorded as budget-exhausted, never inherited as a
prior success. If the parent deadline is reached, the scheduler terminates its
own process session and stage groups, then waits for cleanup before releasing
the runtime lock. No independent worker is terminated. The refresh-only installer and
Standard resource class are documented in session_host_availability.md; their
installation is separate from proof of a natural scheduled run.

Status-only briefs use the same visual card shell as full briefs while retaining
an explicit status-only label and no trading instruction. Historical sent
paragraph-format artifacts remain immutable and exactly verifiable. This visual
change does not alter typed status admission, purposes, duplicate comparison,
unknown-send protection or the two mandatory daily checkpoints.

## Publication recovery after verified delivery

A successful SMTP completion appends the delivery ledger that is also bound by
current capital and follow-through outputs. The completed send remains immutable;
its exact ledger change requires a new current publication. The existing decision
scheduler performs a separate bounded offline closure through
`post_delivery_publication.py` after proving the new durable claim, matching
completion and original decision/text/HTML archive hashes. It rebuilds the daily
decision, workflow evaluation, capital validation, evidence packet and current
status. It does not repeat market collection, public research or objective work,
create a research slot, or mark the full research refresh complete.

The recovery preserves exact account, market and analyst inputs, the original
ledger prefix and all delivery and unknown-send fences. A changed or corrupt
input remains an explicit dependency. A pending recovery may resume on an
existing natural scheduler poll only after its source proof and remaining
protected time budget pass again. The combined pre/post recovery work has a
180-second allowance, with each stage at most 75 seconds, within the existing
parent process bound. An approaching short slot or active claim defers recovery;
it does not admit an early claim or extend an existing one. A reservation whose
aware expiry has passed no longer holds recovery, even if the assessment worker
has yet to record its expiry. The worker retains ownership of that history.

A quantity withheld solely because its exact earlier delivered instruction still
requires reconciliation is retained advice, not a new withdrawal. This existing
quiet rule requires verified archive and follow-through evidence, unchanged
account and workflow inputs, and identical capital source bindings except for
the delivery ledger. A changed business, valuation, price, account or other
nonclock condition retains the existing changed-action evaluation. A priority-only
message does not imply that omitted canonical drafts were delivered.

Recovery never invokes the sender. If publication fails after a verified send,
the SMTP completion remains recorded once and a separate failed/pending recovery
receipt retains the exact dependency. Invalid capital output remains blocked. The recovery failure does not change the prior delivery receipt or authorize an SMTP retry. Inspect actual current artifacts and a naturally
scheduled recovery receipt before calling this path live-verified.

## Two daily briefs

The normal morning (09:30–10:30 ET) and afternoon (14:30–15:05 ET) windows
each own one mandatory brief on a trading day, including a truthful no-action
conclusion. An unchanged recommendation does not suppress this checkpoint.
Existing polling and machine/SMTP availability mean this is a required
delivery attempt in the window, not an inbox-arrival guarantee.

When a current validated research handoff is unavailable, the required brief
uses a separately validated, current status-only artifact. It reports the
observed failed, pending or missing handoff without recycling old order
quantities or prices, relabelling stale research as passed, or bypassing any
investment gate. Original source receipts and unknown-send protection remain.
There is no late evening catch-up after a closed window.

The underlying `regular_delivery_mode=watch_or_action_change` and
`unchanged_daily_email=false` retain their original event-comparison meaning.
The separately adopted `mandatory_daily_briefs` purpose is what authorizes
an unchanged daily checkpoint; it does not falsify `send_recommended`.

## Extra action, priority and held-risk review alerts

The existing scheduled sender alone may send an extra alert while the exchange
is open. The October 21 action/priority route requires a material validated action change, including
withdrawal of a previously delivered recommendation, or a substantive
source-bound analyst research-priority change. A priority alert can state
which company should be researched first and why without implying that it is
eligible to buy. It identifies the evidence, remaining dependency and next
research step separately from order instructions.

The priority writer retains an ordered, bounded research judgment with actual
authorship time, sources and validity. It grants no allocation, model,
strategy-adoption or execution authority. Raw scores, watchlist movements,
calendar polling, source-arrival titles alone, clock changes and unreviewed
queue reshuffling do not independently authorize an alert. Intraday price polling,
a changed observation timestamp or a portfolio price-only decline does not
create a new loss threshold or email rule.

The November 8 owner-approved [standalone held-risk review route](standalone_risk_review_notifications.md)
separately permits a validated crossing of an already-approved current held risk
condition, or unavailable required held review/protection with unresolved
exposure. It requires neither a capital action nor an analyst priority change.
It inherits the five existing short slots and their fifteen-minute admission
grace, capped at actual exchange close, without extending the ten-minute worker
budget. The installed sender owns this human-review-only notification and the
existing configured recipient; workers still do not send mail. Absent, disabled
or future-dated permission cannot enable it. Identical risk states remain quiet.

Daily briefs and alerts have distinct durable purposes. Compare alert meaning
with exact archived delivery context, including claimed and uncertain sends;
do not search historical messages for an older convenient match. Identical
meaning stays quiet. A genuinely changed A-to-B-to-A sequence can be reported
without treating the new A as an old duplicate. A daily brief that covers the
same change prevents a redundant extra alert.

Preserve pre-SMTP durable claims, immutable bodies and all unknown-send fences.
A priority-only alert does not imply that omitted canonical drafts were sent,
filled or cancelled. Earlier delivered quantities and unresolved executions
remain in the existing follow-through and account reconciliation controls.
The owner-approved full-fill scenario remains explicitly hypothetical and
cannot supply actual funds or verified order outcomes.

## Boundaries and acceptance

The approved planning basis, combined SPY/QQQM core floor, aggregate stock
limit, absence of a fixed name cap, valuation thresholds, event/tactical risk
limits and human-only execution remain unchanged. No test mail or trade is
authorized by deployment verification.

Test unchanged mandatory checkpoints, changed priority without a trade, quiet
score-only churn, same-poll brief/alert deduplication, repeated alerts,
uncertain delivery, partial/unknown execution, source mutation, expired
plans, missing/failed refreshes, early closes, holidays, overlapping work and
late wakes. Inspect the actual deployed configuration, installed schedules,
no-send refresh and generated artifacts. Mocked SMTP tests establish code
behavior only; actual future execution and inbox receipt require their own
receipts.

## Operator entry points

The same-chat short heartbeat enters through the production Python runtime:

```sh
/Library/Frameworks/Python.framework/Versions/3.13/bin/python3 /Users/messssi/LocalRuntime/equity/09_scripts/equity_research/run_short_assessment.py --claim --refresh-public --root /Users/messssi/LocalRuntime/equity
```

`--check` is read-only. `--claim --refresh-public` performs the actual due,
calendar, active-claim and lock checks before any public request. Read its
returned receipt; a blocked or not-due claim is not completed analysis.

A completed claim uses `--complete --input PROPOSAL`. The deployed
`short_assessment.py` defines `equity_short_assessment_v1`, source-bound item
conclusions, actual accepted record identities, and explicit continuation.
Do not replace an unfinished result with a fabricated completed amendment.
Private transitions are retained under
`08_reviews/analyst_followthrough.local/short_assessments/<claim_id>/` and
current slot state under `00_project_control/run_logs/short_assessment.local.json`.

Substantive ordered-priority judgments use the separate admission CLI:

```sh
/Library/Frameworks/Python.framework/Versions/3.13/bin/python3 /Users/messssi/LocalRuntime/equity/09_scripts/equity_research/delivery_assessments.py --root /Users/messssi/LocalRuntime/equity --input PROPOSAL
```

Validate first, then add `--apply` while holding the documented mutation locks.
Read the current deployed schema before preparing a proposal. The writer
retains immutable inputs, sources, versions and history; its current view must
survive no-send recomposition. It cannot produce an order or allocate capital.

The normal fifteen-minute sender poll checks a due mandatory brief before an
intraday alert. A brief that already reports the current meaning covers that
meaning; a later poll does not send a second copy. A truthful status-only brief
contains no trading advice and does not erase the preceding verified advice.
Neither changing a delivery purpose nor a subsequent priority-only alert
clears an uncertain send or an unresolved earlier instruction.

## Short-review recovery and current publication

The existing decision scheduler reconciles short-review slots on normal wakes, including after close and over intervening approved sessions. The short-claim command uses the same journal. Recovery records missed work with its original scheduled time, detection time and immutable receipt. A late wake grants no new analytical or delivery authority. The read-only short check stays read-only. Current production status includes the last reconciled day, missed count, latest missed slot and the journal location.

Automation incidents use the cycle date, component, reason and optional job scope as their identity. Repeated observations reserve one local notification per active incident. A caller with corroborating recovery evidence resolves the matching identity. Completed, missed and ambiguous deliveries retain their independent records. The current-status JSON lists each open incident.

The decision, Markdown report, text and HTML briefs, continuity state, capital contract, held-risk projection and dependency queue share one immutable generation. The usual public paths resolve through the single current pointer under `08_reviews/decision_publications.local/`. Readers that need several files pin one generation with `decision_publication.snapshot_paths`. Account updates publish a complete pending, no-send generation until current research recomposes. Historical observations and the scheduled delivery ledger have independent writers and receipts.

From the deployed checkout, verify the eight current file hashes and print the generation identity with:

```sh
python3 09_scripts/equity_research/decision_publication.py --root "$PWD"
```

Recovery to an earlier generation-aware release uses the normal accepted-release procedure. Before a rollback to code that requires regular files, stop scheduling new work for the rollback and use the currently installed generation-aware code to materialize the exact verified generation. This operation acquires the runtime, pipeline, account and generation locks, checks each retained digest and keeps the generation history. An interrupted materialization can be retried with the same digest before switching revisions.

```sh
python3 09_scripts/equity_research/decision_publication.py --root "$PWD" --materialize-for-rollback "$verified_generation"
```

Each newly published decision manifest records the executing release revision, the accepted receipt digest and the supervisor revision when present in production. The publisher checks the external release selection, Git HEAD, clean release source paths and inherited supervisor identity. The installed `--feedback-refresh` worker may inherit only its parent’s locks. Its `accepted_runtime` binding names the checked external receipt and uses a null `supervisor_revision` when that marker is absent. A source-checkout rehearsal records its own revision and identifies its provenance. Generation IDs hash the complete manifest. Prior v1 generations retain their original IDs and their original provenance coverage.

The manifest repeats the decision’s guarded `account_input_version` and the workflow, capital, risk and strategy source bindings captured by composition. A missing input retains its explicit null digest. The manifest lists the recorded ends of applicable capital draft windows, maintained plan and swing candidate expiries, and the intraday risk expiry. The daily publication has no universal time-to-live. Readers continue to evaluate current source versions, the account, individual deadlines and delivery windows at use time. An account-update-pending generation carries the complete byte hashes of its pending outputs and awaits an analytically validated account version after the transaction completes.
