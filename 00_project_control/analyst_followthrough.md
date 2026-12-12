# Recurring analyst follow-through

Codex performs the source review, investment analysis, comparison and thesis
maintenance for main Equity. Use validated writers for changes. Deterministic
components reconcile accounts, calculate exposure, enforce policy and check
execution prerequisites. The owner decides and executes main Equity trades.
No assignment here operates or expands the separate Moomoo Pilot.

At each assignment start, run the installed `assignment_policy.py --assignment ID`
as specified by the recurring prompt. The four IDs are `automation`,
`market-hours-short-equity-assessments`, `extended-hours-equity-research` and
`long-term-equity-entry-watch`. Record `policy.version`, `config_sha256`,
`revision` and `receipt_path` even on a quiet run. A rollout check cannot
replace this receipt. Follow the verified cadence and the individual prompt's
work and write scope. On verification failure retain the exact failure, withhold
dependent allocation conclusions and publication, and continue independent
read-only research. Recheck if the installed inputs change.

The production writer, claim and no-send instructions below apply to full
reviews and admitted short assessments within their respective scopes. The
extended-hours and long-term watch assignments retain their own private
records and hand off production changes for validation. Only their existing,
separately authorized alert paths may use Gmail, under the applicable watch
rules and duplicate checks. Keep provider acceptance, exact Sent verification
and inbox arrival distinct. Those assignments do not use the production sender
or SMTP.

