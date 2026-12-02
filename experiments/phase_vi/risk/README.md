# Exposure, drawdown and financing in the research accounts

**Every registered drawdown threshold was exceeded** by its adaptive policy in the historical QQQ/TQQQ replay. Reducing exposure lowered maximum drawdown and compound growth on this previously examined market path. For the 1.00× / 20% profile, maximum drawdown fell from 35.1% to 25.4% and CAGR from 17.9% to 13.0%. At 3.00× / 50%, the corresponding declines were 81.7% and 60.7%. The evidence supports measuring potential losses and testing settlement and liquidation behavior. It does not determine the owner's leverage or loss tolerance. [Frozen protocol](protocol.json) · [Daily funded paths](results/profile_daily.csv.gz) · [Replay summaries](results/profile_replay.csv)

## Registered comparisons

| Effective exposure ceiling | Drawdown evaluation threshold | Fixed CAGR | Adaptive CAGR | Fixed maximum drawdown | Adaptive maximum drawdown | Fixed / adaptive sessions from worst peak to recovery |
|---:|---:|---:|---:|---:|---:|---:|
| 1.00× | 10% | 17.9% | 10.9% | 35.1% | 20.1% | 494 / 136 |
| 1.00× | 15% | 17.9% | 12.2% | 35.1% | 24.3% | 494 / 211 |
| 1.00× | 20% | 17.9% | 13.0% | 35.1% | 25.4% | 494 / 217 |
| 1.25× | 25% | 20.8% | 15.0% | 43.3% | 31.0% | 542 / 224 |
| 1.50× | 30% | 23.7% | 16.6% | 50.7% | 36.0% | 552 / 225 |
| 2.00× | 40% | 28.7% | 19.0% | 63.5% | 45.8% | 630 / 645 |
| 3.00× | 50% | 36.0% | 23.4% | 81.7% | 60.7% | 763 / 340 |

Seven combinations cover the requested ceilings and thresholds. The identical three 1.00× controls are shown alongside their distinct adaptive thresholds. Each $100,000 account starts in cash. The first session of each month sets the desired exposure using information through that close. Execution at the following close deducts 5 basis points of traded notional. The funded normalized-dollar reset solves for post-cost NAV to avoid spending more cash than is available. Cash accrues the archived seven-day-lagged Treasury rate over actual calendar days. QQQ and actual TQQQ adjusted close histories incorporate distributions and realized fund behavior. Up to 1×, the account holds QQQ and cash. Above 1×, fully paid QQQ and TQQQ holdings blend to the desired effective daily Nasdaq exposure. This replay uses fractional normalized fund units. The separate equity ledger below handles exchange units and cash settlement. [Replay implementation](profiles.py)

Adaptive sizing multiplies the ceiling by the smallest of 1, 15% divided by the trailing 63-session annualized SPY volatility, and the drawdown scale. The latter falls to 75%, 50% and 25% when losses reach half, three-quarters and all of the evaluation threshold. The multiplier can decrease exposure regardless of an opportunity's evidence score. A closing exposure above its ceiling schedules a trim for a later eligible close. Price movements can cross the ceiling before that trim. The maximum pre-fill exposure in the fixed 2× account was 2.066×. For the 2× profile the adaptive account took 645 sessions to regain its worst peak, 15 sessions longer than the fixed control. Each portfolio has 4,000 funded return intervals from January 2011 through November 2026. These engineering comparisons were registered before this replay of known markets. The frozen Nasdaq rotation follows its own rule, ledger and schedule. [Historical inputs](../../phase_ii/DATA.md) · [Frozen Nasdaq registration](../../phase_iii/forward/specification.json)

## How capital is allocated

| Exploratory shadow | Funded engine budgets, before risk reduction | Cash target floor | Economic ceiling / drawdown threshold |
|---|---|---:|---:|
| C, unleveraged | A core 60%, B company-specific 20%, C tactical 15% | 5% | 1× / 20% |
| D, advanced-instrument evaluation | A core 55%, B company-specific 20%, C tactical 15%, D hedges 5% | 5% | 1.5× / 30% |
| E, tactical | C tactical 70%, D hedges 20% | 10% | 1.25× / 25% |

