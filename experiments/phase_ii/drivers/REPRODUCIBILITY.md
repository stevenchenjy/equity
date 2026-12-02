# Replaying Phase II on Python 3.12 and 3.13

Two fresh offline replays reproduced the choices, executions and account paths for all 178 verified ETF accounts. Both used the frozen inputs on arm64 with NumPy 1.26.4 and pandas 2.3.3. The original interpreter was Python 3.13.2. Each replay reran development and reserved evaluation, review diagnostics, annual and monthly comparisons, and the independent result verifier. The comparison covers the 129 CSV, gzip-compressed CSV and JSON outputs in the results directory. It excludes rendered charts.

| Compared with original Python 3.13.2 run | Fresh 3.13.2 | Clean environment, 3.12.6 |
|---|---:|---:|
| Byte-identical files, out of 129 | 129 | 38 |
| Identical nested strategy choices, out of 28 | 28 | 28 |
| Identical matched-control choices, out of 172 | 172 | 172 |
| Identical execution identities, out of 36,434 | 36,434 | 36,434 |
| Maximum absolute difference in 271,985 daily returns | 0 | 1.01 × 10⁻¹³ or less |
| Maximum absolute difference in daily NAV | $0 | $0.00000101 or less |
| Maximum absolute difference in fill notional | $0 | $0.000000101 or less |
| Raw closed FIFO matches | 30,218 | 30,224 |
| Matches with entry notional of at least $0.01 | 29,292 | 29,292 |

Execution identity includes strategy, symbol, side, date, signal date and reason. All band choices, portfolio risk flags, and frozen input and code identities agree. The largest difference in a fitted nested scale was 1.78 × 10⁻¹⁵. The cross-version audit lists the 91 differing artifacts, the largest numeric change by field, and unmatched lot keys by panel. Decompressing the CSVs leaves the same file-equality counts. [Python 3.12 comparison](python312_comparison.json) · [Python 3.13 comparison](python313_comparison.json)

## Why six more FIFO matches appeared

The inherited FIFO matcher processes every positive residual quantity. It retires a lot when its balance reaches exactly zero. A tiny positive floating-point remainder can persist until a later sale, creating another matched entry/exit pair. Across the nine panels with full ledgers, 97 keys occurred only in the original run and 103 only in the 3.12 replay. Every such key had opening notional below $1.02 × 10⁻¹⁰ and absolute net P&L below $1.02 × 10⁻¹¹. The largest net P&L difference among keys present in both runs was about $0.0000000100. [FIFO matcher](../../multi_strategy/engine.py) · [Per-panel key audit](python312_comparison.json)

The frozen count-based metrics give each matched fragment one vote. Across all published summaries, the largest absolute cross-version changes in an account row were 6 matches, 2.49 percentage points in win rate, 4.23 calendar days in mean holding time and $11.51 in mean net P&L per match. These maxima occur in different accounts or scenarios. The reserved base panel had identical match keys on both interpreters.

## Stable per-account lot statistics

The post-hoc table retains each matched FIFO fragment whose adjusted units × adjusted entry price is **at least one cent**, for both long and short positions. All 29,292 retained keys agree by account, symbol, direction, entry date and exit date. The threshold removes 926 subcent entries from the original and 932 from the clean 3.12 replay, including any genuine subcent allocations.

All 178 rows have identical retained counts, win fractions and average holding days. The largest difference across accounts was $1.90 × 10⁻¹¹ in expectancy and 6.37 × 10⁻¹² in profit factor before CSV rounding. Independent exports on both interpreters produced the same CSV bytes at its published 12-significant-digit precision. [Per-account statistics](economic_lots.csv)

Each win has positive net P&L after the ledger's matched execution and borrow costs. Expectancy is the arithmetic mean net P&L per retained match. Mean holding time uses calendar days. Profit factor divides positive net P&L by the absolute sum of losses. Accounts without closed matches have count zero and blank statistics. Profit factor is blank when there are no losses. Accounts and lots in distinct experiment panels are repeated simulations.

## Reproduce

Use the package versions in the experiment README and change into `experiments/phase_ii`. Choose a fresh result directory for each interpreter and run these commands with that environment's Python.

```sh
audit_dir="$(mktemp -d)"
replay_dir="$audit_dir/results"
python study.py --phase all --output "$replay_dir"
python review_diagnostics.py --output "$replay_dir"
python comparison_tables.py --output "$replay_dir"
python verify_results.py --output "$replay_dir"
python drivers/replay_audit.py --other "$replay_dir" --output "$audit_dir/replay_comparison.json"
python drivers/replay_audit.py --reference "$replay_dir" --output "$audit_dir/economic_lots.csv"
```

The final two commands compare against the published results and calculate the stable lot table directly from the new ledgers. Save their outputs outside the replay directory so repeated audits enumerate the same 129 study artifacts. [Comparator and lot summary code](replay_audit.py) · [Environment setup](../README.md)
