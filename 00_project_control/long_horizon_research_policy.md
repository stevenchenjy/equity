# Long-horizon research, price sensitivities and evidence

The [research parameters](../01_policies/long_horizon_research_policy.json)
govern the local calculations. Codex reviews company evidence and maintains
the investment case. Keep dated financial facts, unverified business
hypotheses and conditional sensitivities separate.

## Research coverage and review

Rank eligible company fundamentals by revenue growth, cash conversion and
dilution. The report covers current holdings and up to six leading fundamental
candidates. Keep market-signal research separate from this ranking. Identify
coverage gaps. Research priority alone cannot justify allocation. Held SPY
and QQQM use the fund route.

Review new material filings without inferring direction from their existence.
The baseline catalyst score remains neutral at 5. An independently sourced
directional assessment must precede any proposed change. IOT, RBRK and NVDA
have distinct hypotheses and counterevidence checks. Reassess slowing revenue
growth, gaps versus trailing growth, falling margins, negative cash flow and
dilution above threshold. None establishes a broken thesis alone. Compare
adjacent quarters only with compatible quarterly evidence.

## Conditional price calculations

For three and five years, grow trailing revenue at the stated annual rate.
Apply the assumed terminal free cash flow margin and equity P/FCF multiple.
Divide by shares adjusted for annual dilution. Solve the reverse case for
the growth rate needed to double or triple the price. Operating cash flow
less capital spending is a levered proxy. It does not establish cash
distributable to shareholders. Apply no separate cash or debt adjustment.
The calculation excludes dividends, interim distributions, future financing,
reinvestment, buybacks and valuation distributions. The three combinations
illustrate sensitivity. They supply no probability, confidence interval,
target, total return, discounted cash flow valuation or company forecast.
The middle case has no privileged probability.

Missing revenue, shares, price, provenance, availability or aligned periods
blocks dependent calculations. Keep missing cash, debt and historical free
cash flow visible. A future margin assumption cannot fill a historical gap.
Use a zero only when a source reports it.

## Decision boundary

High confidence requires independent review. Complete fields cannot supply
conviction, a company weight or a fixed starting tier. Record the desired
weight, rationale, downside, countercase and exit conditions in the maintained
plan. Apply the [household allocation](allocation_policy.md), current evidence,
account-specific funds and strategy checks. The owner executes main Equity
trades. Routine research requires no extra daily owner review.

An unreviewed company remains `pending_research`. A reviewed business thesis
can coexist with unresolved valuation. This report keeps
`canonical_influence_allowed`, `recommendation_authority` and
`automatic_action_allowed` false. It explains evidence and changes without
setting risk parameters or issuing orders. A separately validated
[company valuation](company_valuation_admission.md) follows its own admission.

`create_long_horizon_research.py` reads local snapshots. It writes
`04_research/company_research/long_horizon_research.local.json` and
`08_reviews/current/long_horizon_research.local.md`. Use separate roots for
offline checks. The script makes no model, network, mail or broker calls.

## Maintained company research, effective 2026-09-24

The private ledger `04_research/company_research/thesis_dossiers.local.json` stores immutable analyst reviews. It is distinct from `05_risk_and_positions/thesis_reviews.local.json`, the existing narrow capital-protection/thesis-break input. The new company dossier does not automatically populate that input and cannot independently change a position plan or mandate.

Each review contains:

- A stable company thesis identity, monotonically increasing version, prior-version hash, review ID, reviewer, timestamp and reason for change.
- A maintained business conclusion, per-share economics, company valuation readiness, and portfolio role/alternative assessment as separate sections.
- Supporting and contradictory claims. Reported observations are distinguished from analyst inference. Every claim binds exact text offsets to the cached primary filing, raw and normalized SHA-256, accession, financial period, official publication time, retrieval time and review time.
- Explicit unresolved questions, conditions that would require reassessment, and a next review within 31 days. Provisional support is a legitimate conclusion; it is neither high conviction nor trade eligibility.

`update_thesis_review.py --input reviewed-record.json --root PROJECT` validates without appending. Add `--apply` to append the sealed record under a private lock. It checks the complete supersession chain and rejects a stale writer version. The request to improve or conduct research authorizes preparing and recording a review; this workflow adds no daily user-approval dependency. The analyst must actually read and assess the cited material. Software checks provenance and structure; it cannot prove that a narrative inference is true.

