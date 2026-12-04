# Earnings research and prospective competition

The economic specification was committed at `ad750fe2`. The dated directory panel links original SEC Item 2.02 acceptance times to contemporaneous listing identities, including former issuers. Share classes use separate listing and accession keys. The closing archive is a third-party history of Nasdaq directory snapshots. The independent daily and five-minute tapes have narrower coverage. Historical estimates use the original acceptance clock of their underlying filings. Only the original registered prospective accounts and the new paper comparator collect forward evidence.

## December 3 findings

The $290 twenty-session earnings portfolio ended at $587.49 over January 2024 through November 2026. Its largest trade contributed $217.02, maximum drawdown was 60.5%, and its family-adjusted p-value against exposure-matched SPY was 0.9685. The five-session portfolio ended at $214.39, adaptive cash at $117.57 and passive fractional SPY at $463.46. Conditional long/short finished at $435.55 with a 57.2% drawdown and hypothetical borrow availability. None of the 18 daily strategies established reliable excess return.

The ten-minute bullish intraday account gained $72.35 in 13 trades over nine calendar weeks. The equivalent thirty-minute account gained $72.05. The narrow positive result merits independent observation. At the December 3 close, each of the four existing event-aware paper accounts and the new five-session comparator held $290. FIVE was the comparator’s pending December 4 earnings decision. [Historical profitability leaderboard](results/profitability_leaderboard.csv)

## Historical reproduction

From the root of this research worktree, with Python 3.13, NumPy, pandas and SciPy installed, run

```sh
export EQUITY_RESEARCH_ARCHIVE=/Users/messssi/Documents/equity
PYTHONPATH=. python3 experiments/earnings_alpha/reproduce.py replay
python3 -m unittest -q experiments.earnings_alpha.test_forward
```

The offline replay verifies the retained SEC ZIPs, dated Nasdaq earnings results, matched public disclosures, input tables and price tapes. It reconstructs the funded accounts, independent instrument tickets, probability calibration, block intervals, exposure-matched inference and comparative leaderboards in a temporary directory. The input hash list is in the local audit directory. The source acquisition and panel builders are `archive.py`, `filers.py`, `panel.py`, `fundamentals.py`, `disclosures.py` and `consensus.py`. Reacquiring an archive on a later date can produce a different vintage.

Use `profitability_leaderboard.csv` for a lookup across daily earnings rules, intraday horizons and the previous frozen research. A zero-trade portfolio has undefined win rate, expectancy and profit factor. CAGR is omitted for short windows. The `stocks_evaluated` column counts qualifying distinct tickers in each strategy’s data set. The primary daily portfolios begin with $290, use whole shares and settle proceeds before reuse. The signed SPY comparison follows the strategy’s daily exposure, before benchmark transaction costs. Passive fractional SPY uses the whole account and modeled costs. Short accounts assume a locate and 10% yearly borrow cost. The 1.5× margin sensitivity uses 8% annual financing. Slippage and regulatory costs are modeled. Historical order books and symbol-specific entitlements are unavailable.

The earnings rule ranks the absolute sector-relative reaction multiplied by capped relative volume, subject to the rule's sign and volume constraints. The adaptive rule uses fixed ridge regularization, annual chronological fits, action residuals estimated on earlier matured trades, and calibration from earlier out-of-year predictions. Return targets are capped for fitting. A position with an unpriceable mark receives a loss stress in the funded replay. Incomplete empirical forecast labels are counted in `outcome_coverage.csv`. The receipt-based EPS, revenue, guidance and organic-growth comparisons are descriptive. Selective recovery of text or analyst sources cannot affect the funded rankings. The empirical cash-flow innovation is relative to the same-duration prior-year filing.

Each intraday comparison uses a name already observed on the retained five-minute shortlist before its earnings reaction, sufficient prior daily liquidity, and a strictly later completed bar for execution. The matched ticket table compares identical opportunities on all three monitoring grids. The portfolio version takes the first available decision in timestamp and symbol order under the cash constraint. The intraday inference enumerates joint calendar-week sign flips and shows approximate week-cluster intervals. The short sample provides limited independent weeks. Ordinary/leveraged/inverse product comparisons use the actual product price dates and disclose affordable overlap. Current option payoffs use broker observations and conditional scenarios.

## Scheduled operation

The existing macOS integration publisher runs `forward.py` on its broad and shortlist entry points. The new comparator uses a separate research SQLite ledger, an immutable fingerprint, whole-share capacity, a 1% spread ceiling, current-session underlying data, fresh displayed size, paper cash and dated settlement. Decisions outside regular hours require a confirmed Item 2.02 release during the reaction window. A broker outage or old quote leaves the entry unfilled. Every fill carries the sealed decision, execution quote and benchmark observation, with missing benchmark marks reported explicitly. A 25% marked drawdown suspends new entries. The registered retirement and research-review criteria are in [the protocol](PROTOCOL.md).

The current JSON report includes per-profile standings and the counts of completed 30- and 10-minute windows with verified observations. After a host interruption, the surviving ledger resumes on the next invocation. Missed observations stay missing. Reinspect the installed report, launchd definition, runtime digests and retained read-only broker receipts with

```sh
python3 -m experiments.earnings_alpha.operations
```

The audit outputs, research report and the source/input manifest reside under `$EQUITY_RESEARCH_ARCHIVE/earnings-alpha-20261203`.
