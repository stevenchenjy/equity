# Owner-requested research reviews

## Scope and authority

Use this guide for explicit owner-requested rechecks of the main Equity
portfolio. Recurring Codex assignments follow
[analyst follow-through](analyst_followthrough.md). Neither a scheduled wake
nor a technical audit creates an owner-review email request. Keep the separate
Moomoo Pilot's authority and orders outside this manual path.

- Follow the [December 11 household allocation](allocation_policy.md). SPY and
  QQQM together have a 15% minimum and baseline target. Individual stocks have
  an 85% aggregate target and ceiling. Cash target and mandatory reserve are
  zero. There is no prescribed fund split, automatic purchase, rotation, trim
  above the floor, fixed single-stock cap or mandatory economic-purpose split.
- The owner welcomes concentrated growth research. Assess the company's
  rationale, valuation, downside, overlap, evidence and proposed weight.
  Compare QQQM exposure with direct holdings. Volatility or spare cash alone
  cannot justify size. Preserve the tactical loss budgets below.
- Follow [local account authority](account_record_authority.md) for conditional
  manual plans. With the private approval active, use the local cash,
  holdings and known commitments. Age, completeness flags or estimated cash
  alone do not require a fresh broker session. Retain actual contradictions,
  household reconciliation blockers and checks required before execution.
- Separate an investment rejection from a policy limit, missing evidence
  or an account dependency. Never tune thresholds to admit a recent winner.
  The owner authorized suitable analytical skills for research. Their use
  does not establish superior returns or change unattended calculations.

Earlier allocation instructions, expired rotation deadlines and superseded
send rules are in the [operating archive](../11_archive/operating_guidance_20261212/README.md).

## Action-first email

Lead with validated conditional actions. Put BUY and SELL in separate,
prominent cards with text labels in both versions. Give ticker, whole shares,
order type, trigger, limit, exact session, expiry, invalidation, review and
skip or cancellation conditions. Carry forward unresolved instructions,
protective and exit drafts and material account or risk failures. A dated
close or valuation level cannot supply an order price. If no complete draft
passes, lead with “No new trade”, zero new shares, no order price and the
specific hold or no-add outcome. Explain any missing or expired plan and
retain the analyst's responsibility to complete it.

Group unchanged holdings once after current actions. Put historical orders,
assumed-fill scenarios, reference closes, balances and supporting research
below the actions. In regular briefs use at most two short sentences of
analysis and up to three current, sourced research priorities. Include the
reason, countercase or failed gate and next decisive condition. Distinguish
completed negative or price-rejected cases from unfinished analysis. Keep
full cases, diagnostics and queues in the linked local report. Never substitute
raw screens, expired models or research logs for recommendations.

An explicitly requested, current and validated optional rotation uses its
own labelled paired cards before HOLD. Keep the structured plan's original
sequence, limits, quantities, deadline and skip rules. A pending, adverse or
stale assessment means skip, with no positive pair cards. Require both
conditions at a coherent current validated close. Check actual fills,
working orders, changed holdings and conflicts before either leg. Partial
fills, conflicts or expiry suspend the pair. Reassessment cannot loosen the
terms or renew a deadline. An optional pair creates no capital draft,
assumed fill, additional send or authority to trade.

## Later-email continuity preference (2026-09-28)

The owner explicitly chose “默认全部成交，作为明确标注的假设情景”:
for a later same-day email, assume precise earlier instructions fully filled as
a clearly labelled planning scenario. Carry forward that plan and avoid repeating
it as an additional order. This is not permission to record a broker order/fill,
change actual shares/cash, clear real evidence blockers or execute anything.

Use only exact archived sent content with a complete structured draft. Watch,
hold, narrative-only and “up to” quantities without a full draft do not establish
an assumed fill. A later message that addresses only part of the portfolio does
not erase earlier unresolved instructions. Show missing/partial/pending/unknown
execution dependencies explicitly; never treat stop/limit placement as a fill.
Illustrative post-fill shares and cash remain separate from last verified records
and never determine additional positive trade quantities without their own
validated scenario calculation and existing strategy checks.

A later complete, validated owner account snapshot and sourced complete current
order inventory can restore the actual-state basis, without applying the assumed
trade twice. Mere changed file bytes are not reconciliation evidence. The exact
release conditions and unchanged delivery/strategy boundaries are maintained in
[daily delivery policy](daily_delivery_policy.md). This scenario cannot
trigger or suppress delivery by itself.

## Durable follow-through for interactive reviews (2026-09-28)

An emailed analyst review is not by itself an update to maintained plans.
When an interactive review changes a holding's plan, use the existing
source-bound investment-plan writer before presenting it as the current
maintained instruction. Record the accepted plan ID, version and hash in the
private review receipt. Preserve source dates, the prior plan's outcome and
all broker-dependent unknowns. For accounting or valuation analysis, use the
durable research-input store documented in `analyst_followthrough.md`.

Recompose and compare the final maintained-plan state and rendered review
before any otherwise-authorized delivery. If required evidence or an admitted
writer is unavailable, label the new analysis as a pending proposal and record
the dependency; do not claim the recurring workflow has adopted it. A past
review discovered later may be backfilled with its actual original effective
dates and an explicit current recording time. Expired prices, deadlines and
DAY drafts remain expired.