On every full review and admitted short assessment, check the
[held-company research checkpoints](#held-company-research-checkpoints)
after urgent held-position risk and before ordinary candidate research.

Account planning authority now follows [the October 9 owner-approved local-record policy](account_record_authority.md). When its private approval is active, use local cash, holdings and known order commitments for conditional manual plans. Do not request a fresh broker snapshot solely for age, completeness flags or estimated-cash labels; preserve those facts as execution checks. Actual arithmetic/order/feedback contradictions and company/strategy requirements remain effective.

The October 27 [multi-strategy workflow](multi_strategy_workflow.md) separates
growth, index-core, the existing five-session tactical route and experimental
swing research. Inspect the current decision's source-bound strategy-framework
`analyst_handoff` alongside the authoritative queues below. It explains existing
outcomes and names bounded next work; it cannot admit a trade, clear a blocker,
extend a plan or replace a maintained conclusion. Continue independently useful
research from the existing chat without requiring a new owner prompt. Unproven
5–14-day methods stay experimental until exact reviewed adoption; preserve the
existing capital-risk limits and human-only execution.

The [review-window swing workflow](swing_review_window_workflow.md) adds a
separately versioned zero-capital study and focused outside-universe history.
Inspect current `swing_candidates` and `outside_universe_handoff` in the short
context when selecting useful company work. A technical setup still requires a
sourced growth case, countercase, event review and feasible entry/risk judgment.
The public-only window observer adds no analyst slot, completed conclusion or
email purpose. Preserve its original observation clocks and failed attempts;
never substitute a daily opening price for a later owner-window observation.

During these same reviews, inspect the
[earnings-survival study](earnings_survival_study.md) and its source-bound
release-confirmation dependencies after urgent held risks. When retained
official results evidence supports confirmation, use
`run_earnings_survival.py --root ROOT --confirm-release PROPOSAL` to check,
then `--apply`. The CLI acquires runtime, pipeline and study locks in order;
do not invoke it while already holding those locks in a parent process. The
analyst obtains and validates the official evidence; do not ask the owner to
invent a release clock or research case. Missing or unsupported evidence stays
an explicit dependency. This adds no review slot, delivery purpose, capital
authority or change to the five-session tactical review limit.

For an active `daily_decision.json:capital_deployment_escalation`, immediately
prioritize its `research_priority_tickers` and exact evidence/valuation gates.
Compare quality holding additions, the strongest researched growth case and
diversified core/growth under the unchanged deployment criteria. Complete the
missing sourced business, valuation, countercase and maintained-plan work in the
same analyst run where the evidence permits it; retain the precise missing source
or failed gate when it does not. Publish a positive conditional draft through the
existing validators whenever a candidate qualifies. Do not leave cash merely
because the normal shortlist failed: record each candidate's evidence, valuation,
price, risk or policy gate and the closest candidate to eligibility. Objective
batch success alone does not complete this analyst duty. Account-wide integrity
blockers remain mandatory; this escalation cannot invent account facts or a new
above-floor ETF sizing policy. See [the capital contract](capital_decision_contract.md).

A completed deterministic refresh supplies facts and queues. Codex must
still assess sources, model the company, test the countercase and determine
whether a thesis or plan has changed. Keep the reasoned conclusion, its
sources and the validated record of any accepted change.

The October 11 passing-friction audit found that source-bound company reviews
were hidden until numerical eligibility, ETF roles were lost downstream, and
new research priorities lacked configured issuer-news coverage. Review the
current `long_horizon_research.candidate_views` even when a candidate has zero
eligible shares. A recorded review, a current review, an attractive observed
price and an admitted allocation plan are separate states. Report the exact
remaining state; do not describe an existing company case as absent merely
because the policy comparator rejects its price. Retained manual valuation
bundles alone cannot replace canonical policy scenarios. A separately
[admitted company valuation](company_valuation_admission.md) can replace that
ticker's comparator under its own checks. Use the verified close and original
assumptions for comparisons. Amendments must pass the validated writers.
An otherwise current completed mixed/challenged/rejected case is a zero-share
`NO_ACTION` conclusion, not missing company research. Expired reviews, invalid
source bindings, unincorporated filings and unreviewed issuer news remain
unfinished evidence. This distinction must never make an adverse case eligible.

Fund candidates require a verified mandate, costs, holdings overlap and an
adopted allocation route. Do not request company earnings, debt, dilution or
EV/revenue completion for `etf_research_candidate` rows. An unadopted ETF route
cannot authorize shares or consume the company objective-research quota.
Official-news coverage remains limited to the verified manifest. Newly
collected announcements require real impact review; a successful feed fetch
does not acknowledge or incorporate its events.

## Each run

1. Verify the production code commit and inspect current production status,
   the latest validated market session, the capital work queue, the research
   backlog, maintained plans, issuer-news reviews and prior analyst receipts.
   Production is `/Users/messssi/LocalRuntime/equity`; source code is
   `/Users/messssi/Desktop/equity`. The chat's visible directory is
   `/Users/messssi/Documents/equity`, which is neither executable checkout.
   Use absolute script paths and explicit production roots as described below.
   Do not work from stale chat summaries.
   Distinguish code changes from expected append-only public SEC evidence
   admitted by `run_runtime_scheduler._runtime_evidence_changes`. Record those
   validated data changes and pending source/runtime reconciliation; they do
   not require abandoning independent research or overwriting retained evidence.
   Unexpected code changes block mutation until resolved. A routine analyst
   wake does not deploy source code, and a completed data refresh need not leave
   the tracked evidence tree clean.
   Also read `08_reviews/decision_resolution.local/queue.json` and the common
   `daily_decision.capital_decision` when present. Use the A/B/C/D/E dependency
   classes in `capital_decision_contract.md`: A/B route to bounded factual/public
   workers, C needs owner account observations, D belongs to your sourced synthesis,
   and E preserves strategy/execution requirements. A missing queue is explicit,
   not evidence of completion. Prioritize held risks and the investment gaps most
   likely to change a numerical decision; do not ask the owner to calculate a size
   or synthesize the company case. Write through the existing validated stores,
   never edit the generated capital contract or promote an experiment.
2. Prioritize overdue held-position risk and purpose reviews, then the most
   decision-relevant research gaps and otherwise-qualified core opportunities.
   A broker-dependent blocked item must not monopolize the run: record the
   exact missing evidence and continue work that does not depend on it.
   Processing a company is not completion; count new admissible fields,
   sourced analytical conclusions and validated plan versions separately.
   Also list the durable owner requests with the production
   `09_scripts/equity_research/record_feedback.py --list-reviews` command for retained requests. A retained request
   asks for analysis, not an email resend. Select relevant queued or blocked
   requests alongside the existing risk priorities; do not leave them out of
   the run merely because they were entered in a form rather than a chat.
3. Preserve a dated private evidence bundle with original source bytes or an
   explicitly labelled observed-facts receipt, source URLs, observation times
   and hashes under `08_reviews/analyst_followthrough.local/`. Prefer existing
   verified SEC/issuer receipts and dated primary public sources. Missing
   current quotes, float, order inventory, available shares, settled cash or
   events stay unverified. Never infer a terminal order state from elapsed time.
4. Make actual analytical progress: review accounting scope for missing
   financial fields, assess new issuer evidence, produce explicit bearish/base/
   bullish valuation assumptions when support exists, and reassess expired
   plans. Distinguish facts from estimates and judgment. Record why a task
   remains blocked if sources do not support completion. Do not mark a copied
   dossier, timestamp change or repeated unresolved checklist as progress.
   Apply the [price-expectation, capital-loss and thesis-review method](maintained_investment_workflow.md#price-expectations-capital-loss-paths-and-thesis-review)
   within the same dossier during a substantive company review. Select the
   decisive assumption, use the existing model to explain dated price conditions,
   preserve unknown consensus, record a supported falsifiable difference and
   one to three causal loss paths. Read the existing workflow evaluation's
   `thesis_review` due queue and adoption coverage; urgent held risks still take
   priority. Do not repeat unchanged narratives or count blank method templates
   as progress. At decisive later evidence, bind the exact original review in
   `retrospective` and distinguish process quality, business facts and forward
   price observations. Weekly/monthly review uses the same evaluation section;
   this adds no report or scheduled task.
5. Validate every proposed durable amendment with the existing writer before
   applying it. Use `update_investment_plan.py` for source-bound plan versions
   and `update_thesis_review.py` for company reviews. The valuation-input
   bundle validator admits research packet inputs with `canonical_effect=false`;
   it is not a writer for canonical fundamental fields. For a current reviewed
   company model, use `update_company_valuation.py` under the separately adopted
   [company-model admission policy](company_valuation_admission.md). Do not
   promote historical bundles merely by changing a flag. Complete the method,
   three cases, countercase and allocation judgment; then give a source-bound
   conditional entry/max price, invalidation, whole-share size and deadline, or
   an explicit zero-share rejection. Model admission and a maintained allocation
   plan are separate validated amendments. Count accepted cases and conclusions
   separately from processed dossiers. Preserve
   previous hashes, expired/failed outcomes and accounting scope. A new dossier
   version changes the exact review hash: if its company model remains admitted,
   check and append the matching admission in the same coordinated batch under
   the documented locks, preserving the model, economic assumptions and original
   deadline unless new evidence independently supports changing them. Method
   annotations carry their actual authorship time; they do not renew freshness.
   If no
   admissible writer exists, save the sourced proposal as pending admission;
   do not edit an acceptance result or financial CSV to bypass validation.
   After a completed company judgment or model admission, reconcile its durable
   opportunity attention assessment in the same useful batch. A current admitted
   model must not leave old collector/model-missing requirements as today's work.
   Use `update_research_assessment.py --root /Users/messssi/LocalRuntime/equity
   --input PROPOSAL` to check, then the same command with `--apply`. Preserve the
   original attention history. A terminal negative case needs a sourced `reopen`
   transition with the actual changed-evidence reason before a new negative
   assessment; an `evidence_attached` item can record its current economic
   rejection directly. Bind original model, current observed close, primary
   evidence, countercase and review deadline. Do not infer a new positive case
   or change strategy authority. Verify unchanged completed negative cases wait
   for a newer close, material evidence or review date, while genuine unfinished
   work remains prioritized. Do not directly edit queue/ranking output.
6. Recheck input hashes immediately before applying. Serialize writes with
   the existing runtime and daily-pipeline locks and each writer's own lock,
   following the lock order and publication procedure below.
   Apply only supported research within the current approved mandate. A
   same-purpose reassessment can proceed when evidence supports it; it does
   not need the owner to start another chat. A purpose change needs a recorded
   evidence-supported reassessment and must remain within approved strategy.
7. After accepted amendments, use the existing operator-safe full no-send
   refresh with `reuse_validated_snapshot` after releasing all mutation locks,
   then verify the final decision,
   cash projection, per-ticker blockers, renderer, queues and current status.
   Record exact before/after hashes and changed conclusions. Do not invoke
   the mail sender. The scheduled sender owns both mandatory briefs and
   separately eligible alerts. A recurring wake is not a new explicit
   owner-review email request.

## Retained review request receipts

The legacy review queue is private and uses the same account locks as manual feedback. New owner requests are handled in chat. Run the following commands from the verified production checkout
with the Python interpreter specified below:

```sh
python3 09_scripts/equity_research/record_feedback.py --list-reviews
python3 09_scripts/equity_research/record_feedback.py --claim-review REQUEST_ID
```

Claim before starting substantive work. The original request's account and
decision hashes stay retained. If those facts changed, inspect the new state
and claim explicitly with `--rebind-current`; that rebinding is audited. A
running request retained after interruption can be resumed. An ordinary
deterministic refresh never completes an analyst request.

Save its outcome under `08_reviews/analyst_followthrough.local/` as a private
JSON receipt. Required fields are `schema_version` =
`equity_dashboard_review_receipt_v1`, `request_id`, `account_version` from the
claimed `review_account_version`, `summary`, `analysis_completed`,
`email_sent=false`, and `trade_placed=false`. For a completed review, include
nonempty `conclusions`, exact current `decision_sha256`, and nonempty `sources`
containing project-relative `path` and actual `sha256` for retained evidence.
For a blocked review, use `analysis_completed=false` and nonempty
`dependencies` describing what evidence is missing and the next useful action.
Do not put credentials or broker access information in receipts.

After analysis, validated durable amendments and full no-send recomposition,
use `--complete-review REQUEST_ID --receipt PRIVATE_JSON`. If evidence is
insufficient, use `--block-review REQUEST_ID --receipt PRIVATE_JSON` instead.
Completion verifies source bytes, current account binding, final decision and
exact published text/HTML. Changed accounts block completion and require a
fresh claim and reassessment. The original request, every transition and the
hashed result remain available in the private account journal. Do not manufacture conclusions
or mark completion merely because a job ran successfully.

## Writer paths and admission modes

Use `/Library/Frameworks/Python.framework/Versions/3.13/bin/python3` and the
scripts in the verified production checkout. Each `PROPOSAL` below means an
absolute path to a dated private proposal already saved with its evidence.
Run from `/Users/messssi/LocalRuntime/equity`; do not rely on the chat directory
or the default root of a script imported from another checkout.

For an investment-plan proposal, validate without a durable append first:

```sh
/Library/Frameworks/Python.framework/Versions/3.13/bin/python3 /Users/messssi/LocalRuntime/equity/09_scripts/equity_research/update_investment_plan.py --input PROPOSAL --root /Users/messssi/LocalRuntime/equity
```

The same command with `--apply` appends the validated plan version to
`/Users/messssi/LocalRuntime/equity/05_risk_and_positions/investment_plans.local.json`.
For a sealed company-review proposal, use the same validate-then-apply pattern
with `/Users/messssi/LocalRuntime/equity/09_scripts/equity_research/update_thesis_review.py`,
`--input PROPOSAL`, `--root /Users/messssi/LocalRuntime/equity`, and only on the
accepted append `--apply`. Its store is
`/Users/messssi/LocalRuntime/equity/04_research/company_research/thesis_dossiers.local.json`.

For valuation research inputs, the actual CLI is
`/Users/messssi/LocalRuntime/equity/09_scripts/equity_research/valuation_input_bundle.py`
with `--check --input PROPOSAL --as-of PACKET_AS_OF` and optional repeated
`--ticker TICKER`. `PACKET_AS_OF` is the validated packet's timezone-aware ISO
timestamp, not a bare session date; retain the separate validated close date.
This CLI has **no `--root` or `--apply` option**:
executing the production script selects the production root. Its `--seal`
mode, with explicit `--output PRIVATE_STAGED_BUNDLE`, seals and validates a
staged bundle; it does not provide coordinated canonical admission. The
durable analyst research input store is
`/Users/messssi/LocalRuntime/equity/04_data/equity_research/valuation_research_inputs.local.json`.
Preserve existing admitted records when adding an input; retain exact prior
bytes in the dated admission receipt before replacement. A coordinated
writer may call `seal_bundle` and `validate_and_materialize_bundle` with
`project_root=Path('/Users/messssi/LocalRuntime/equity')`, then publish the exact
validated research bundle to that durable store under the locks below. Such publication retains
`canonical_effect=false`; it does not complete canonical financial fields,
valuation scenarios or recommendation eligibility. If a financial amendment
has no identified validator and admitted writer, retain it as pending admission.

`valuation_inputs.local.json` is the refresh-owned composed packet bundle;
never use it as the durable amendment target. The valuation generator preserves
the analyst store unchanged, archives every observed version verbatim under
`04_data/equity_research/valuation_input_history.local/`, and revalidates each
manual record's sources and current financial/market period. A current generated
ticker comparator takes precedence unless a separate current company-model
admission selects its reviewed original; the manual record stays
historical with an explicit status. Invalid bindings or advanced reporting
periods keep the original research but exclude it from the current packet.
Legacy mixed bundles are captured verbatim into the durable store only if that
store does not yet exist. This compatibility step cannot recover a record that
an earlier refresh already deleted: restore such a record from a validated
proposal and retained receipt under the normal locks.

After admission and refresh, inspect
`04_data/equity_research/valuation_research_status.local.json` and confirm the
expected ticker is `active_research_only` in the packet. An `unverified` or
`historical_generated_record_precedence` status is not completed current
analysis. Count research numeric observations separately from canonical
financial fields and complete valuations; the latter do not change through
this store. Include the durable store's hash in protected-input checks and
allow the derived composed bundle to change only through validated regeneration.

The separate company-model writer can select an explicitly reviewed original
model for production under `company_valuation_admission.md`. In that route,
verify `company_valuation_admission_status.local.json` reports `admitted_current`
and the derived packet uses that model plus the current actual close. This
does not rewrite the research store or make its older record current. A failed
or expired opted-in model cannot fall back to comparator-based buy eligibility.

## Locking and publication

Acquire locks in this order:

1. `/Users/messssi/LocalRuntime/.locks/equity-research-runtime.lock`.
2. `/Users/messssi/LocalRuntime/equity/00_project_control/run_logs/daily_pipeline.lock`.
3. The relevant writer lock: plans use
   `/Users/messssi/LocalRuntime/equity/05_risk_and_positions/investment_plans.local.lock`;
   company reviews use
   `/Users/messssi/LocalRuntime/equity/00_project_control/run_logs/thesis_dossiers.lock`.
   Company-model admissions use
   `/Users/messssi/LocalRuntime/equity/00_project_control/run_logs/company_valuation_admissions.lock`.
   The valuation-bundle CLI has no intrinsic lock, so coordinated publication
   must also use
   `/Users/messssi/LocalRuntime/equity/04_data/equity_research/valuation_inputs.local.lock`.
   For a batch, acquire the necessary writer locks in sorted absolute-path order.

The plan, thesis and company-model CLIs acquire their own writer locks in both check and apply
modes. **Do not hold one of those writer locks and then call its CLI**: the
child would wait on a lock owned by its parent. Either let the CLI own its
writer lock while the coordinator owns runtime and pipeline locks, or call the
existing validated `append_plan`/`append_review` function directly while the
coordinator owns all required locks. Do not mix those two approaches in a
critical section.

A plan, thesis and valuation-input amendment are separate stores, not one
atomic transaction. Before publishing a batch, validate every proposed result
against the same current evidence, capture the exact original bytes and hashes
of all affected stores, and write a private `prepared_for_publication` receipt
under `08_reviews/analyst_followthrough.local/RUN_ID/`. Recheck account, order,
market, proposal and affected-store fingerprints immediately before mutation.
Fail without applying if they changed; rerun the analysis against the new state.

Publish validated bytes using atomic per-file replacement, retain the exact
before/after hashes, and mark the receipt successful only after every intended
write and read-back validation passes. If an error occurs between writes, keep
the failed/partial receipt and recover under the same locks. Roll back only the
stores changed by this batch, using their saved original bytes and checking
that their current hashes still equal this batch's published values. Never
overwrite an unexpected newer change. After a process crash, inspect the
prepared receipt and actual store hashes before continuing; a prepared receipt
alone proves neither success nor rollback. Record the final recovery outcome.

## Full no-send refresh after admission

Release runtime, pipeline and writer mutation locks before invoking the
operator launcher, which acquires the existing locks itself. With working
directory `/Users/messssi/LocalRuntime/equity`, the approved full refresh is:

```sh
/usr/bin/env PHASE5R_FULL_REFRESH_REUSE_ONLY_20260901_7C31=1 '/Users/messssi/Library/Application Support/EquityResearch/bin/dailyrefresh_launcher.py'
```

This is the existing operator-safe `reuse_validated_snapshot` entry point.
Do not invoke a sender or change scheduler completion flags. Verify the
refresh's actual current-cycle handoff, required published market session,
every stage result, final artifacts and no-send boundaries. A scheduled analyst wake, an
online Git receipt or a zero child exit by itself does not establish a current
complete research chain. If the validated close or required evidence is
unavailable, retain the precise blocker and the admission receipt.

## Durable completion receipt

Retain a receipt and concise report for each run in the private directory,
including actual start/end time, source/runtime commit, input fingerprints,
selected task identities, evidence acquired, financial fields admitted,
plan/thesis versions accepted, valuation assumptions reviewed, unresolved
dependencies, refresh result, next useful work and `email_sent=false` /
`trade_placed=false`. Keep unsuccessful and skipped tasks. Carry unresolved
work forward without repeating an unchanged source set merely to fill a quota.
Review receipts from previous runs before claiming progress.
Count source attachments, newly admitted numeric fields, sourced analyst
conclusions and accepted plan/thesis versions separately. A larger objective
data batch does not itself increase the Codex analyst work budget or turn an
unresolved financial field into a completed one.

The weekday follow-up runs at 08:45 and 13:45 ET, after the scheduled 08:00
and 13:30 research attempts and before/during the owner's delivery windows.
The earlier noon-only heartbeat is superseded, with its exact private config
retained in the schedule-upgrade audit. Check whether the relevant current
handoff actually passed; a configured time is not execution evidence. If a
provider/broker-dependent task is blocked, continue independent sourced work.
Prioritize useful risk/plan conclusions before the attention window ends, and
carry longer valuation work forward through durable inputs and receipts.
Completion after a window improves future research but does not authorize a
late email or a renewed expired DAY draft. Verify the applicable handoff,
scheduled sender receipt and duplicate protection separately. Machine availability and task runtime
remain external dependencies.

### Held-company research checkpoints

Read `held_research_followthrough.rows` in the current published decision.
The short claim also supplies `attention_context.held_company_research`.
For each due company, match its ticker and recorded shares to the current
approved holdings. Read its prior record hash, sources, requested evidence and
due time. If the shares changed, reconcile the inventory before using the old
case. Respect the existing claim's time and item limits.

Check the existing SEC filing index, issuer-news receipts and any later
bounded analyst work for that company. Extended-hours reviews are under
`/Users/messssi/Documents/equity/long-term-entry-watch.local/extended-hours/`
in dated `bounded-review-receipt.local.json` files. Match the issuer, fiscal
period, accession and exhibit, or the dated issuer event and source URL.
Check the receipt's original bytes, SHA-256 and availability time against the
review cutoff. A release, a webcast invitation and management's subsequent
remarks can satisfy different parts of the same checkpoint.

Reuse a matching completed analysis. Bind its receipt and the supporting
original sources, along with the current decision and holding. For a private
receipt outside the production root, retain a byte-identical copy under the
dated `08_reviews/analyst_followthrough.local/` folder with its original
locator, SHA-256 and observation time. Compare the latest held record for
this ticker using the source identity and the actual judgment. If it already
covers the evidence and conclusion, cite that record in the assessment receipt
and finish the check without a duplicate append.

For a substantive change, use the existing research-only priority writer
under its normal locks. Supply the dated valuation input, concrete falsifier,
verified share count and next action in the held entry. Set the record's
`next_review_at` to an existing applicable review time and keep cases with
different deadlines in separate proposals. If evidence is incomplete, record
what arrived, exactly which disclosure or measurement is still missing, and
the next scheduled check in the full or short assessment receipt. Retain
unfinished work there and roll the held record forward only when the writer
can accept a substantive change. After admission verify the normal no-send
publication and the owner-facing held row against the admitted record.

### Short assessments and mandatory briefs

The [October 21 assessment-cadence approval](assessment_cadence.md), effective
October 22, preserves both full reviews and adds ten-minute short checks at
09:30, 11:00, 12:30, 14:00 and 15:30 ET while the exchange is open. Use the
short worker's actual due/claim/context receipt before analytical work.
Respect an active claim and nonblocking runtime/pipeline admission. Continue
one or two decision-relevant items, retain durable unfinished work and avoid
repeating unchanged completed narratives or unavailable external evidence.

An accepted source-bound priority judgment may be alert-worthy even without
an eligible trade. Record it with the priority writer; changing a raw score
or local queue alone is insufficient. Full reviews should also record a
substantive changed priority through that writer when justified. No priority
judgment grants allocation or execution authority. Following accepted research
or priority amendments, use the normal no-send recomposition and inspect
actual final publication. The scheduled sender owns both mandatory daily
briefs and deduplicated intraday action/priority alerts. Neither a short nor
full analyst wake invokes SMTP or the owner-review delivery override.

## Early research opportunities

### Upcoming earnings

Read `earnings_event_research.md` and the final decision's `earnings_events`
view. After urgent held/adverse risk, prioritize imminent event deadlines
independently of momentum and the older ordinary candidate queue. All returned
leads are research attention only; preserve capacity deferrals, estimates,
schedule conflicts and elapsed unreviewed work. Use the existing assessment
writer's `earnings_event_review` contract to record expectations, priced-in
case, valuation, downside and recheck conditions before the event deadline.
Unknowns support a precise unresolved/no-entry outcome, never a fabricated
positive case. Only existing canonical thesis, valuation, capital and tactical
gates may produce a conditional plan. See the event guide for exact fields and
source/time validation. Verify actual pre-event detection and recorded review
separately; a dossier, deployment or historical notice is not analytical completion.

Read the validated opportunity view and its source-bound journal described in
`research_opportunity_architecture.md` alongside the existing backlog. Held and
urgent adverse work still comes first. Prioritize the most decision-relevant
new primary evidence and closed opportunities with changed evidence; do not
repeat unchanged attachments to consume a quota. Outside-universe dossiers are
research-only and do not grant canonical admission. Recorded hypotheses,
support/counterevidence, confidence distinct from conviction and next review can
advance through `update_research_assessment.py`'s check-then-apply writer under
the existing runtime/pipeline locks. It acquires its own opportunity store lock;
do not hold that lock while invoking its CLI. Preserve the original first-seen
receipt and rejection/expiry. A research assessment cannot change a position's
purpose or replace the existing plan, thesis or valuation writers. After accepted
work, use the documented full no-send recomposition and verify current views.

## Authority

Apply the selected [household allocation policy](allocation_policy.md).
Under the December 11 version, SPY and QQQM share a 15% minimum and
baseline target. Individual stocks have an 85% aggregate target and hard
ceiling. Cash target and mandatory reserve are zero. No fixed single-stock
cap applies. Keep the $4,000 planning reference separate from observed
household value and actual funds. Respect the verified assignment receipt
and all strategy risk budgets. Assess QQQM concentration and overlap without prescribing a split or
automatic rotation. Preserve genuine evidence, order and account blockers.
Do not promote experimental observations, retune after a streak, purchase
services, enable leverage, access a broker unattended or invent broker facts.

For otherwise supported growth opportunities, complete the company-specific
maintained plan's optional `reviewed_allocation` using the existing plan writer:
`target_position_pct`, `maximum_entry_price`, `invalidation_price`,
`reassessment_price`, `rationale`, `downside_case`, `portfolio_overlap`,
`alternatives`, `reviewed_at` and retained `sources`. It is admitted only for
`long_term_growth` and stays subject to the plan's source/hash, date and
purpose checks. A zero-share entry plan is research for an unheld opportunity,
not proof of a past sale or current fill. These inputs state the desired
position and current price/risk case; the capital engine still bounds the final
quantity by aggregate allocation, core-floor room and actual available funds. Fixed initial-size tiers do not
replace this work. Do not silently convert a tactical purpose to obtain a larger
allocation. Never force a positive share count to reduce cash. Research can
conclude that no opportunity qualifies, but must distinguish an adverse
investment conclusion from unfinished analysis or a missing execution prerequisite.

Deterministic eligibility checks remain authoritative after a Codex research
amendment. Any positive conditional draft must pass the capital contract.

## Household planning for the two daily briefs

Use both observed brokerage account values and the owner's separately recorded outside assets for strategic weights. The current production household balance manifest is `05_risk_and_positions/household_planning.local.json`. Check the recorded times, provisional broker fields and the Chase ledger match. Deduct any transfer from its original location before counting it in the receiving account. Brokerage cash, margin, unsettled proceeds, available shares and open orders remain account-specific. Compare shared holdings across accounts before proposing an addition.

At each existing full review, update genuinely changed household research through `09_scripts/equity_research/record_household_planning.py`. This keeps the same research available to the morning and afternoon brief. Start with the current `05_risk_and_positions/household_research.local.json` schema. Preserve the original dated analysis in a private Markdown source and bind its exact SHA-256, the broker observation digest, the named broker, buy/sell side, share count, price condition, Eastern review window, expiry, invalidation and next check. For a new balance observation use the assets schema, explicitly reconcile the outside contribution, and provide the original brokerage observation JSON. Keep the reports and proposals private.

Run `record_household_planning.py --root ROOT --kind research --input PROPOSAL --source ORIGINAL` first, then repeat with `--apply --expected PRIOR_DIGEST` from the preview. Use `--kind assets` for balance changes. The writer owns its mutation locks. Release other locks before invoking it. After an accepted change use the approved full no-send recomposition and read the final decision and both renderings. Expired scenarios require fresh analysis. Only a canonical, fully eligible manual action supplies an order in a daily brief. The status-only fallback identifies the combined planning basis and reports zero eligible shares when the normal publication cannot be validated.

## Review branch for analyst workload and accepted changes

The decision's `research_progress` view separates objective attachments and
numeric fields from the plan, thesis and company model writers. The last 14
days of accepted versions are grouped by current portfolio membership.
A changed judgment requires a change in the structured decision, company
assessment or modeled facts and cases. Unverified setups, proposed plans and
incomplete theses remain unfinished. A change to the deadline or prose alone
does not close an overdue checkpoint. A genuinely new narrative may still
need a structured writer update to register in this conservative measure.
The current approval, eligible size and publication checks are independent.

Read `analyst_tasks` for individual checkpoints, earliest unresolved dates,
queue ages and dependencies. In a short claim inspect
`attention_context.suggested_work`. The ten-minute, two-item maximum remains.
The suggestion falls to one item when publication repair is required or
less than five minutes remain. Urgent risk work has priority. With two
available places, include an independently useful outsider when possible.
Keep account reconciliation with the owner and continue verifiable company
work. Record missing inputs explicitly when the existing writers cannot
accept a conclusion.

Check the scheduled slot coverage in workflow evaluation for actual completed
items by holding status, accepted amendments and recorded judgment changes.
Historical classification requires the exact inventory hash from the claim.
The reference universe is the approved seed. A missing historical inventory
leaves ownership unknown. Older receipts without a progress measure remain
unmeasured. No schedule or delivery authority changes through this view.
