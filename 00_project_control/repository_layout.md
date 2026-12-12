# Equity Research — Architecture map

## From question to evidence

| Stage | Owner and inputs | Result and next consumer |
|---|---|---|
| Collect | `dailyrefresh`, official filings and news, market data, validated local accounts | Dated source bytes, observed facts and research queues for Codex and deterministic readers |
| Investigate | [Four Codex assignments](ai_operating_decision.md#recurring-assignments) and authorized interactive work | Company thesis, countercase, valuation, comparison, rejection or conditional plan with explicit dependencies |
| Admit | [Research writers](analyst_followthrough.md), source hashes, dates, locks, [input registry](allowed_active_inputs.csv) | Versioned records for the next generation. Private watches hand off changes to regular analysts. |
| Calculate | [Admitted strategies](../01_policies/production_strategies.json), [account authority](account_record_authority.md), [household policy](allocation_policy.md) | Reconciled exposures, risk checks, funding, eligible whole shares, scoped blockers and manual drafts |
| Publish | `create_daily_decision_and_brief.py` and `decision_publication.py` | One verified generation for decision, queue, capital, risk, text and HTML. The [main sender](daily_delivery_policy.md) verifies eligibility and claims. |
| Follow up | Human review, confirmed feedback, outcome and thesis reviews | Account updates from evidence, performance observations and the next research question |

The separate publisher can consume verified evidence from main. Only the
authorized Pilot service controls its orders. Its ledger, simulated portfolios
and hypothetical proceeds cannot overwrite the main account.

## Checkouts and installations

| Location | What it establishes |
|---|---|
| `/Users/messssi/Desktop/equity` on `main` | Maintained household source, instructions, tests and versioned policies |
| `/Users/messssi/LocalRuntime/equity` | Selected production release and private state. Check the actual worker, generation and effective receipt. [Release controls](macbook_github_macmini_workflow.md) govern transitions. |
| `/Users/messssi/Documents/equity` | Audit materials and private watch evidence. The directory itself is outside Git. |
| `Documents/equity/earnings-alpha-research` on `integration/equity-20261203` | [Integration source and recovery](/Users/messssi/Documents/equity/earnings-alpha-research/00_project_control/research_integration_and_recovery.md). Inherited household settings here are historical. |
| `review/moomoo-advanced-1212`, `experiments/pilot/advanced/` | [Offline review](/Users/messssi/.codex/worktrees/moomoo-advanced-1212/equity/experiments/pilot/advanced/README.md). Verify the current worktree and pending changes before evaluating a proposal. |

## Moomoo services

The following paths are under `~/Library/Application Support/`. Check each
loaded job's arguments against its own `releases/<digest>/release.json`,
listed file hashes and current receipt. A loaded job alone proves neither
completed research nor a trade.

- **Research publisher** — `org.equity.research.integration-reports-v1`
  uses `EquityOperationalReports`. It combines public and authorized
  read-only observations with material-change Codex reviews. See the
  [integration policy](/Users/messssi/Documents/equity/earnings-alpha-research/00_project_control/ai_operating_decision.md).
- **Autonomous cash Pilot** — `org.equity.pilot.cash-monitor-v1` uses
  `EquityLivePilot`. Its [formal and experimental mandates](/Users/messssi/Documents/equity/earnings-alpha-research/experiments/pilot/README.md)
  have separate qualification rules and a shared USD 290 ceiling. The
  execution service owns reservations, working orders, fee and fill
  reconciliation, risk monitoring and STOP. Native cash DAY limits and
  eligible scanner routes have different gates. A permitted session or
  instrument alone cannot establish forecast coverage or order eligibility.
- **Pending Advanced Trading** — the proposed stock selection and funded
  replacements, expanded daily-reset products, long options, debit and credit
  verticals, covered calls, cash-secured puts, margin and direct shorts are
  outside current Advanced authority. Existing qualifying cash Pilot activity
  remains governed by its own rules. The [rollout plan](/Users/messssi/.codex/worktrees/moomoo-advanced-1212/equity/experiments/pilot/advanced/ROLLOUT.md)
  separates the initial proposal from later class decisions. It calls for an
  owner-signed mandate, qualified routes, selected release, tested feeds,
  lifecycle monitoring and escalation, and a reconciled handoff to a single
  writer. The signed projection for the four assignments is also pending.
  The [latest readiness review](/Users/messssi/.codex/worktrees/moomoo-advanced-1212/equity/experiments/pilot/advanced/READINESS.md)
  supersedes the earlier synthetic report procedure for the dated package.
  The [continuity design](/Users/messssi/.codex/worktrees/moomoo-advanced-1212/equity/experiments/pilot/advanced/CONTINUITY.md)
  still requires actual independent monitoring and escalation evidence.
  The proposed formal one-share closeout exception also remains inactive.
  Fixtures, proposal amounts and paper results cannot authorize activation.

## Directory ownership on main

| Paths | Ownership and retention |
|---|---|
| `.codex/`, `graphify-out/` | Local tooling and generated navigation. Preserve graph relationships through Graphify. |
| `00_project_control/`, `01_policies/` | [Current operating authority](current_documents.md), executable settings and strategy registrations. Runtime logs and receipts stay private. |
| `02_filings/issuer_filings/`, `03_source_data/equity_research/` | Tracked admitted SEC bytes, ledger, index and extensions alongside generated data. Keep receipt identities and history. |
| `04_data/equity_research/` | Valuation inputs, observations and admissions. The composed valuation bundle differs from the durable analyst store. |
| `04_research/company_research/` | Dossiers, opportunities, priorities, research views, decisions and outcome history |
| `05_risk_and_positions/`, `06_execution_records/` | Private account and household records, plans and confirmed manual execution evidence. Examples have no account authority. |
| `07_automation/` | LaunchAgent templates and installers, briefs, exact sent copies and delivery ledgers |
| `08_reviews/` | Current publication generations, research queues, private reviews and frozen observations |
| `09_scripts/equity_research/` | Implementation and tests. `daily_common.py` owns checkout-relative paths. Keep all three `equity_research` directory wrappers. |
| `11_archive/` | [Historical recovery](../11_archive/README.md) and private predecessor retention. No decision inputs. |

A fresh clone lacks many runtime directories. Follow the registry and writer
for optionality. Generated files can include unique receipts. Preserve
`portfolio_archive.py` predecessors, `valuation_input_bundle.py` history and
[frozen momentum versions](momentum_reproducibility.md). Check strategy and
experiment hashes before moving a shared dependency. Use the
[display configuration](../01_policies/equity_display_names.json) for branding.
For path changes, check registries, readers, service arguments and ignored
runtime files and rehearse the release away from live state.