Reviews in different chats share the same private stores. Inspect existing
plan history and exact delivery receipts before another append or send; use
the documented locks and source/hash checks. Do not infer that another chat
updated a plan from its email alone. A periodic analyst wake and a technical
pipeline audit do not create an owner-review resend request.

## Delivery expectation

The [daily delivery policy](daily_delivery_policy.md) and
[assessment cadence](assessment_cadence.md) govern the scheduled sender.
Each trading day has two mandatory brief windows, 09:30–10:30 and 14:30–15:05
ET. An unchanged or no-action conclusion still requires a brief. A missing
valid handoff can yield only the applicable validated fallback. Preserve
claim, duplicate, uncertain-send and final clock checks. No late catch-up
or scheduled night-before order email is enabled. Extra intraday action,
priority or held-risk alerts need their separate qualifying evidence.
Watchlist churn and routine aging do not qualify.

An explicit owner recheck has a separate, one-time delivery path. Prefer
email and concise text. Open HTML or web preview panels only when requested.

- “Redo the check”, “重新复核”, and equivalent requests mean complete a new
  review and email it once to the existing configured recipient. Do not ask
  again whether to email that review.
- Include a no-action conclusion in the requested review. An owner-requested
  review neither replaces a mandatory brief nor authorizes duplicate delivery.
- Use `send_daily_email.py --send-owner-review REQUEST_ID` with the
  validated, timestamped `owner_requested_research` payload bound to the actual
  canonical decision fingerprint. Read the daily delivery policy first.
- Give each real owner review a stable request ID. Do not mint a new ID merely
  to retry a sent or uncertain SMTP attempt. Preserve claims, sent records,
  uncertain-send protection and recipient configuration.
- Verify the rendered text and HTML contain the requested new instructions
  before sending. Report SMTP acceptance accurately, not guaranteed arrival
  in the inbox. On an uncertain send, investigate without blindly resending.

## Required review content

- Distinguish next-session order drafts, the nonheld watchlist and eligible
  buy/sell review plans. State zero new shares
  and no new order when appropriate; a watch candidate must not disappear
  simply because it is not yet eligible to buy. This content requirement is
  separate from email frequency, which remains governed by the delivery policy.
- Order a short interactive watchlist by a stated research priority. Explain
  what to observe and when to recheck. If quoting a price observation level,
  identify its dated source or analyst-selected basis and say whether it is
  only a review trigger, not a submitted order or automatic buy signal.
- Positive proposed share counts require complete evidence and portfolio
  checks, including the admitted company-specific size, whole-share feasibility,
  aggregate stock allocation, the combined SPY-and-QQQM core floor, actual available cash and
  strategy-specific budgets. No removed fixed name cap or initial-size tier
  may return as an implicit constraint. A hypothetical
  later quantity must be labelled separately from today's recommendation.
  Do not force a daily buy recommendation merely to provide a nonzero count.
- Lead with a clear analyst preference and its tradeoffs, not only “range
  research” or “pending human review”. Distinguish evidence, judgment and
  conditional order drafts. The owner manually places main Equity orders.
- Use verified, explicitly dated prices. Distinguish the new review's quotes
  from any older scheduled baseline, and never relabel yesterday's close as
  a live quote.
- Reconcile known share counts, estimated cash and actual account value.
  Never use a proposed funding range as deposited cash. If the ledger is not
  confirmed, show how the order quantity depends on actual account value;
  do not quietly relax a hard cap for integer-share rounding.
- For every held or specifically requested ticker state: hold/buy/sell/watch
  preference, shares added or reduced (including zero), price and its basis
  when applicable, order type, time in force, exact applicable session/date,
  conditions for cancel/review, and thesis/risk rationale. An observation
  level is not an actual resting order or a guaranteed support level.
- For nonheld names, explain research/evidence and position-size blockers,
  and define what would merit another review. Missing fair value is missing
  evidence, not a fabricated price or a confident bearish conclusion. ETF
  company valuation should be marked not applicable with an explanation.
- Include all holdings, tickers named by the owner, and previously material
  watch candidates in the interactive review's coverage check. A top-three
  automated shortlist must not silently exclude a specifically requested
  name. Do not claim the scheduled scanner has broader catalyst coverage
  than its actual implementation.
- Explain a missed move using the contemporaneous inputs and code path;
  do not claim foresight from a subsequent rally or guarantee future gains.

## Broker and order mechanics

- Identify the account for each manual draft. Keep account-specific cash,
  orders, holdings and permissions separate. A household comparison does
  not authorize use of the Pilot.
- For the Chase app confirmed by the owner on 2026-09-14, use current
  official Chase/J.P. Morgan Self-Directed documentation for supported order
  types, whole/fractional shares, expiration and session restrictions. Do not
  assume a GTD, OCO, or trailing-stop option exists because another broker
  offers it; the owner's actual ticket is authoritative.
