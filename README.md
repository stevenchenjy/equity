# Equity Research

Equity Research maintains investment cases for a household portfolio. Recurring
Codex assignments investigate companies and compare uses of capital. Python
checks the evidence, reconciles account records, calculates exposure and risk,
and produces conditional plans for the owner.

**The owner decides and executes main Equity trades.** The separately authorized
**Moomoo Pilot** can act autonomously within its cash mandate. **Moomoo Advanced
Trading is pending activation.** The three have different sources of authority.

[Architecture map](00_project_control/repository_layout.md) ·
[Operating authority](00_project_control/current_documents.md) ·
[Codex policy](00_project_control/ai_operating_decision.md) ·
[Reconciliation report](11_archive/operating_guidance_20261212/reconciliation.md)

## From evidence to a decision

1. **Collect and check.** Public filings, issuer releases, market observations
   and dated, private account records establish what was knowable. A successful
   collection can still leave a material question open.
2. **Research.** Codex maintains company theses, investigates earnings, tests
   counterarguments and valuations, compares opportunities and revisits plans.
   A supported rejection is a useful conclusion. Missing evidence stays explicit.
3. **Record.** Authorized analyst reviews submit source-linked records through
   validated writers. A thesis, admitted company valuation, opportunity assessment
   and allocation plan serve different purposes. The next generation uses the
   accepted versions. See the [analyst runbook](00_project_control/analyst_followthrough.md).
4. **Calculate and publish.** Deterministic code checks policy, account state,
   prices, whole shares, funding and execution prerequisites. It publishes a
   decision and matching text and HTML. The scheduled sender checks each
   authorized purpose and delivery history independently.
5. **Review outcomes.** Preserve the original thesis, contrary evidence, actual
   execution records and later observations. Keep hypothetical results separate
   from broker-confirmed events.

The [four assignments](00_project_control/ai_operating_decision.md#recurring-assignments)
use Codex through ChatGPT. Main's refresh and sender do not call a model.
Their zero embedded-call counters say nothing about Codex usage or
[separate API billing](https://help.openai.com/en/articles/9039756-managing-billing-for-chatgpt-and-the-api-platform).

## Household policy

| Measure | Main Equity policy approved December 11, 2026 |
|---|---|
| SPY and QQQM combined | 15% minimum and baseline target, with no prescribed split |
| Individual stocks combined | 85% target and aggregate ceiling, with no fixed single-stock cap |
| Cash | 0% target and no mandatory internal reserve |

Use the [selected configuration](00_project_control/active_production_config.json)
and [effective policy receipt](00_project_control/decision_usefulness_review.md).
The [allocation policy](00_project_control/allocation_policy.md) applies to
household exposure. Reconcile transfers once and check spendable funds,
orders and available shares at each broker. A policy percentage alone cannot
establish current exposure, eligibility or a fill.

## Execution and notification boundaries

- **Main Equity** uses `daily_decision` and `phase5r_daily`. It has no broker
  order route. Each trading day has two required brief attempts, including
  unchanged conclusions. [Delivery policy](00_project_control/daily_delivery_policy.md)
  distinguishes status-only messages, intraday alerts and requested reviews.
  The two private watches have narrow, independent Gmail permissions.
- **Moomoo Pilot** runs in a separate installed service. Its authorization,
  writer, ledger, research checks, stops and broker reconciliation govern
  execution. Including Moomoo in household exposure gives the main workflow
  no access to Pilot capital.
- **Advanced Trading** has a separate offline implementation. Its proposed
  portfolio, financing, derivatives, short, monitoring and signed research
  routes require independent activation. See the [scope and release map](00_project_control/repository_layout.md#moomoo-services).
  Paper studies and historical experiments confer no trading authority.

## Working in this repository

Start with [AGENTS.md](AGENTS.md). The maintained main source, selected
production checkout and separately packaged research services can differ.
Use the [release procedure](00_project_control/macbook_github_macmini_workflow.md)
before interpreting a source change as installed behavior. A fresh clone
omits private accounts, research ledgers and generated publications.

Run the active tests from the repository root with Python 3.13.

```sh
python3 -B 09_scripts/equity_research/run_active_tests.py
python3 -B 09_scripts/equity_research/production_strategies.py --root . --json
python3 -B 09_scripts/equity_research/verify_active_state_guard.py --static-only --json
```

[Historical records and recovery](11_archive/README.md) ·
[More projects by Steven Chen](https://stevenchenjy.github.io/)
