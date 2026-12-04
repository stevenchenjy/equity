# Individual-stock trading study

The frozen specification is in [protocol.md](protocol.md). The rules and selection criteria were committed at `a22c5bd4` before computing strategy results. Data retrieval, model-free signal scanning, simulation and reporting are independent of the broker. This worktree contains no scheduler installation or live adapter change.

## Reproduce the study

Use Python 3.13 with pandas, NumPy, matplotlib and requests. In this directory run:

```sh
python3 replay.py
python3 -m unittest -v test_active_stocks
```

The research archive lives in the Documents/equity workspace. Set `EQUITY_RESEARCH_ARCHIVE` when replaying from another checkout. The archive contains the original Phase V quote and SEC snapshots and the supplementary immutable inputs in `.research-data-private/active-stocks-20261203`. The original frozen experiment data ships in the research worktree. The arguments `python3 market.py --fetch` and `python3 filings.py --fetch` explicitly enable public data retrieval. Provider intraday retention is short and revised data fails the stored digest checks. Retain the frozen archive for exact replay. No brokerage or model credentials are required.

The default result directory is `stock-trading-20261203/results` beneath the archive. For an independent run set `EQUITY_STOCK_RESULTS` to an empty output directory, preferably named `results` under a dedicated parent. Replay verifies the input hashes and reconciles every simulated account. The report, stock attribution chart and retrospective scanner examples accompany the results. [Local research report](../../../stock-trading-20261203/REPORT.md)

## Output guide

| File | Interpretation |
|---|---|
| prior_leaderboard.csv, prior_strategy_index.csv, prior_source_inventory.csv | Source-level result rows and original variants, one representative per phase and identifier, and hashes of the complete earlier research tree. Source row counts start at two for a CSV with a header. Some source records express scenarios, validation statistics or registrations and have no funded return. Closed lots, fills and opportunity cohorts retain their original units. Missing trade statistics are unknown. |
| leaderboard.csv, decision_rankings.csv | Each strategy, capital level, cost, exposure, universe and period, plus within-group ranks across profitability, risk, execution tier and corrected evidence. Dollar amounts are USD. Positive maximum drawdown denotes a loss from a peak. |
| equity_curves.csv.gz, trades.csv.gz, monthly.csv, annual.csv | Daily marks, individual fill legs, annual and monthly net performance. A basket net result appears on its final leg. Sum that field once per basket. The full simulation and the independently restarted 2024 evaluation are separate accounts. |
| benchmarks.csv, funded_benchmarks.csv, underlying_buy_hold.csv | Matched SPY holds financial exposure during the same clock intervals. SPY, QQQ and the same names also have passive comparisons. The equal-weight basket of traded names is an attribution diagnostic with hindsight. The funded comparison models actual startup affordability for each capital and unit precision. |
| inference.csv, inference_low_fee.csv, joint_daily_inference.csv, intraday_inference.csv | The locked Dow family, alternative fee scenario, broader joint family and exploratory short intraday window. Standard errors use circularly sampled blocks and p-values incorporate the maximum statistic. Pointwise intervals do not adjust for multiple comparisons. |
| universe.csv.gz, daily_signals.csv.gz, intraday_signals.csv, intraday_missing.csv | Dated candidate pools, scored decisions and genuine bar coverage. Market history is retrospective. The operational engine never reads future bars to issue a signal. |
| instrument_results.csv, instrument_tickets.csv.gz, liquidation_scenarios.csv | Actual fund-price histories, synthetic short and margin paths, theoretical option prices, integer-contract affordability and immediate-gap scenarios. Observed bar simulations estimate trades. Actual trades require execution receipts. |
| walk_forward_selection.csv, volume_sensitivity.csv, volume_contributions.csv | Purged annual rule selection and sensitivity of the four-name result to fees, slippage and dropping each issuer in turn. These are additional historical diagnostics. |

## Research scanner

`scan.py --bars PANEL.csv --roster ROSTER.json --date YYYY-MM-DD --rule gap_reverse` reads a completed panel for the 30-name historical roster. Use `--rule relative_volume` for the four-company case study. The input requires USD as-traded close, consistently adjusted open and close, dollar volume, split-consistent share volume, the explicit 21-session calendar, clock evidence and the roster source. A missing observation rejects the panel. The scanner emits an observation and hashes to stdout. The saved scanner examples are historical replays. This study adds no background service.

The options pricing code reuses the Phase I theoretical model. The primary data uses the Phase III dated stock roster and the Phase V pinned raw bars. Release events use all available original SEC Item 2.02 Form 8-K acceptance times from the 34 roster issuers, independent of later quarterly filings. These filings are public-disclosure proxies. They do not measure a surprise against analyst expectations.

To run the post-close four-stock watch, use `python3 observe.py --broker-read`. It reuses Equity’s pre-existing read-only Moomoo transport and exchange calendar. It retains derived indicators and provider response hashes, seals one observation per session and returns the same receipt on a retry. Runs require a completed regular session and a 20-minute publication allowance. An incomplete series fails the observation. The December 3 watch was invoked directly. No recurring task was installed.