- For short-lived research tied to the next regular session, prefer a DAY
  draft with an explicit date; do not extend it to GTC by default or across
  a major scheduled event without a reasoned review.
- Explain that a sell limit is a minimum acceptable execution price, not
  downside protection. A stop may slip and a stop-limit may fail to execute.
  No fill means the underlying exposure remains.
- Require a fresh quote, actual shares/cash and pending-order check before
  the owner submits a draft. Confirm cancellation/remaining quantity before
  replacement; never stack conflicting same-share sell orders.

## Boundaries

These presentation and delivery preferences cannot certify an incomplete
valuation, promote a watchlist name, waive whole-share constraints or authorize
a broker connection or trade. The selected policy governs current allocations.

## One-year evaluation and tactical orders (2026-09-22)

The owner accepts a 40–50% portfolio drawdown and explicitly permits holding
periods of days or less than one week alongside longer holdings and planned
exits/re-entries. This is tolerance, not a loss target or a guaranteed floor.
The evaluation horizon is one year; an individual tactical trade has a separate
maximum five-session review/exit date. No assumption of positive weekly returns
is permitted. The owner asked to apply the four rules to existing regular emails:

1. State setup/catalyst, entry trigger and maximum price, invalidation, target,
   whole-share size, order type/session/expiration and exit/review date before
   entry. Separate core positions from tactical trades.
2. Planned risk is at most 0.5% of account value per ordinary tactical trade,
   0.25% for event exposure, and 2% across simultaneous tactical trades. The
   former 5% tactical name-exposure ceiling was removed on November 24; size to
   the supported canonical allocation, cash, aggregate/core and risk allowances.
   Gaps/slippage can exceed planned risk.
3. Require at least 2:1 plausible reward to planned loss for a fresh tactical
   entry, and reassess/exit in three to five sessions. An unsuccessful short
   trade cannot silently become a long-term holding. These rules are a research
   discipline, not a backtested profitable strategy.
4. Use explicit exit/re-entry triggers and maximum repurchase prices. Preserve
   a core holding when the business thesis remains intact rather than selling
   everything on a guessed pullback. Never chase or automatically average down.

Preserve the purpose and applicable strategy risk budget of each holding.
Use private current account evidence for actual funds and inventory.

Use the owner's directed total Cash & Sweep assumption for scenario planning,
not an amount added on top of the displayed broker balance. This is an owner
assumption, not confirmed settled cash or a newly verified deposit. Preserve
cash_basis=ledger_estimate and source provenance in the audited local snapshot.
Exact holdings, share counts, costs, cash, order IDs and account values belong
only in ignored local files, never in the public source repository. Subsequent
actual newly reported fills must be recorded before using their proceeds or changed shares. Local-ledger conditional plans follow account_record_authority.md.

A clearly dated next-session review cannot establish opening prices, broker
DAY handling, fills, settled funds or order inventory. A watch candidate needs
its own evidence and eligibility before a positive quantity can be proposed.

## Independent market discovery (2026-09-22 follow-up)

The owner clarified that opportunity selection must search beyond their
watchlist and aim to grow the portfolio. The seed list and
held-only monitoring cover only part of the market. Holdings and named
candidates must still be reviewed for risk and open orders, but membership in
either list earns no preference in independent opportunity ranking. Theme
labels are not catalyst evidence. Do not apply static AI/theme bonuses or
held-first ordering to broad discovery.

Use a separate broad US-listed common-stock and ETF price/liquidity screen,
with dated coverage counts and explicit exclusions, followed by focused
official-source diligence on the strongest candidates. Rank stocks and ETFs
separately; apply cash, sizing, overlap and pending-order constraints after
opportunity ranking. This is broad screening plus focused research, not
fundamental analysis of every company. An EOD momentum screen is only a
research queue, not proof of a weekly trading edge or a one-year growth thesis.
Do not force sector quotas or replace a good existing candidate just to be new.

Distinguish discovery candidates, researched setups and eligible conditional
order drafts. A newly discovered name has zero cleared shares until actual
evidence and account checks support a plan. Show whether new candidates offer
a better case than adding to an existing holding or retaining cash. When broad
data is stale or unavailable, say so; never quietly substitute the old watchlist
and describe it as market-wide research. Scheduled reports disclose discovery
coverage and meaningful shortlist changes under the existing email cadence.


## Email readability (2026-09-22 follow-up)

Keep scheduled and requested reports concise. Preserve automatic delivery
claims and check the actual purpose before considering a duplicate. Keep
rejected price scenarios separate from instructions. A no-action result
does not revoke a protective stop or tactical exit deadline.

Use one language and one primary narrative per message. For interactive reviews,
set presentation=compact and provide at most six short sections, with a summary
first and one card per trade. Use short labelled lines for shares, entry trigger,
limit, stop, target, risk and expiry. Put sources in a small link row. Do not append
the full older automated report to an owner review; retain its date and eligibility
distinction in a short footer. Formatting-only corrections must explicitly retain
the original price date and conclusions. Scheduled reports keep the four rules
below the decisions rather than ahead of every trade. Preserve all material
conditions and unknowns; brevity must never turn a scenario into a cleared order.