The initial source contract uses retained SEC 10-Q/10-K filings (including amendments) with verified DocumentPeriodEndDate. A news URL or an unretained excerpt cannot silently satisfy it. Other primary-source types remain visible research inputs but need an equivalent provenance contract before they can independently complete a dossier claim.

Nonperiodic SEC material filings can now be resolved through optional `reviewed_material_filings` receipts without changing that periodic-claim contract. Each receipt binds the accepted issuer/accession/form, official SEC URL, publication and retrieval times, retained raw/text paths and SHA-256 values, exact text excerpt, analyst assessment, and disposition (`no_change_to_maintained_view` or `reassessment_required`). Admission requires the verified artifact index; later reports and publication rehash the retained documents and check the immutable acceptance chain even after the rolling index stops selecting that old filing. A bare acknowledged accession cannot suppress reassessment. A reviewed filing that still needs reassessment remains unresolved; review never implies favorable news or a new trade instruction.

The daily evaluator reads the ledger without rewriting it. An authored `reviewed` view becomes `monitor` on a later day if unchanged. It becomes `reassess` when its review is due, the latest financial period/accession was not reviewed, earnings incorporation is pending/unknown, or a new material filing needs incorporation. A late-discovered filing is also visible. Invalid or modified evidence makes the effective view `unresolved`; the authored ledger remains available for repair and audit. An invalidated business case requires an explicit sourced review with counterevidence; a price move or a numerical flag alone cannot create one.

Financial incorporation and thesis incorporation are separate checks. Downloading a new filing or selecting current revenue does not mean an analyst reviewed it. Conversely, an analyst may review the latest filing while automated financial selection is pending; that authored view is preserved, but the current report remains `reassess` until both checks are resolved.

Valuation remains independently `unresolved` until there is a retained, hashed company-specific valuation bundle that passes the existing `valuation_input_bundle` validator, complete valuation observations, explicitly reviewed target/downside assumptions sourced as `human_valuation_scenario`, and a company-specific supporting and countercase rationale. Generic deterministic policy assumptions cannot complete this gate. A reviewed scenario is not a forecast or a new trade authorization. Keep missing debt, cash flow or dilution evidence explicit.

The long-horizon report exposes `companies[TICKER].maintained_view`, including `thesis_id`, `thesis_version`, `review_id`, `review_record_sha256`, effective `status`, `business_case_status`, `valuation_readiness`, conclusion, next review, validation errors and reopening reasons. The current-decision publisher uses this same view. Outcome records can reference the exact thesis version without retroactively editing prior observations. Existing unreviewed companies and the original sensitivity arithmetic remain useful and unchanged.

Issuer news is a separate maintenance check. A fresh substantive official announcement published after a review, or a changed previously acknowledged headline, reopens the effective view while preserving the source-bound filing conclusion. Clearly administrative conference-attendance and earnings-date notices do not automatically reopen a business thesis. Other headlines are conservatively triaged without inferring a positive or negative investment signal. Known earlier unreviewed news remains visible as `pending_prior_news`; retrieval alone cannot mark it reviewed. Missing issuer coverage is explicit even if no pending event is available.

A subsequent immutable dossier version may include optional `reviewed_news_events` receipts: the exact stable event identity, issuer, title, source, URL and publication timestamp; its content hash; the analyst's assessment; and `review_scope=issuer_headline_triage`. Admission requires an exact match to a fresh, validated official event available before the review. This acknowledges headline triage only, not a claim that an unretained full article was researched. A changed headline needs another assessment. Collection timestamps are excluded from semantic history and notification comparisons.

Already-eligible new individual-stock proposals receive a separate `candidate_views` check rather than being added to held-company counts. They remain watch-only with zero proposed shares unless the maintained business review is current and provisionally supported, company-specific valuation scenarios have been reviewed, and issuer news has current coverage with no unreviewed substantive items. Existing broad-ETF gates remain separate. This gate can reduce proposals, never increase their volume. No email schedule or cadence cap changes; genuinely new substantive news may qualify as a meaningful change within the existing delivery policy.
