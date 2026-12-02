# Return enhancement and dynamic exposure

[Guide to both research phases](INDEX.md) · [Phase II report](REPORT.md) · [Registered design](DESIGN.md) · [Strategy definitions](SIGNALS.md) · [Data audit](DATA.md) · [Phase I starting point](../multi_strategy/REPORT.md)

This folder is an offline experiment on a separate research branch descended from Phase I commit `a87477a3`. The Phase I ledger and statistics are imported unchanged. All historical quotations, rates and reference series used to reproduce results are local. Fresh-source retrieval is an explicit separate operation. Public broker documentation supports the feasibility assessment. No account or trade service is used.

## Reproduce the ETF experiment

Use Python with NumPy 1.26.4, pandas 2.3.3 and Matplotlib 3.10.9. The repository includes the Phase I requirements file. A fresh environment can be created with Python 3.12. Run the following from the research checkout.

```sh
python3.12 -m venv /tmp/equity-phase-ii-env
source /tmp/equity-phase-ii-env/bin/activate
python -m pip install -r experiments/multi_strategy/requirements.txt
cd experiments/phase_ii
python data_io.py
python study.py --phase development
python study.py --phase reserved
python review_diagnostics.py
python comparison_tables.py
python verify_results.py
python charts.py
python -m unittest discover -v
```

To keep the checked-in results intact on a repeat run, pass the same `--output /path/to/new/results` argument to each of study.py, review_diagnostics.py, comparison_tables.py, verify_results.py and charts.py. The development phase slices ETF inputs through December 31, 2025, and saves the choices, fitted control weights and identities in results/locked.json. The reserved phase requires that record and validates its input and implementation digests. Replacing a source vintage requires a new study identity.

## Reproduce the supplementary studies

Run these commands from this experiment directory after the ETF study. The timing control uses earlier signed ETF weights. The return attribution uses actual simulated holdings, and the quote check uses a second public source. The stock study has its own input manifest and execution assumptions.

```sh
python timing/attribution.py lock
python timing/attribution.py evaluate --period examined
python timing/attribution.py evaluate --period reserved
python -m unittest discover -s timing -v
python drivers/attribute.py
python drivers/check_quotes.py
python drivers/replay_audit.py
(
  cd equities
  python inputs.py
  python study.py
  python concentration.py
  python chart.py
  python audit.py
  python -m unittest -v test_equities
  python reserved/inputs_2026.py
  python reserved/run_2026.py
  python -m unittest discover -s reserved -p test_reserved.py -v
)
```

The earlier study includes the shared ledger and risk tests, the theoretical options exercise, public options-index comparisons, the broker feasibility review and its own offline reproduction commands. [Phase I experiment guide](../multi_strategy/README.md) · [Stock and options reference study](equities/README.md) · [Reserved stock study](equities/reserved/README.md) · [Timing controls](timing/README.md) · [Return attribution and independent price checks](drivers/README.md)

## Experiment map

| Location | Contents |
|---|---|
| [protocol.json](protocol.json), [grid.json](grid.json), [supplementary budget design](budget_design.json) | Dates, hypotheses, execution/carry scenarios, uncertainty settings, drawdown bands, 43 primary-grid rows and 9 additional fractional allocations. |
| [All 52 accounts, 2011–25](results/history/comparison.csv), [all 52 accounts, January–November 2026](results/reserved/comparison.csv) | Side-by-side base and adverse costs, feasibility assumptions, volatility, drawdowns, capital use, estimated intervals and worst modeled two-gap return. Blank ratios have undefined denominators. |
| [Historical monthly](results/history/monthly.csv), [historical annual](results/history/annual.csv), [reserved monthly](results/reserved/monthly.csv), [reserved annual](results/reserved/annual.csv) | Net calendar-bucket returns from all 52 daily series. First and last session and session count identify partial periods, including 2026 through November. |
| [Fund reset comparison](results/qqq_reset_diagnostic.csv), [nested 2026 uncertainty](results/nested/2026/bootstrap_vs_spy.csv) | Observed leveraged fund vs daily financed and mechanical QQQ paths. The separate nested family test evaluates the seven historically selected and scaled accounts. |
| [Historical comparison](results/history/metrics.csv), [historical index](results/history/) | Net performance, unit-level trading and financing costs, NAV and signed holdings, executions, matched lots, risk and attribution across 2011–25. The starting capital is $100,000 per account. |
| [Historical crisis comparison](results/crisis/metrics.csv) | 2007–09 fresh accounts, including any actual model maintenance calls and next-close liquidation fills. Instrument or warm-up exclusions are recorded alongside the table. |
| [Different start dates](results/start_sensitivity.csv), [2019–25 sensitivity](results/starts/2019/sensitivity.csv) | Fresh funding in 2013, 2016, 2019 and 2022 with the same end date. Separate adverse costs, one additional session of delay, and standard-margin clamps. The 2019–25 results were previously examined. |
| [Nested validation](results/nested/inner_validation.csv) | Three inner calendar years per outer start, with risk scaling fitted using two earlier years per validation year. Each outer folder holds realized selected accounts. Each fold starts from cash. |
| [Reserved comparison](results/reserved/metrics.csv), [matched controls](results/reserved/risk_matched.csv) | Historical January–November 2026 returns, own-volatility, beta, gross and drawdown matches, each fitted before the interval. Inspect the realized mismatch as well as the return difference. |
| [Primary tests](results/reserved/primary_tests.csv), [uncertainty sensitivity](results/reserved/bootstrap_vs_spy.csv), [metric intervals](results/reserved/metric_intervals.csv) | Two registered contrasts against fitted SPY controls, separate familywise exploratory contrasts against full SPY, and pointwise block-bootstrap intervals for annualized growth, Sharpe and Sharpe difference. |
| [Reserved frontier](results/reserved/pareto.csv), [locked bands](results/reserved/locked_bands.csv), [expanded menu](results/reserved/budget_menu/) | Non-dominated return/maximum-drawdown or return/volatility points, historical winners tested out of sample, and a separately registered nine-account conservative extension. |
| [Liquidation scenarios](results/reserved/liquidation_stress.csv), [execution sensitivity](results/reserved/sensitivity.csv) | Simultaneous extreme shocks applied to each observed end-of-day weight vector, a second gap before forced sale, and recalculated adverse-cost, delayed and capped-margin accounts. |
| [Rolling relationships](results/history/rolling_correlations.csv.gz), [conditional correlations](results/history/conditional_correlations.csv.gz), [market episodes](results/history/market_regimes.csv) | Pairwise 126-session correlations at each month-end and correlations conditional on SPY falling at least 2% in one day. Crisis, sideways, bear and bull windows use marked portfolio returns. |
| [Asset exposure decomposition](results/reserved/etf_attribution.csv), [historical French six-factor attribution](results/history/french_factor_attribution.csv) | Daily arithmetic exposure estimates. The first model includes SPY, QQQ minus SPY, intermediate Treasuries, gold and EFA minus SPY. French estimates use the pinned research-factor history where it covers an entire period. |

