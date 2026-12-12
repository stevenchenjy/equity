# Equity Research — Current documents

Use this index for current instructions. Verify the relevant checkout, selected
release, timestamp and real inputs before acting. Start with the [architecture
map](repository_layout.md) to distinguish household Equity, the independent
cash Pilot and pending Advanced Trading.

## Which authority answers the question?

| Question | Governing material |
|---|---|
| What may Codex do? | [AI operating decision and four assignments](ai_operating_decision.md), [analyst procedure](analyst_followthrough.md), [research agreement](research_working_agreement.md), [owner requests](owner_review_preferences.md) |
| Which release and inputs are valid? | [Selected release](macbook_github_macmini_workflow.md), [state policy](active_state_policy.md), [state](active_decision_state.yaml), [admitted inputs](allowed_active_inputs.csv), [strategy bindings](../01_policies/production_strategies.json) |
| Which percentages apply? | [Active configuration](active_production_config.json), [allocation](allocation_policy.md), [core calculation](core_allocation_policy.md), [weights](dynamic_weight_policy.md), [effective receipt and historical comparisons](decision_usefulness_review.md). The current household minimum is 15% across SPY and QQQM together. The aggregate individual-stock ceiling is 85%. |
| Which account facts can be used? | [Planning authority](account_record_authority.md), [account state](account_state_policy.md), [reconciliation](account_reconciliation_policy.md), [feedback](feedback_intake.md), [execution records](execution_policy.md). A planning assumption never establishes a fill. |
| What can change a draft? | [Investment workflow](maintained_investment_workflow.md), [company model admission](company_valuation_admission.md), [action thresholds](action_threshold_policy.md), [capital decision contract](capital_decision_contract.md), [position purpose](position_purpose_reassessment.md), [price guidance](price_guidance_policy.md), [daily decision](daily_decision_policy.md) |
| Who can execute? | [Main brokerage boundary](../01_policies/brokerage_boundary.md), [manual approval](../01_policies/manual_approval_policy.md), [risk](../01_policies/risk_policy.md) and [checklist](../01_policies/trading_checklist.md). The [Moomoo services](repository_layout.md#moomoo-services) have separate mandates. |
| What can be sent? | [Assessment cadence](assessment_cadence.md), [daily delivery](daily_delivery_policy.md), [held-risk notices](standalone_risk_review_notifications.md). Keep explicit owner reviews and the two authorized private watch routes separate. |

## Research and operations

- **Evidence** — [Sources](../01_policies/source_policy.md), [daily collection](daily_research_policy.md),
  [market coverage](full_universe_data_policy.md), [backup](market_feed_backup.md),
  [SEC acceptance](sec_acceptance_index_extension_policy.md), [corrections](sec_acceptance_corrections.md),
  [issuer continuity](issuer_news_continuity.md), [official feeds](../01_policies/official_news_sources.json).
- **Analyst work** — [Discovery and research attention](research_opportunity_architecture.md),
  [scoped blockers and recurring work](workflow_followthrough_20260927.md),
  [objective budget](objective_research_budget_20260928.md), [long-horizon research](long_horizon_research_policy.md),
  [sensitivity inputs](../01_policies/long_horizon_research_policy.json),
  [earnings events](earnings_event_research.md), [strategies](multi_strategy_workflow.md),
  [market regime](../01_policies/market_regime_policy.json), [held risk](held_position_risk_visibility.md)
  and [intraday observations](market_intraday_risk.md).
- **Evaluation** — [Return objectives](return_objective_policy.md), [outcome evaluation](workflow_evaluation_policy.md),
  [momentum decision](momentum_integration_20260927.md), [frozen replay](momentum_reproducibility.md),
  [swing observation](swing_review_window_workflow.md) and [earnings survival](earnings_survival_study.md).
  Observations alone cannot promote a strategy.
- **Operations** — [Host availability](session_host_availability.md), [storage](runtime_mount_guard.md),
  [naming](equity_naming_policy.md) and [change verification](completion_gate.md).

## Read current evidence in production

Use paths relative to `/Users/messssi/LocalRuntime/equity`. Inspect generation
identity, timestamp, session, coverage and dependencies. A directory name
or a report in the authoring clone gives no assurance of freshness.

| Location | Evidence |
|---|---|
| `00_project_control/current_production_status.local.md` and `00_project_control/run_logs/` | Refresh and job health, selected worker, assignment policy receipts |
| `08_reviews/decision_publications.local/current/` | Verified manifest, daily decision JSON and Markdown, capital decision, risk view, queue and both brief formats |
| `04_research/company_research/`, `04_data/equity_research/`, `05_risk_and_positions/` | Private research records, opportunity journal, company-model admissions, plans, account and household observations |
| `08_reviews/analyst_followthrough.local/` and `08_reviews/capital_work_queue.local/` | Evidence, attempts, accepted changes and unfinished work |
| `08_reviews/current/` and `08_reviews/momentum_experiment.local/` | Research backlog, opportunities, company cases, market regime, thesis follow-up and separate experiment outcomes |
| `07_automation/email_delivery/` and `06_execution_records/` | Delivery evidence and manual execution records, each with its own proof |

## History

See [archive and recovery](../11_archive/README.md) for superseded documents,
prior evaluations, dated audits and original strategy history. The
[December 12 reconciliation](../11_archive/operating_guidance_20261212/reconciliation.md)
records the observed state and limitations. Use live verified records for
current decisions.
