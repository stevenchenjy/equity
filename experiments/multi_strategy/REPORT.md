# What Equity can learn from 19 years of ETF backtests

**December 1, 2026 · USD total returns through December 31, 2025**

The strongest case for further study is downside protection through diversification. On the 2019–25 historical holdout, equal weights in US equities, intermediate Treasuries and gold earned **12.52% annualized with a 17.03% maximum drawdown**. A four-asset trend rule earned **11.58% with a 14.40% drawdown**. SPY earned **17.16% with a 33.72% drawdown**. Both diversified portfolios gave up growth. Both also reduced losses in the financial crisis and the 2022 bear market. [Holdout comparison](results/test/metrics.csv) · [Market episodes](results/test/regimes.csv) · [Financial crisis](results/train/regimes.csv)

The highest-return holding was TQQQ at **42.17% annualized**. Its largest loss was **81.66%**, and recovering its November 2021 high took 1,111 calendar days. The stock/bond/gold portfolio had the highest cash-relative Sharpe ratio at **1.02**. The only trend rule selected on validation earned **8.55%** on the holdout and suffered SPY's full 33.72% drawdown. No candidate in the prespecified non-benchmark family showed positive mean excess return over SPY at the 5% familywise threshold. The existing Equity strategy lacks a reconciled return series covering these dates, so its relative performance remains unknown. [Selection record](results/selection.json) · [Statistical uncertainty](results/test/uncertainty.csv) · [Equity account evidence](research_notes.md)

![Growth of capital and drawdowns for SPY, TQQQ, equal-weight stock/bond/gold, and the four-asset trend rule](results/holdout.png)

## Priorities for the next study

1. **Use equal-weight SPY/IEF/GLD as the first diversification control.** Its Sharpe ratios in training, validation and test were 0.72, 0.63 and 1.02. Its annual traded notional, counting buys and sells, averaged 0.41× NAV in the holdout. It lost 11.3% in 2022 and took 713 days from its prior high to recover its deepest drawdown. A next study should test whether the protection survives different bond duration, lower gold weights and fresh market conditions. The investable implementation requires three long ETF positions. [Period results](results/test/metrics.csv) · [Validation](results/validation/metrics.csv)
2. **Carry forward the four-asset, multi-horizon trend rule as a defensive alternative.** Its maximum drawdowns were 9.4%, 6.7% and 14.4% across the three periods. The rule held about 72% gross exposure on average in the holdout. Its SPY beta was 0.33. It lost 7.2% in 2022 and returned 25.9% during the 2020 rebound, when SPY gained 69.8%. Its daily returns correlated 0.81 with equal weight, so holding both would still leave substantial shared risk. A validation-beta-matched SPY/cash control returned 8.70% with a 14.06% drawdown in the holdout. The trend rule added 2.88 points of CAGR with similar drawdown, although its realized volatility was 0.99 points higher. [Training](results/train/metrics.csv) · [Holdout regimes](results/test/regimes.csv) · [Correlation](results/test/correlation.csv)
3. **Replicate the weekly 200-day rule before drawing a conclusion about timing.** It returned 13.5% with an 18.9% drawdown, well ahead of its monthly counterpart in the holdout. It lost 10.4% in the sideways 2015 window and had a lower validation Sharpe than the monthly rule. A prospective comparison with the same signal clock and a passive control would test whether the weekly advantage survives. [Validation regimes](results/validation/regimes.csv) · [Frozen grid](protocol.json)

QQQ is the useful higher-return, unleveraged control. Its 22.52% holdout CAGR came with a 35.12% drawdown and substantial growth-stock exposure. SPY leverage and TQQQ warrant separate risk-budget discussions only if the larger losses, recovery times and funding dependence are acceptable. No risk appetite or live strategy was selected.

## What was measured

The panel contains eight actual ETFs. SPY, QQQ, IEF, GLD, IWD and IWF cover the full input window, with SH and TQQQ added from their actual first quotes. The training sample spans 2007–13, validation spans 2014–18 and the final test spans 2019–25. Earlier quotes initialize the indicators. Each period starts with the same $100,000 cash account and includes entry costs. The protocol was committed at `6afb9ee6`; the source, frozen data and validation choice were committed at `d44c46ef` before the holdout run. The 27 holdout rows include four benchmark accounts. [Protocol](PROTOCOL.md) · [Configuration](protocol.json) · [Data audit](DATA.md)