The callable daily policy takes eligible source-bound opportunities, current shadow NAV, peak-to-date loss and trailing SPY volatility. It divides each engine budget among its eligible instruments, caps an active company allocation at the original authorized hypothetical quantity converted to a NAV fraction, and leaves unused sleeves in cash. Repeated candidates for the same engine and security defer for reconciliation. The gross ceiling counts absolute signed fund multiples before offsetting hedges. The defaults permit fully paid longs. D and E can buy a verified leveraged or inverse fund. Unverified terms, missing risk inputs, or an unfunded derivative/short representation produce an explicit disposition. A deferred risk decision suppresses target-based order generation. The D shadow can use one-third as much TQQQ capital to match the tactical QQQ sleeve’s initial delta. Additional instrument and source limits can leave more cash than the budget-stage reserve. The simulator separately enforces settled cash, order eligibility, product step sizes and costs. [Allocation functions](allocation.py) · [Multi-asset risk functions](analytics.py)

Six sizing methods face the same three modeled opportunities. A 95%-funded equal-weight control puts 31.7% in each asset. Weighting by estimated return after uncertainty and round-trip costs assigns 81.4% to the broad core, 13.6% to the company case, and zero to the defensive asset. Equal risk contribution assigns 23.5%, 12.3%, and 59.3%, respectively. These numbers are responses to the specified hypothetical volatilities and correlations. They establish no return advantage. A replacement must cover the incumbent's expected return, the uncertainty deduction, the cost and a modeled change in variance over the same horizon. The comparison can retain the incumbent or defer for inadequate liquidity. [All six sizing controls](results/sizing_fixture.csv) · [Replacement examples](results/replacement_fixture.csv) · [Thirteen prior funded controls](results/inherited_sizing_controls.csv) · [Original economic comparisons and multiple-test correction](../../phase_v/construction/README.md)

## Unified portfolio measurements

Simulator accounting supplies NAV, economic versus settled cash, spendable cash, buying power, asset and liability marks, initial and maintenance requirements, realized and unrealized P&L, option liabilities, fees, spread costs and financing. The risk layer calculates signed delta exposure by underlying, funded market-value concentration, sector exposure and option-only delta, gamma, vega and theta by underlying. Vega expresses dollars per one volatility point and theta dollars per calendar day. The funding estimate separates financing on cash net of short collateral from annual borrow charges on short marked notional. An index without a constituent-sector breakdown retains its supplied broad or unclassified category. A known flat delta can still have nonlinear exposure.

Current beta, covariance contribution, annualized volatility and daily 95% historical VaR/expected shortfall use 63–252 complete, synchronized, dated return observations. A missing required underlying return leaves the estimate unavailable. The timestamp-aware cutoff excludes a closing bar before that session closes, including early closes. Position-based beta uses signed underlying delta. The NAV-based measurement uses actual funded account returns. Point-in-time deltas omit option convexity and changing fund exposures over a multi-day move. On November 30, the fixed 3× account had a current delta beta of **4.41 versus SPY** and realized trailing beta of **4.31**. Its realized one-session expected shortfall was approximately **9.8%**. The separate scenario ledger revalues full option payoffs. [Trailing risk snapshots for all profiles](results/risk_at_last_close.csv) · [Funded option and margin accounting](../execution/simulator.py)

## Conditional capital impairment

Two thousand one-year paths per policy resample the realized net returns in circular 21-session blocks with seed 20261202. In the 3× / 50% profile, **27.2%** of fixed paths and **15.0%** of adaptive paths crossed a 50% peak-to-trough drawdown. The simulation standard errors are 1.0 and 0.8 percentage points. Dropping below half the **initial** capital occurred in **12.45%** and **6.90%**. The two impairment criteria differ because a drawdown can follow an intervening gain. Mean terminal losses in the worst 5% of the simulated paths were 60.4% and 53.5%. These estimates reuse the selected historical period and policy return sequences. The simulation does not reconstruct decisions under counterfactual signals, model structural changes or estimate real-world frequencies of insolvency. The simulation standard errors omit model and parameter uncertainty. [All thresholds and capital-impairment results](results/conditional_impairment.csv)

## What happened in the common stress book?

Actual simulated fills funded a $100,000 synthetic book of broad equity, technology, semiconductors, a single name, a daily-reset fund, a direct short, a protective put and a debit put spread. The fully specified marks, contract terms, collateral and sequences allow direct reconciliation. From the funded opening mark, a common 20% decline in the equity underlyings cost **14.40%**. The technology/semiconductor shock cost **12.17%**, a single-name halving cost **3.76%**, and a correlated selloff with a 20-point IV jump cost **18.99%**. An isolated 20-point IV jump added **0.30%**. Holding volatilities and exposures fixed while increasing the hypothetical common correlation from 0.25 to 0.85 raised annualized linear volatility from **14.95% to 18.39%**. The case probabilities are unspecified. [Marked book and cash records](results/stress_book.csv) · [Economic exposures](results/stress_economic_exposures.csv) · [Correlation change](results/correlation_stress.csv)

