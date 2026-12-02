# Equity Phase VI research platform

Five funded shadow accounts measure compounded after-cost USD growth using future data. The first eligible full session is December 3, 2026. Each starts with $25,000 of simulated cash. The decision source, the public observations and the five private sets of holdings in the research ledger have distinct roles. [Owner report](REPORT.md) · [Acceptance and limits](READINESS.md) · [Operating guide](shadow/OPERATIONS.md)

## Deliverables

| # | Component | Implementation or evidence |
|---|---|---|
| 1 | Six architecture alternatives and selected components | [Architecture](ARCHITECTURE.md) |
| 2 | Versioned opportunities, provenance and validity | [JSON Schema](engines/opportunity.schema.json) · [Validation](engines/schema.py) |
| 3 | Core, active, tactical and protective engines | [Operating rules and examples](engines/README.md) |
| 4 | Instrument comparison and rejected alternatives | [Comparison code](execution/comparison.py) · [Scenario comparisons](execution/results/instrument_comparisons.csv) |
| 5 | Funded allocation, simple controls and replacement costs | [Allocation](risk/allocation.py) · [Sizing comparison](risk/results/sizing_fixture.csv) |
| 6 | Seven fixed/adaptive risk profile pairs | [Preregistered risk configurations](risk/protocol.json) |
| 7 | Unified risk, stress, drawdown, recovery and impairment | [Risk study](risk/README.md) · [Mixed-asset stress accounts](risk/results/stress_book.csv) |
| 8 | Five independently funded portfolios and per-engine holdings | [Shadow books](shadow/books.py) · [Synthetic sleeve contributions](results/shadow_demo_sleeves.csv) |
| 9 | Order, settlement, financing and option lifecycle simulator | [Execution rules and tests](execution/README.md) |
| 10 | Immutable decisions, security outcomes and attribution | [Journal](shadow/journal.py) · [Markouts](shadow/outcomes.py) · [Performance attribution](shadow/attribution.py) |
| 11 | Account-size feasibility, costs and utilization | [Funded accounts](risk/results/capital_funded.csv) · [Instrument eligibility at seven capitals](risk/results/capital_instruments.csv) |
| 12 | Offline broker contract and both adapters | [Adapter interface](execution/adapters.py) · [Mock and simulator tests](execution/test_execution_vi.py) |
| 13 | Idempotent scheduled runs, health, restart and safe stop | [Operations](shadow/OPERATIONS.md) · [Crash and timing tests](shadow/test_recovery.py) |
| 14 | Hypotheses, frozen budgets, controls and endpoints | [Prospective registry](REGISTRY.md) · [Machine-readable specifications](configs/shadow.json) |
| 15 | Automated integration, component and regression verification | [Verification record](evidence/verification.json) |
| 16 | Machine-readable results and reproducibility | [Simulation ledger summary](results/shadow_demo.json) · [Reproduction hashes](evidence/replay.json) |
| 17 | Findings, conclusions and limitations | [Research report](REPORT.md) · [Readiness matrix](READINESS.md) |
| 18 | Local reproduction and operator commands | Commands below and [operating guide](shadow/OPERATIONS.md) |
| 19 | Open policy decisions, data gaps and real permissions | [Owner decisions](OWNER_DECISIONS.md) |

## Reproduce the public results

The clean replay uses CPython 3.13.2, NumPy 1.26.4, pandas 2.3.3 and SciPy 1.17.1, with the earlier Git-tracked data vintages in the same checkout. Offline studies write to temporary directories and compare every byte against the reference. The account and market-vintage evidence attached to operating receipts is machine-specific. The shadow runs on the Python standard library. The risk study uses seed 20261202 and the three-year shadow checkpoint uses seed 62026. [Replay manifest](evidence/replay.json) · [Input provenance](evidence/baseline.json)

~~~sh
cd /Users/messssi/Documents/equity/phase-vi-research
python3.13 experiments/phase_vi/replay.py
python3.13 experiments/phase_vi/replay.py --tests
python3.13 -m unittest discover -s 09_scripts/equity_research/tests
python3.13 experiments/phase_vi/evidence/baseline.py test-phases
~~~

The complete predecessor invocation is documented in [the verification record](evidence/verification.json). Some earlier suites use direct-script imports in separate directories. A fresh-worktree replay uses a new checkout of the committed tree and the commands above for Phase VI. Local Git may already contain the branch.

~~~sh
PHASE_VI_CHECK=$(mktemp -d)
git worktree add --detach "$PHASE_VI_CHECK/research" research/phase-vi-20261202
(cd "$PHASE_VI_CHECK/research" && python3.13 experiments/phase_vi/replay.py && python3.13 experiments/phase_vi/replay.py --tests)
git worktree remove "$PHASE_VI_CHECK/research"
~~~

For a single study or fixture, run the following from the checkout root. Each command writes under its named temporary path.

~~~sh
PHASE_VI_OUTPUT=$(mktemp -d)
python3.13 -m experiments.phase_vi.engines.examples --out "$PHASE_VI_OUTPUT/decisions.json"
python3.13 -m experiments.phase_vi.execution.study --out "$PHASE_VI_OUTPUT/instruments"
python3.13 experiments/phase_vi/risk/verify.py --receipt "$PHASE_VI_OUTPUT/risk.json"
python3.13 -m experiments.phase_vi.shadow.demo --out "$PHASE_VI_OUTPUT/shadow"
~~~

## Inspect the operating books

~~~sh
cd /Users/messssi/Documents/equity/phase-vi-research
python3.13 -m experiments.phase_vi.shadow.install status
python3.13 -m experiments.phase_vi.shadow.install audit
~~~

The first command inspects the two launchd labels and recent status receipts. The second verifies the deployed code and replays the private research ledger. Original public source responses and any owner-specific source text are held in the user’s private Application Support directory. The shareable results contain synthetic companies, historical public market data and redacted operating evidence. [Frozen rules](REGISTRY.md) · [Preservation and provenance](evidence/baseline.json)
