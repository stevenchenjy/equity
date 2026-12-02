# Shadow portfolio reports

The weekly, monthly and checkpoint commands read the existing five Phase VI shadow books and write a Markdown report with a machine-readable JSON companion. On December 2, 2026, at 3:38 p.m. Eastern, all three commands found the original registration and zero completed return intervals or fills. The independent health job had reported healthy at 3:31:42 p.m. Eastern. The opening $25,000 per book is registered simulated capital. Performance awaits the first eligible marks. [Public verification summary](evidence/initial/summary.md) · [Machine-readable counts](evidence/initial/summary.json)

## Run a report

Run from the hardening checkout. An offset-aware cutoff fixes the information available to the report. Omit it to use the invocation time. Weekly reports accept an ISO week or a date in the week. The monthly period format is year and month. The registered checkpoints are 20, 60, 126, 252 and 756 full sessions.

```sh
cd "$HOME/Documents/equity/post-phase-vi-hardening"
PHASE_VI_PY=/Library/Frameworks/Python.framework/Versions/3.13/bin/python3.13
"$PHASE_VI_PY" -m experiments.phase_vi_hardening.reporting.report weekly \
  --period 2026-W49 --as-of 2026-12-02T15:38:00-05:00
"$PHASE_VI_PY" -m experiments.phase_vi_hardening.reporting.report monthly \
  --period 2026-12 --as-of 2026-12-02T15:38:00-05:00
"$PHASE_VI_PY" -m experiments.phase_vi_hardening.reporting.report checkpoint \
  --session 20 --as-of 2026-12-02T15:38:00-05:00
```

The command prints its output directory. Detailed prospective reports and their health evidence stay under `~/Library/Application Support/EquityPhaseVIReports/`. Use `--out` to choose a directory within that private tree. The private root and its report and receipt directories must be physical directories owned by the current user with owner-only permissions. Existing detailed files require the same ownership and privacy. The reader and writer refuse linked receipt and output files. Repeated use of a directory verifies existing contents and rejects conflicting bytes. The `--aggregate` switch produces a shareable summary of sample size, fill-link counts, dates and operating health. The tracked examples with holdings, synthetic symbols and simulated fills are generated exclusively from the labeled temporary fixture. [Populated Markdown](examples/normal/report.md) · [Populated JSON](examples/normal/report.json) · [No-sample Markdown](examples/empty/report.md) · [No-sample JSON](examples/empty/report.json)

## Reading the figures

- The report includes the opening mark separately from completed close-to-close return intervals. Cumulative net return uses ending NAV divided by registered starting cash. Period return compounds the observed daily net returns in the window. Period maximum drawdown starts at the previous marked NAV and includes all observed closing NAVs in the interval. Inception drawdown starts with original capital. Both drawdowns are positive peak-to-trough losses.
- The monthly table compounds calendar-month observations available through the last displayed mark, which can be a partial month. JSON also gives each month's contribution restricted to the selected period. The report identifies missing closes, late reconstructions, incomplete benchmarks and withheld inputs. A period with no completed returns has null performance. Its last known holding and its mark date can predate that period.
- The six relevant controls for each book are SPY, QQQ, TQQQ, accrued cash, the equal SPY/IEF/GLD control and that book's prior-beta-matched SPY/cash control. Each comparison compounds identical valid daily intervals for the book and control. The difference is in percentage points. Incomplete control coverage gives a null full-period benchmark result and an explicit paired count.
- Capital utilization means gross funded market value divided by NAV. The closing snapshot includes signed funded exposure and delta, gross leg delta, effective leverage after netting by underlying, collateral requirements and spendable cash. Holdings carry instrument class, signed units, funded weight and engine ownership. Instrument summaries distinguish ordinary securities, leveraged funds and inverse funds.
- Turnover uses fill price times signed units and contract multiplier. Purchases and sales are separate positive magnitudes. Net signed notional is purchases less sales. Gross turnover divides their sum by the arithmetic mean of opening NAV and every observed interval-ending NAV. JSON also gives the half-gross convention. A transfer, distribution or split does not create fill turnover.
- Financing, stock borrow, direct fees, spread and slippage are differences of cumulative cost ledger totals across the report endpoints. Cash interest is separate. Positive costs are expenses. The signed attribution table records their deductions alongside market, sector, selection, instrument, sizing, timing, leverage and hedge effects. Engine-owned sleeve P&L, common cash/funding and an explicit residual reconcile to the change in NAV. Attribution is descriptive.
- Recommendations count unique sealed opportunity versions per engine. JSON also gives each book's assessment counts and dispositions. The reason table distinguishes engine rejection/deferral, portfolio allocation withholding, order outcomes, and cancellations. A single decision can appear at more than one recorded stage. A terminal unfilled DAY order retains its recorded explanation.
- The report gives closing risk flags for a registered leverage ceiling, applicable drawdown threshold, margin call or insolvency alongside previously sealed reduction decisions. A mark crossing an evaluation threshold can occur between permitted trades. The ordinary and risk-driven fill traces verify the original order, book, decision, opportunity, position and source references. A broken link remains visible and makes the command exit nonzero. The JSON retains full identifiers, dated decision sources, composite geared-instrument quote receipts, signed amounts and settlement dates.
- Early checkpoints reproduce the original sealed descriptive comparison. The prospective 756-session test and its completeness requirements remain those recorded in Phase VI. These reports provide no live execution evidence or evidence of skill from a short sample. The separately registered matched-opportunity controls address a different comparison. [Control study](../controls/README.md)

