# Portfolio comparability and matched instrument controls

**D versus C measures the combined financial effect of changing portfolio policy.** The two books can differ in strategic exposure, company holdings, drawdown response, use of TQQQ and use of SH. Their shared scoring calendar makes their wealth directly comparable. An observed wealth difference alone cannot identify the value of choosing a geared instrument. As of December 2, 2026 at 20:30 UTC the verified prospective ledger contained its registration, zero completed closes and zero eligible comparisons. [Dated opening report](results/opening.json) · [Frozen book registration](../../phase_vi/configs/shadow.json)

## Eight comparability checks

| Dimension | Finding across A, B, C, D and E |
| --- | --- |
| Starting capital | Each book opens with $25,000 USD of settled cash, zero holdings and zero previous orders. Each uses whole units. Model accounts have independent buying power and inventory. |
| Valuation timestamps | All five mark on the same regular US close including early closes. B alone can queue native proposals intraday using already available prior-session marks. That queue has no intraday NAV or same-tick simulated fill. |
| Market data availability | Each book draws from the same sealed market packet and cutoff. The six core instruments and held names require marks for a completed daily transaction. Company opportunities, sector comparators and secondary watches can lack coverage. B’s collection of a new private draft before close gives it a different opportunity set. A late recovery marks existing holdings and records lateness. |
| Cash returns | All five use modeled 3% annual cash carry, ACT/365, and the same settlement engine. Spending, settlement and differing reserve targets produce different cash interest dollars. The analytical matched-beta benchmark can apply 6.5% hypothetical financing above unit exposure. |
| Transaction costs | Each funded book uses per-instrument nominal closes, 5 bp modeled half-spread, 2 bp adverse slippage, 1 bp stock fee with $0.01 minimum, modeled depth and the same settlement and affordability checks. Different orders incur different dollar costs. The analytical market benchmarks omit trading friction. |
| Corporate actions | The shared simulator applies dated splits to opening units and pending orders, and credits distributions on eligible beginning holdings. The public source approximates payment on the ex-date. Adjusted series supply signals and benchmark returns. Holdings use nominal prices plus explicit actions. The regression exercises a split on the exit date and a post-split-basis dividend. |
| Performance | Same funded NAV and close-to-close return calculation in all five books. Residual positions remain marked. Dollar attribution reconciles to the NAV change. Security markouts use their own reference clocks and can exist without a fill. |
| Benchmark periods | Common December 2 anchor and December 3 first full session. The 20/60/126/252/756-session checkpoints and four primary pairs remain fixed, with 756 the primary evaluation. Same-date SPY/QQQ/TQQQ, cash, equal SPY/IEF/GLD and prior signed-beta controls have different financing or availability assumptions. Missing beta can break its cumulative comparison. |

The common ledger, executable accounting and deterministic five-book cross-checks support these design findings. Future source coverage, fills and effective exposures require dated observations. [Funded routing and valuation](../../phase_vi/shadow/books.py) · [Public marks](../../phase_vi/shadow/market.py) · [Settlement and corporate actions](../../phase_vi/execution/simulator.py) · [Accounting and benchmark calculations](../../phase_vi/shadow/attribution.py) · [Tests](test_controls.py)

## What the five books measure

| Book | Opportunity set and exposure | Interpretation of registered comparison |
| --- | --- | --- |
| A | Funded 99% SPY target with rounding, costs and a rebalance band. | Funded passive comparator for B and C. |
| B | Eligible native buy/add or explicit sell. Existing holdings, limit prices, expiry, the 10%-per-add cap and cash constrain orders. | B–A measures the entire funded active process including missed fills and cash drag. |
| C | 60% strategic, 20% active, 15% tactical, 5% reserve. Cash longs, 1.0× exposure ceiling, 20% drawdown threshold. Company drafts evaluated after close. | C–A combines different underlying exposures, sizing and timing. |
| D | 55% strategic, 20% active, 15% tactical, 5% hedge and 5% reserve. 1.5× ceiling and 30% drawdown threshold. Its tactical route can hold one-third cash notional in TQQQ. SH has a conditional 1.25%-of-NAV maximum. | D–C includes company-sleeve inventory/funding, 5 points less strategic budget, possible protection, path-dependent risk scale, geared-fund tracking, costs and cash. Permitted gross exposure and actual portfolio beta can differ. |
| E | 70% tactical, 20% hedge budget, 10% reserve. 1.25× ceiling, 25% drawdown threshold and a conditional 5%-of-NAV SH maximum. | E–QQQ combines regime timing, hedge, cash, sizing and funded costs versus a frictionless market series. |

For D–C the report divides each book’s lagged sleeve contributions by its own previous NAV, then takes the difference. Strategic, active, tactical, protective, cash/funding and residual contributions sum to the daily D–C return. The cumulative calculation weights each book’s contributions by its own prior wealth relative to initial capital. Dollar contributions divided by $25,000 telescope to the terminal cumulative return difference. These are accounting contributions. Cross-sleeve interactions and differences in counterfactual company selection generally prevent a unique causal allocation of the portfolio spread. [Risk budgets and scaling](../../phase_vi/risk/protocol.json) · [Attribution implementation](study.py)

