# Equity Research — Canonical active-state policy

This contract applies to the **main household workflow**. For other installed
services use the [architecture map](repository_layout.md). The machine names
`daily_decision`, `phase5r_daily` and `daily_account_aware_decision` identify
the workflow, pipeline and decision. Retain compatibility identifiers and
negative controls in the state file.

## Authority and data flow

1. Verify the selected release, [active state](active_decision_state.yaml),
   maintenance inhibit, [executable configuration](active_production_config.json),
   [admitted adapters](../01_policies/production_strategies.json) and
   [input registry](allowed_active_inputs.csv). A conflict blocks the affected
   path. Archived material and previews cannot supply missing current inputs.
2. Use the approved private account, positions, order and execution records,
   dated household observations, current market session and official evidence.
   Check the [account authority](account_record_authority.md) and [household
   allocation](allocation_policy.md) separately.
3. [Recurring Codex research](ai_operating_decision.md) enters via validated
   thesis, valuation, plan, assessment and priority writers. An accepted record
   can change the decision. Chat prose has no independent decision authority.
4. Deterministic portfolio and capital checks produce the eligible conditional
   drafts. Bind the generation, decision, queue, plain text and HTML together.
   Preserve each separate assessment, delivery and execution receipt.

## Scheduling and delivery

The main `dailyrefresh` and `dailydecision` LaunchAgents use the selected
runtime. Swing observation, host availability, storage checks, Codex
assignments and external research services have separate purposes. Inspect
the actual jobs before claiming execution. See [release operations](macbook_github_macmini_workflow.md).

The [delivery policy](daily_delivery_policy.md) and [assessment cadence](assessment_cadence.md)
govern two required trading-day brief attempts, scoped intraday alerts,
status-only fallbacks and duplicate protection. Legacy comparison flags cannot
suppress a required brief. `send_daily_email.py` owns main delivery. Separate
watch permissions do not extend this sender. No message establishes a fill.

The main workflow does not access a broker or place orders. Manual drafts
require the owner's independent checks and execution. This state file cannot
authorize, disable or extend the separate Moomoo service.