## Information cutoff and source integrity

The reader takes the source collector's shared file lock, clones the main SQLite file and any committed WAL to a private temporary directory, and captures the existing head and inception witnesses. It then releases the lock and opens only the clone with SQLite read-only and query-only settings. This allows the database reader to create any shared-memory sidecar inside the temporary directory. A busy writer gives a retryable timeout. The report process has no collector registration, scheduler, price retrieval or brokerage path.

The journal hash chain, monotone seals, registered policy hashes and evidence class are checked. A weekly or monthly cutoff is the earlier of the requested timestamp and period end in New York. The reader stops at the first later seal. A historical close acquired during recovery is visible only from its actual seal time. Later appends cannot change the earlier prefix. Once a selected checkpoint exists, the report ends at its original sealed transaction and uses that transaction's recorded comparison. Before the checkpoint, its status is pending and the report shows the available progress.

Health comes from the local independent job's receipt, active stdout, regular rotated stdout logs or a previously retained private receipt. The selected check must have occurred by the effective cutoff. A healthy receipt must reference a verified hash, event count and registration within that prefix. Its timestamp, age, status, issues and replay evidence are reported separately from investment performance. A healthy historical receipt can cover an earlier head. The receipt carries a stale flag after 90 minutes. The report retains the selected original payload in the private output and in a content-addressed report archive. `--health-receipt` accepts a saved receipt validated against that archive. If the eligible historical receipts were lost before retention, operating health is reported as unavailable. Future receipts cannot fill that gap. With exchange dates outside the validated frozen calendar, coverage identifies the first unknown date.

## Verify offline

The normal example has two return intervals and seven synthetic fills. The separate original Phase VI demonstration was reconstructed to its published 1,514-event chain head. All 16 fills across five books resolve to their original decision and order. Sixteen execution quotes and all 17 decision-source references verify. The native B fill has both its canonical capital opportunity and capital-generation source. A separate forced-sale test induces a real maintenance breach in the simulator and verifies that only the preceding risk decision in the same book can explain the sale. [Original demonstration receipt](evidence/original_demo.json)

```sh
"$PHASE_VI_PY" -m unittest experiments.phase_vi_hardening.reporting.test_reporting -v
"$PHASE_VI_PY" -m experiments.phase_vi_hardening.reporting.verify_demo
"$PHASE_VI_PY" -m experiments.phase_vi_hardening.reporting.report weekly --fixture normal \
  --as-of 2026-12-04T20:00:00-05:00 --out experiments/phase_vi_hardening/reporting/examples/normal
"$PHASE_VI_PY" -m experiments.phase_vi_hardening.reporting.report weekly --fixture empty \
  --as-of 2026-12-02T15:00:00-05:00 --out experiments/phase_vi_hardening/reporting/examples/empty
"$PHASE_VI_PY" -m experiments.phase_vi_hardening.reporting.report weekly --aggregate \
  --as-of 2026-12-02T15:38:00-05:00 --out experiments/phase_vi_hardening/reporting/evidence/initial
```

The following commands reproduce the original demonstration's 20-session checkpoint and completed December month. Both use the January 8 request time. The checkpoint ends at its December 31 18:05 Eastern seal, while the month ends at December 31 23:59:59.999999 Eastern. Each contains 20 observed intervals.

```sh
"$PHASE_VI_PY" -m experiments.phase_vi_hardening.reporting.report checkpoint --fixture original \
  --session 20 --as-of 2027-01-08T20:00:00-05:00
"$PHASE_VI_PY" -m experiments.phase_vi_hardening.reporting.report monthly --fixture original \
  --period 2026-12 --as-of 2027-01-08T20:00:00-05:00
```

Tests cover partial and empty periods, as-of weekly/monthly boundaries, pending and sealed checkpoints, comparable benchmark pairs, missing links and altered source hashes, unfilled limit orders, signed turnover, costs and attribution reconciliation. They also reproduce identical JSON and Markdown after a subsequent SQLite WAL append, and identical historical output after moving the eligible health receipt into the rotation archive.