Weights are decided at a session close. Reductions commit units and increases commit dollars for the next close. Only earlier holdings earn the move into execution. The base case charges 2.5 basis points per side, the observed Treasury proxy plus 150 basis points on financing, and 50 basis points on borrowed market value. Short collateral earns no rebate. The adverse case charges 15 basis points per side, a 350-basis-point financing spread and 300 basis points for borrowing. The rate used for an interval was observed at least seven calendar days before its end. Daily adjusted ETF prices include distributions and splits. Fractional fund units, auction execution, constant spreads and locates are simulation assumptions. [Execution and margin accounting](ENGINE.md) · [Cost stress](results/test/cost_stress.csv)

## The full holdout comparison

Drawdown is reported as a positive loss magnitude. Beta is the slope on daily SPY excess returns. Gross exposure measures average absolute position value divided by NAV at the fund level. The TQQQ row owns one fully paid fund with approximately three times its underlying daily index exposure. Complete records include monthly and annual returns, benchmark differences, tail losses, risk ratios, costs, recovery times and matched-lot statistics. [Full metrics](results/test/metrics.csv) · [Annual returns](results/test/annual.csv) · [Monthly returns](results/test/monthly.csv) · [Rule definitions](README.md#strategy-rules)

| Holding or rule | CAGR | Max drawdown | Sharpe | SPY beta | Avg. gross |
|---|---:|---:|---:|---:|---:|
| Treasury cash proxy | 2.8% | 0.0% | — | 0.00 | 0.00× |
| SPY buy and hold | 17.2% | 33.7% | 0.76 | 1.00 | 1.00× |
| QQQ buy and hold | 22.5% | 35.1% | 0.85 | 1.15 | 1.00× |
| TQQQ buy and hold | 42.2% | 81.7% | 0.82 | 3.39 | 1.00× |
| 100-day trend, monthly | 11.3% | 25.4% | 0.69 | 0.40 | 0.77× |
| 150-day trend, monthly | 8.6% | 33.7% | 0.42 | 0.67 | 0.81× |
| 200-day trend, monthly (validation choice) | 8.5% | 33.7% | 0.42 | 0.67 | 0.81× |
| 200-day trend, weekly | 13.5% | 18.9% | 0.83 | 0.44 | 0.80× |
| SPY / inverse SPY regime | −0.8% | 44.9% | -0.08 | 0.36 | 1.00× |
| QQQ with conditional SPY short | 17.9% | 35.9% | 0.75 | 0.98 | 1.10× |
| Four-asset relative momentum | 7.6% | 30.6% | 0.33 | 0.61 | 1.00× |
| Four-asset multi-horizon trend | 11.6% | 14.4% | 0.99 | 0.33 | 0.72× |
| Inverse volatility, SPY / IEF / GLD | 8.4% | 17.0% | 0.75 | 0.19 | 1.00× |
| Equal weight, SPY / IEF / GLD | 12.5% | 17.0% | 1.02 | 0.34 | 1.00× |
| 50/50 SPY trend and inverse volatility | 8.7% | 20.0% | 0.61 | 0.42 | 0.90× |
| Two-session RSI reversion | 11.7% | 24.9% | 0.65 | 0.52 | 0.34× |
| QQQ / SPY relative-value pair | −0.5% | 14.7% | -0.84 | 0.03 | 0.75× |
| 12% volatility target, 1× cap | 11.5% | 20.9% | 0.70 | 0.60 | 0.77× |
| 12% volatility target, 1.5× cap | 11.2% | 22.5% | 0.65 | 0.62 | 0.82× |
| SPY daily 1× target | 17.2% | 33.7% | 0.76 | 1.00 | 1.00× |
| SPY daily 1.5× target | 22.8% | 46.2% | 0.75 | 1.50 | 1.50× |
| SPY daily 2× target | 27.8% | 56.3% | 0.75 | 2.00 | 2.00× |
| SPY drawdown guard | 14.4% | 24.6% | 0.76 | 0.76 | 0.93× |
| Value ETF (IWD) | 11.9% | 38.5% | 0.54 | 0.90 | 1.00× |
| Growth ETF (IWF) | 21.0% | 32.7% | 0.82 | 1.12 | 1.00× |
| Growth / value rotation | 18.2% | 31.5% | 0.78 | 0.99 | 1.00× |
| Growth / value long–short spread | 2.4% | 14.2% | -0.02 | -0.01 | 1.00× |

## Where protection held up

The crisis and pandemic selloff start at the stated peak close. Calendar periods include the change from the preceding session close. The rebound starts after March 23, 2020. Each cell shows cumulative net return over its window. The 2007–09 crisis is training evidence. The 2015 sideways market is validation evidence. [Period definitions](protocol.json) · [Crisis results](results/train/regimes.csv) · [2015 results](results/validation/regimes.csv) · [Holdout results](results/test/regimes.csv)

| Holding or rule | 2007–09 crisis | 2015 | 2020 crash | 2020 rebound | 2022 | 2023–25 |
|---|---:|---:|---:|---:|---:|---:|
| Cash proxy | 2.3% | 0.1% | 0.1% | 0.1% | 2.0% | 15.8% |
| SPY | −55.2% | 1.2% | −33.7% | 69.8% | −18.2% | 85.5% |
| QQQ | −51.5% | 9.4% | −27.9% | 84.7% | −32.6% | 134.9% |
| TQQQ | Pre-inception | 17.2% | −69.8% | 410.4% | −79.1% | 533.8% |
| Equal weight | −10.4% | −2.3% | −11.0% | 27.7% | −11.3% | 70.6% |
| Multi-horizon trend | −0.9% | −1.1% | −13.4% | 25.9% | −7.2% | 60.8% |
| Inverse volatility | 3.6% | −2.0% | −5.4% | 13.4% | −11.4% | 51.0% |
| Monthly 200-day trend | −5.6% | −6.8% | −33.7% | 38.8% | −19.5% | 63.4% |
| Weekly 200-day trend | −8.9% | −10.4% | −14.8% | 24.7% | −6.7% | 57.6% |

## Leverage, capital use and tail losses

Daily 1.5× and 2× SPY targets added **5.65 and 10.66 percentage points of CAGR** relative to the 1× control. They added **12.47 and 22.63 points of maximum drawdown**, respectively, and both had a slightly lower Sharpe. The 2× account accumulated $90,154 in financing charges over its growing $100,000 starting portfolio. In the training period, 2× SPY earned 5.1% annualized with an 83.5% drawdown, while SPY earned 6.1% with a 55.2% drawdown. The holdout's incremental return depended on the market path. Raising the volatility-targeting cap from 1× to 1.5× reduced holdout CAGR by 0.26 points and deepened drawdown by 1.64 points. [Leverage differences](results/test/leverage.csv) · [Training results](results/train/metrics.csv)

TQQQ's average loss on its worst 5% of test sessions was 10.69%, compared with 3.59% for QQQ and 3.00% for SPY. Its worst single session lost 34.47%. From the first comparable executable close in February 2010 to December 2025 the modeled buy-and-hold accounts returned 41.7% annualized for TQQQ, 19.1% for QQQ and 14.3% for SPY. TQQQ did not exist in 2008. On raw first-to-last closes, mechanically tripling each QQQ daily return compounded at 48.6%, compared with 41.8% for actual TQQQ. Using QQQ as a proxy leaves differences due to its own fee, fund financing, tracking and implementation. Multiplying a multi-year QQQ return by three would miss the daily reset. [Matched history](results/tqqq_history/metrics.csv) · [Daily-reset series](results/tqqq_history/daily_reset_reference.csv.gz) · [ProShares daily objective](https://www.proshares.com/our-etfs/leveraged-and-inverse/tqqq)

Cash had zero modeled drawdown. Among the other portfolios, the long/short style spread had the smallest drawdown at 14.16% and returned 2.4%, below cash. The multi-horizon trend rule was close in drawdown and returned 11.6%. The RSI rule led the excess-CAGR-per-unit-of-average-gross measure at 0.265, partly because it averaged only 34% invested exposure. Its 55.3× annual turnover makes that ranking especially sensitive to costs. QQQ scored 0.197 on the same measure. Capital utilization, loss depth, and liquidity therefore change which rules deserve investigation. [Capital and trading metrics](results/test/metrics.csv)

The assumed 50% initial and 25% maintenance margin model recorded zero historical maintenance breaches or forced liquidations in the holdout. Under the simultaneous adverse shock defined in the protocol, losses at the most exposed observed close reached 44.7% for 2× SPY and 90.0% for TQQQ. A separate instant 50% rally in each held short cost the style spread up to 29.1%. These shocks exclude intraday paths and margin changes. A funded ETF can lose most of its value without creating an account-level margin call. [Stress and exposure fields](results/test/metrics.csv) · [Shock definitions](protocol.json)

## Validation, attribution and uncertainty

The expanding-window selector chose the monthly 150-session trend in all five validation years. Its continuous validation account returned 6.2% annualized versus 8.6% for SPY. Fitting once to the completed validation period favored monthly 200 over monthly 150 by about 0.01 Sharpe. In the holdout those two rules produced almost identical outcomes. The weekly 200-session rule's materially different outcome shows how much the decision day mattered during a fast selloff. Future studies can use new observations or other markets to distinguish a stable timing advantage from this particular calendar. [Annual choices](results/selection.json) · [Continuous walk-forward account](results/walk_forward/metrics.csv)

A post-hoc exposure check fitted each diversified strategy’s SPY beta using only 2014–18 daily returns. It invested that fraction in SPY, rebalanced monthly, and accrued Treasury carry on the rest. Equal weight beat its 22.81%-SPY control in holdout CAGR (12.52% versus 6.18%) but took materially more risk (17.03% versus 8.08% drawdown). The four-asset trend rule beat its 39.99%-SPY control in CAGR (11.58% versus 8.70%), with 14.40% versus 14.06% drawdown and 8.69% versus 7.70% volatility. The held-out betas drifted from their validation estimates. This exploratory check strengthens the case for testing the dynamic rule, while leaving its statistical status open. [Exposure-matched controls](supplement/results/exposure_controls.csv)

The paired bootstrap preserves same-day cross-strategy dependence and samples 20-session blocks, with 2,000 draws. For the four-asset trend rule, the 95% pointwise interval for annualized arithmetic excess return against SPY was −15.3% to +2.7%. For equal weight it was −14.0% to +3.9%. The smallest multiplicity-adjusted one-sided p-value was 0.079 for 2× SPY. These tests address excess mean returns. They do not establish a statistically superior Sharpe or guarantee drawdown protection. The historical holdout spans seven years and major events were already public when the study was designed. [Intervals and adjusted tests](results/test/uncertainty.csv)

Six-factor attribution assigns TQQQ a market beta of 3.26, versus 1.10 for QQQ, and a value loading of −1.02, consistent with magnified growth exposure. TQQQ's annualized arithmetic intercept was +6.24%, with a marginal 95% interval of −4.76% to +17.23%. Equal weight had a +4.66% intercept with a narrow positive lower bound of +0.03%, but the equity factors omit gold and Treasury duration. The spread strategy's negative intercept and the monthly trend rule's loss of equity exposure also argue against interpreting raw excess returns as timing skill. [Contribution estimates and HAC intervals](supplement/results/factor_attribution.csv) · [Factor definitions](research_notes.md)

The drawdown/return frontier includes cash, the four-asset trend rule, equal weight, weekly trend, selected equity exposures and the leveraged controls. A non-dominated point offers more growth only by accepting a different observed loss depth. Correlation adds information that the frontier leaves out. The style spread had a −0.02 daily correlation with SPY but a negative cash-relative Sharpe. The explicit 50/50 SPY-trend/inverse-volatility combination returned 8.7%, with a 20.0% drawdown and a 0.84 correlation with SPY. The simpler equal-weight control achieved a higher return with less drawdown in the same test. [Pareto frontiers](results/test/frontier.csv) · [Strategy correlations](results/test/correlation.csv)

## Unsuccessful experiments and implementation limits

| Candidate | What the experiment found | Implication |
|---|---|---|
| SPY / inverse ETF regime | −0.8% CAGR and a 44.9% drawdown. The monthly switch left the account exposed during the pandemic selloff and captured little of the rebound. | Deprioritize this particular rule. It carries directional and inverse daily-reset risk. |
| QQQ / SPY relative-value pair | −0.5% CAGR, 10.2× annual turnover and −2.7% CAGR at adverse costs. The inferred relationship supplied insufficient net convergence. | A new pair specification would need independent formation and forward evidence as well as borrow data. |
| Long/short style spread | 2.4% CAGR versus 2.8% cash, declining to 0.6% at adverse costs. | Low market correlation alone did not cover borrow, costs and opportunity cost. |
| Two-session RSI | 11.7% CAGR fell to 4.3% at adverse costs. The base-case account spent approximately $13,668 on trading and had a small loss during validation. | Obtain executable spread/auction data before testing a high-turnover variant. |
| Four-asset winner-take-all momentum | 7.6% CAGR, 30.6% drawdown and 8.7× annual turnover. | The diversified trend rule used less turnover and had a smaller loss depth. |
| QQQ with a conditional SPY short | 17.9% CAGR and 35.9% drawdown, versus QQQ's 22.5% and 35.1%. | The conditional short failed to improve the primary holdout trade-off. Prohibiting borrow substantially changed the payoff of all three short-using rules. |
| Standalone point-in-time quality, deterioration and stock-pair selection | The ETF panel supports investable growth/value exposures. It lacks a historical issuer universe with delistings, as-filed fundamentals and borrow histories. | Defer constituent-level claims until a dated, survivorship-aware panel can be built. |

The adverse scenario combines spread, slippage, commission, borrow, and financing changes. The zero-locate scenario suppresses the unavailable shorts while retaining eligible long legs, which changes directional exposure. Neither scenario estimates historical brokerage terms. [Adverse-cost results](results/test/cost_stress.csv) · [Zero-borrow results](results/test/no_borrow_available.csv) · [All modeled test executions](results/test/executions.csv.gz)

## Options and brokerage feasibility

Cboe's published protective-put index PPUT lost 11.8% between February 19 and March 23, 2020, versus 33.7% for SPY. In calendar 2022 PPUT lost 19.8% versus SPY's 18.2%. The covered-call index BXM lost 30.2% in the fast crash and 11.4% in 2022. On common holdout closes PPUT returned 14.1% annualized, with a 22.1% drawdown. Two interior publication dates were omitted from the common-close drawdown computation. The index levels embody provider rules and hypothetical execution. There are no reconstructed historical option orders here. [Cboe reference comparison](supplement/results/option_index_comparison.csv) · [Index construction and coverage](research_notes.md)

A separate theoretical exercise prices European cash-settled index puts and a debit spread, with contract multiplier, bid/ask assumptions, fees, five Greeks and terminal exercise. Under its explicit $500,000 exposure and 30% expiry decline, the unhedged loss is $150,000 and the protected loss is approximately $27,642, including the $2,642 put cost. Actual historical premiums, early assignment on American contracts and attainable size remain outside that calculation. [Scenario definitions and results](options_model/README.md)

Public Moomoo documentation identifies separate hosted MCP permissions for quotes, account reads and order writes, alongside the OpenD SDK. Long ETF strategies are the closest operational fit. Fractional closing-auction fills require verification. Borrowing, shorts, and multi-leg options depend on account eligibility, symbol permissions and quote entitlements. Current option-chain access excludes expired contracts. Paper-account fills could test interface behavior, while a historical performance claim would still require quotes and an execution model. The feasibility assessment used public documents only. [Broker capabilities and primary sources](research_notes.md)

## Evidence limits and owner-dependent work

- **Existing Equity performance.** The account ledger has a confirmed September 2026 NAV and no reconciled portfolio-return interval. The available execution records postdate the study. Comparing actual Equity with alternatives requires aligned beginning and ending NAVs plus reconciled external flows, holdings, charges, and income. The existing SPY/QQQM allocation and tactical policy cannot be backfilled faithfully from current holdings.
- **Options, borrowing, and actual account terms.** A genuine historical options strategy test requires permission to use an archive of expired chains, quotes, contract changes and settlements. Historical availability, recalls, spreads and financing are required for an executable short strategy claim. Account-specific Moomoo permissions or paper tests require owner authorization only if that later work is desired.
- **Generality.** The eight named funds survived the sample. The research asks how these instruments behaved. It cannot estimate performance across all funds an investor could have selected then. Prices and Treasury observations are a pinned modern vendor vintage. Revisions, auction capacity, taxes, intraday calls, real execution and individual cash interest can change the outcome. The 2026 partial calendar year was excluded.
- **Verification.** An independent program rebuilt the four primary sets of ledgers from fills, prices and carry, covering 85 accounts and 133,588 daily returns. A fresh Python 3.12 environment reproduced the core run from the same pinned inputs. Only round-off in SPY's regression intercept differed across two metric files. The isolated research tests included actual price and rate checks, causal signal tests, and margin, borrow and option payoff fixtures. The existing Equity test suite ran 2,255 tests. Its cross-device link test skipped because a second writable test volume was unavailable. All strategy execution records in this package are simulated. [Reproduction commands](README.md) · [Independent ledger audit](audit_ledgers.py) · [Frozen run identity](results/manifest.json)
