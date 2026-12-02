# Phase V research and reproduction

[Consolidated Phases I–V report](REPORT.md) · [Owner decision brief](OWNER_DECISIONS.md) · [Architecture alternatives](ARCHITECTURES.md) · [Readiness matrix](READINESS.md)

| Deliverable | Working record |
|---|---|
| 1. Current investment methodology | [Production decision audit](METHODOLOGY.md) |
| 2. Archived recommendations and decisions | [As-recorded census](history/README.md) · [All six horizons by action](history/results/quality.csv) |
| 3 and 5. Hybrid signals and investment horizons | [Original filings and out-of-time models](hybrid/README.md) · [Stock-return comparison](hybrid/results/return_horizons.csv) · [Fundamental outcomes](hybrid/results/company_horizons.csv) |
| 4 and 6. Entry/exit and portfolio construction | [Matched ideas, real share denominations and funded histories](construction/README.md) |
| 7. Advanced instrument decision framework | [Payoffs, limits, capital, broker evidence and cash](instruments/README.md) |
| 8 and 9. Experimental decision intelligence and prospective register | [Schema, operating guide, live receipt and tests](registry/README.md) |
| 10. Actual account coverage | [Broker reconciliation and exact remaining records](account/README.md) |
| 11 through 14. Architecture, readiness, consolidated findings and owner choices | [Six architectures](ARCHITECTURES.md) · [Research and implementation readiness](READINESS.md) · [Consolidated report](REPORT.md) · [Owner decisions](OWNER_DECISIONS.md) |
| 15. Evidence, commands and verification | [Experiment and parameter registry](evidence/phase_v_registry.csv) · [Prior input integrity](evidence/baseline.json) · [Deterministic output checksums](evidence/replay.json) |

### Evidence vintage and interpretation

The isolated branch descends from `3a4395f6`. Six protocol files were committed in `15e97b9c`. The supplemental event and grouped-price studies are labeled separately. All historical data, including chronological test periods, are observed retrospective evidence. Earlier phases contain 151 historical registry rows covering candidates, families and panel accounts with overlapping identities. Phase IV has its own registered questions. The Phase V links resolve every new experiment to its protocol, attempted comparisons and saved outcomes. Quantitative reliability, plausible payoff, software correctness, operational feasibility and truly prospective outcomes have different standards. [Earlier registries](../phase_iv/REGISTRY.md) · [Phase V evidence registry](evidence/phase_v_registry.csv) · [Readiness data](evidence/readiness.csv)

The baseline integrity check reads the pinned Git tree and verifies every one of its 672 historical research files. The working research interpreter was CPython 3.13.2 with NumPy 1.26.4, pandas 2.3.3, SciPy 1.17.1, Matplotlib 3.10.9 and openpyxl 3.1.5. A Python 3.12.6 hybrid replay agreed on all registered results and 16 of 20 files byte-for-byte. The maximum difference in the four other outputs was less than 0.000000000001 with identical labels and missingness. Exact output comparison uses the canonical 3.13 environment and the checked-in inputs. [Cross-interpreter receipt](evidence/interpreter_comparison.json)

### Reproduce from the repository root

The public replay writes fresh results into a temporary directory and checks every byte against the committed reference. It requires the packages above and runs without a broker or credentials. The optional private pass also requires the owner's protected historical archive, including the frozen account evidence. Re-exporting revised vendor histories or today's brokerage evidence would create a different vintage. Individual study guides document exact provenance, units, assumptions and component commands.

~~~sh
python3.13 experiments/phase_v/evidence/baseline.py
python3.13 experiments/phase_v/replay.py
python3.13 experiments/phase_v/replay.py --with-private
for section in history account hybrid construction registry; do
  python3.13 -m unittest discover -s "experiments/phase_v/$section" -q || exit 1
done
python3.13 -m unittest discover -s experiments/phase_v -p test_phase_v.py -q
~~~

A detached-checkout replay independently checked the hybrid, funded construction and instrument results, plus the local private aggregates. The byte checks are recorded by file; operating timestamps are deliberately separate. Synthetic registry tests cover time boundaries, input failures and recovery, rejected and deferred decisions and all six checkpoint markouts. A genuine future outcome becomes evidence only at its registered horizon. [Replay hashes](evidence/replay.json) · [Private aggregate replay](history/replay.json)

All **45 Phase V tests** passed, as did 34 Phase III and 37 Phase IV tests. The existing suite ran 2,255 tests with one skip and zero failures. The fresh checkout reproduced **38 artifacts** byte-for-byte, including six private-source historical aggregate tables and the account coverage. All 12 research documents rendered successfully and their local links resolved. The production checkout was clean at `0b68725d` and all four registered adapters passed admission. [Verification receipt](evidence/verification.json)

### Read current collector state

~~~sh
python3.13 experiments/phase_v/evidence/operations.py
python3.13 experiments/phase_iv/forward/audit.py
launchctl print "gui/$(id -u)/org.equity.research.local-account-evidence-v1"
~~~

The first two commands audit this Mac. Installing the experimental decision register is a separate action documented in its operating guide. Production source, prior research artifacts, the original Nasdaq and account collectors, and the research-only recommendation service each have their own evidence of operation. [Decision service](registry/README.md) · [Nasdaq evidence](evidence/nasdaq_status.json) · [Account coverage](account/coverage.json)