The frozen signed-beta benchmark credits residual cash at 3% for exposure at or below 1×. A negative beta therefore produces a cash weight above 100%, without stock-borrow fees or a locate. Above 1× it charges 6.5% on financed exposure. Interpret this series as an analytical benchmark. A funded short has different collateral, borrowing and execution economics. [Benchmark implementation](../../phase_vi/shadow/attribution.py)

## Separately registered experiment

Commit `d7b14ecb` registered the analytical controls on December 2 at 15:26 Eastern, before the first eligible anchor close. Version `VI-HARDEN-CD-ROUTE-1` has SHA-256 `c03ad79d476afc8580dcf9ad96324fa0425b2f4720d88a4b2e5f821ae3b0a014`. The reader checks this hash, validates the predecessor policy and verifies every link in the source ledger prefix through the requested as-of time. [Registration](protocol.json) · [Source validation](source.py)

1. Select a timely positive QQQ opportunity with the same frozen version and separate eligible C and D assessments. Both the original registration and this control registration must precede the signal close. The recorded assessments establish a shared proposal. Each modeled arm may run even when its original portfolio allocation was deferred. Source selection occurs before any fill. Preserve missing, noncommon, late and nonpositive dispositions.
2. Give both arms $25,000. At the signal close target $3,750 of signed daily QQQ exposure with either $3,750 of QQQ or $1,250 of TQQQ. Compute units from decision-time prices. The fine-unit control floors to 0.001 unit and the funded whole-unit control floors to whole shares. Actual signal exposures can differ by rounding. Opening exposures can diverge further after a price gap or a partial fill. Both differences are reported.
3. Submit for the subsequent close. Hold without rebalancing, then submit a sale at the close preceding each 1/5/20-session exit. Use the same model for cash carry, costs, depth, corporate actions and settlement. Cash released by the geared route accumulates at the same rate. A failed or partial trade remains in the comparison when the price path is complete. A missing/late required close leaves the pair unscored. Open inventory after an incomplete exit stays marked and is disclosed.
4. Report TQQQ-minus-QQQ after-cost return for each independent signal cohort, plus the mean among covered pairs. The 1-session result is the primary descriptive measure. Longer overlapping cohorts illustrate compounding, tracking and shared market paths. Each cohort starts afresh, so these returns do not describe an investable sequence of repeated $25,000 allocations. No new significance test is registered. [Paired simulation](study.py)

The synthetic fixture created 30 closing packets, including 23 eligible signals, one late signal and six without a positive target. It produced 19/11/2 scored pairs at 1/5/20 sessions. At one session, the mean was +2.63 bp with fine units and +2.39 bp with whole units. The fixed synthetic fourth-session capacity allowed only one TQQQ share from a 27-share request. The comparison retained that partially filled arm and its original target. The five-book fixture’s cumulative D–C difference was +50.74 bp, of which +35.62 bp came from the strategic sleeve, +12.30 bp from tactical holdings and +2.83 bp from cash/funding, subject to rounding. These are deterministic accounting examples. [Fixture and per-horizon coverage](results/synthetic.json)

## Reproduce

From the isolated repository root, compare the fixture with its committed result and run the tests.

```sh
python3 -m experiments.phase_vi_hardening.controls.fixture --output /tmp/equity-controls-synthetic.json
cmp /tmp/equity-controls-synthetic.json experiments/phase_vi_hardening/controls/results/synthetic.json
python3 -m unittest -v experiments.phase_vi_hardening.controls.test_controls
```

The following command reproduces the published opening report byte for byte from the read-only source. Select a later, already elapsed timestamp and a new private output directory to inspect subsequently sealed observations. Detailed prospective reports include simulated dollar attribution, identifiers and modeled fills. The CLI restricts them to the owner-only directory `$HOME/Documents/equity/.research-data-private`. Existing identical output is reusable. A conflicting result requires a new directory.

```sh
python3 -m experiments.phase_vi_hardening.controls.study \
  --db "$HOME/Library/Application Support/EquityMultiHorizonResearch/ledger.sqlite3" \
  --as-of '2026-12-02T20:30:24.424452+00:00' \
  --output-dir "$HOME/Documents/equity/.research-data-private/hardening-controls-opening"
```

For a portable coverage report, add `--aggregate`. The resulting `controls-summary.json` contains cutoff, registration and sample counts, without source hashes, opportunity identifiers, units, NAVs or returns. An invocation without `--output-dir` prints this aggregate for prospective data. Synthetic reports can be exported in full. The frozen registration hash remains visible in every output.

```sh
python3 -m experiments.phase_vi_hardening.controls.study \
  --db "$HOME/Library/Application Support/EquityMultiHorizonResearch/ledger.sqlite3" \
  --as-of '2026-12-02T20:30:24.424452+00:00' --aggregate
```
