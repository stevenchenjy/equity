# Reserved 2026 test of the original bank rules

**The examined-period profitability advantage failed to repeat.** From January 2 through November 30, 2026, the two banks selected on earnings relative to shareholder equity returned **−0.54%**, the hybrid returned **−0.11%**, and equal weights across all eight earned **2.63%**. The simple momentum rule returned **12.81%**, the spread **9.65%**, and the factor-neutral portfolio **7.85%**. SPY earned **8.09%**. This window is short and includes a different sector return path. All five rules ran under the previously specified parameters. No candidate beat equal-weight banks at a 5% familywise threshold in the reserved primary test. [Design lock](protocol.json) · [Full metrics](results/metrics.csv) · [Familywise comparison](results/common_factors/uncertainty.csv)

| Frozen portfolio | Jan 2–Sep 30 total return | Jan 2–Nov 30 total return | Jan 2–Nov 30 max drawdown | Jan 2–Nov 30 adverse-cost return |
|---|---:|---:|---:|---:|
| All eight banks, equal weights | 7.74% | 2.63% | 18.82% | 2.43% |
| Two momentum leaders | 14.38% | 12.81% | 17.01% | 11.77% |
| Momentum long/short spread | 11.11% | 9.65% | 6.71% | 6.83% |
| Factor-neutral momentum | 9.74% | 7.85% | 4.48% | 5.03% |
| Momentum plus profitability | 2.49% | −0.11% | 20.03% | −1.19% |
| Two highest profitability ratios | 4.75% | −0.54% | 19.08% | −0.74% |
| SPY | 12.47% | 8.09% | 11.46% | 7.93% |
| QQQ | 21.03% | 7.68% | 19.90% | 7.52% |
| TQQQ | 49.89% | −3.24% | 52.56% | −3.39% |
| Treasury cash proxy | 2.87% | 3.60% | 0.00% | 3.60% |

**Primary horizon.** The independent secondary design fixed the original roster, rule definitions, costs, complete benchmark family and the cutoff procedure before calculating any 2026 bank returns. The latest French daily factor vintage observed ended September 30, giving 187 comparable sessions for all ten accounts. The 20-session joint circular bootstrap uses 2,000 draws. Momentum, the best raw candidate in this primary window, had an annualized arithmetic mean excess return against equal banks of 9.08 points, with a pointwise 95% interval from −5.89 to +23.70 points and a familywise one-sided p-value of 0.387. The sample spans fewer than ten full 20-session blocks. Each sequence was historical and the period's general market history was public. [Complete primary account returns](results/common_factors/returns.csv.gz) · [Excess-return uncertainty](results/common_factors/uncertainty.csv)

**Secondary horizon.** The 45-calendar-day delay for the neutral strategy's risk estimates made all eleven monthly decisions through November feasible with the September factor vintage. Daily benchmark, stock and Treasury data covered 229 trading sessions. All accounts run continuously from the same December 31, 2025 cash anchor. Their first 187 returns match the primary outputs exactly. Six-factor attribution ends in September. Across that shared sample, targeted-neutral momentum realized a market loading of −0.008, size loading of 0.082 and value loading of −0.075. Neutrality at formation does not eliminate estimation error and subsequent drift. October–November results are descriptive. [Six-factor loadings and intervals](results/common_factors/factor_attribution.csv) · [Full-window account returns](results/full_market/returns.csv.gz) · [Formation exposures](results/target_neutrality.csv)

**Observation timing.** Current-year filings entered the frozen signal only after their actual filing dates and two subsequent trading sessions. All eight original annual filings for fiscal 2025 were available for the March 2, 2026 decision. Their filing dates ran from February 13 through February 25. January and February decisions consequently used fiscal 2024 records. The original 104 accession rows and historical price prefix were preserved. New prices were linked at each issuer's December 31 adjusted close, eliminating a change of vendor normalization at the seam. The stock clock, split/dividend validation, broker assumptions and modern-vintage limitations carry over from the historical study. [Original 2025 accessions](data/fundamentals.csv.gz) · [Monthly scores and available dates](results/signal_sources.csv) · [Pinned source and dependency hashes](data/manifest.json) · [Historical study](../README.md)

Run from the parent equities directory. Public 2026 observations and dependency hashes are pinned locally. To examine a different upstream vintage, pass a new empty directory to `reserved/inputs_2026.py --fetch`. That optional acquisition needs the same data-fetch package used for the historical study.

```sh
python3 reserved/inputs_2026.py
python3 reserved/run_2026.py
python3 -m unittest discover -s reserved -p test_reserved.py -v
```

The persistent-file tests reconstruct every simulated cash balance, fill mark and cost, unit position, daily NAV, total return, maximum drawdown, and matched-lot P&L in the base accounts for both windows. The common window has 267 simulated fills and 160 closed lot matches. The full window has 320 fills and 192 matches. The windows overlap. Their counts should not be added to represent unique activity. All portfolios in this directory are research simulations. [Coverage and audit counts](results/coverage.json) · [Full-window executions](results/full_market/trades.csv.gz) · [Full-window equity curves](results/full_market/equity_curves.csv.gz)