- A separate financed book held 1.8× broad exposure. A 50% gap cut its funded NAV by **90.14%** and triggered a maintenance call. At the next eligible close it finished **90.22%** below the opening mark. With ten units of depth and spreads widened tenfold, liquidation remained incomplete at the next close. A house requirement increase from 50%/30% initial/maintenance to 80%/70% also triggered a call while the mark stayed flat.
- A stand-alone short worth 110% of initial equity faced a 100% price rise. Marked NAV turned negative and remained **−$10,262** after forced covering. The residual liability survives liquidation. The 10%-of-capital short in the diversified book produced a **9.71%** portfolio loss under the squeeze/IV shock.
- Raising both debit and borrow rates by 500 basis points on the mixed financed/short account cost approximately **$288** in additional financing and stock loan over the following 30 days. The final amount depends on the actual debit and borrow notional.
- A modeled early assignment of the short $90 put delivered 100 shares and imposed the strike payment. With the broad underlying at $85 at expiry, the two long puts delivered sales of 200 shares and the short put purchased 100. The funding ledger records settlement and cash. Assignment is an explicit stress input. The interim option model uses European values; the study has no empirical early-exercise probability or historical option execution evidence. [Unit and event audit](results/stress_positions.csv) · [Exercise, assignment and liquidation events](results/stress_events.csv)

## Capital efficiency at seven hypothetical sizes

Each of 28 accounts used the frozen Phase V opportunity sequence and settlement-aware equity ledger. Whole shares and 0.001-unit shares each faced the same six selected stocks, 5 basis points per side and one of two signal reserves, 0% or 5%. The figures below use the 5% reserve. Average deployed equity can differ from its target because of market movements, cash settlement, dividends receivable, prices and rounding. [All 28 funded accounts](results/capital_funded.csv) · [Original denomination and settlement model](../../phase_v/construction/ledger.py)

| Opening capital | Average deployment, whole shares | Average deployment, thousandth shares |
|---:|---:|---:|
| $1,000 | 68.6% | 94.4% |
| $2,500 | 83.4% | 94.5% |
| $5,000 | 89.4% | 94.5% |
| $10,000 | 91.9% | 94.5% |
| $25,000 | 93.5% | 94.5% |
| $50,000 | 94.0% | 94.5% |
| $100,000 | 94.3% | 94.5% |

At $1,000, whole shares funded an average 5.26 names and thousandth shares funded six. Estimated annual direct costs at that size were approximately 0.07% and 0.10% of NAV. Greater utilization can increase traded dollars. The table's 1,274 sessions span November 2, 2021–November 30, 2026. The dollar minimum to fund a stock varies with its exchange share price.

A separate $100-spot fixture allocates at most 20% of capital to one opportunity and reserves 5% at account level. It uses the same **cash or initial-collateral** budget across implementations. Signed deltas can therefore differ materially. Modeled first fits on the seven-size grid were $1,000 for a whole ordinary, leveraged or inverse fund share; $2,500 for a financed share, located short or a $200 debit vertical plus costs; $5,000 for a $500 put plus costs; and $100,000 for a 100-share protective package costing about $10,512 with entry costs. The protective package exceeds a $10,000 sleeve on a $50,000 account. Thousandth shares at the synthetic spot have a minimum outlay of about $0.11. The $2,000 minimum margin equity, minimum commissions, contract sizes, fractional units and assumed quoted depth are scenario inputs. The table identifies the cash used, collateral, fee burden, effective delta and required permission for each implementation. [All 63 capital/instrument combinations](results/capital_instruments.csv) · [Instrument comparisons on matched underlying exposure](../execution/config.json)

## Reproduction

Run from the repository root with the Phase V scientific Python environment. The three drivers use checked-in market data, registered policies and local simulation. The verification command repeats all three drivers in a temporary directory and checks each output byte-for-byte.

~~~sh
python3 experiments/phase_vi/risk/profiles.py
python3 experiments/phase_vi/risk/funding.py
python3 experiments/phase_vi/risk/stress.py
python3 experiments/phase_vi/risk/verify.py
python3 -m pytest -q experiments/phase_vi/risk/test_risk_vi.py
~~~

The protocol was committed at 42b68700 before the simulations. All capital, leverage and drawdown values are exploratory engineering settings. Owner approval, real account terms, permissions, borrow, live option chains and executable depth would be needed for any capital deployment. [Artifact and input checksums](replay.json)