## Reproduction checks

A second run under the original Python 3.13.2 installation reproduced all 129 core CSV and JSON outputs byte for byte. A fresh Python 3.12.6 environment with the dependencies pinned above selected the same rules, control allocations and drawdown-band winners. It reproduced the 178 audited ETF accounts and all 36,434 simulated fill identities. The largest difference in any audited daily account return was below 0.00000000000011. The two published comparison tables are tested against the computed results. [Original-environment audit](drivers/python313_comparison.json) · [Fresh-environment audit](drivers/python312_comparison.json) · [Report tests](test_phase_ii_report.py)

The raw FIFO ledger can count a floating-point remainder as a separate matched lot. This affects count-weighted trade metrics on some portfolios. Across the ETF accounts, excluding matches with opening value below one cent gives the same 29,292 lots, win fractions and average holding times in both environments. In the stock study, the second environment also produced small differences in raw count-weighted statistics for historical sensitivity scenarios. All stock-study ledger checks passed for both the examined and reserved windows. [Comparable ETF lot statistics](drivers/economic_lots.csv) · [Cross-version replay and FIFO reconciliation](drivers/REPRODUCIBILITY.md)

## Interpreting the accounts

A reported growth rate compounds terminal NAV over elapsed calendar years. The 2026 cumulative return covers eleven months. Volatility and cash-relative Sharpe use 252 sessions. Drawdowns are positive peak-to-trough loss magnitudes. Underwater time runs from the prior peak to recovery, censored at the last observation when necessary. A blank recovery date identifies an unrecovered loss. Alpha is the annualized daily regression intercept from SPY excess returns. Net results include distribution-adjusted returns, transaction costs, interest, short charges and financing.

All development and reserved periods fund fresh accounts at the previous close and first trade at the next available close. The extra-delay variant pushes the decision vector forward another session, including the initial investment. Gross leverage is absolute position value divided by equity. Look-through measures assign +3 to TQQQ and −3 to SQQQ, and report both absolute and signed exposure. Actual fund returns incorporate their daily reset and internal costs. Simulating a 3× diversified portfolio uses different collateral, positions and financing. Capital efficiency is net CAGR above cash divided by average look-through gross. A comparison should also consider tail losses, margin use and elapsed recovery time.

The 3× financed research accounts assume one-third initial margin and 25% maintenance. Other base funded accounts assume 50% initial margin and 25% maintenance. The separate standard-margin sensitivity limits funded gross targets to 2×. The calibrated monthly SPY benchmark grid includes 0–300% exposures. The sample fit and target increment can limit a match. Drawdowns depend on the path after the fit. All margin numbers are illustrative. A broker can require different collateral by instrument and change it intraday.

The two-gap stress fixes holdings at each observed close, applies the stated first shock, and marks the additional adverse move before any called account exits. The second move is 40% of each first-day percentage shock on the already-shocked price. The model charges adverse trading fees at a forced sale. Cash is fixed over these instantaneous stress moves. Historical engine maintenance calls, financing carry and next-close liquidation appear in the actual simulated daily ledgers. Counts of stressed position dates are exposure diagnostics, not estimates of the probability of liquidation.

The paired tests use synchronized draws across all strategies in a family. The principal block has 20 sessions, with 1 (iid), 5 and 60 as sensitivity checks. Percentile intervals for growth use a 252-session convention, while point-estimate CAGR in the accounts uses elapsed calendar time. The Sharpe and CAGR intervals are pointwise. A nearly year-long sample with 20-session blocks contains relatively few independent blocks. Public awareness of prior market events also limits claims of independent confirmation.
