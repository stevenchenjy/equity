# Entry, exit and funded allocation

Waiting for a 2% pullback left roughly seven of ten opportunities in cash in both stock cohorts. Among the funding choices, the largest practical difference came from whether a small account could purchase its target shares. On the previously examined 2024–November 2026 markets, an account started with $1,000 in November 2021 had 67.3% invested on average under whole-share equal weighting and 98.4% with assumed thousandth-share availability. None of the entry or allocation alternatives established a positive incremental return after the registered comparisons. [Protocol](protocol.json) · [Matched entry results](results/entry_summary.csv) · [Funded account results](results/allocation_summary.csv)

## Matched entry and exit experiments

The original dated Dow rosters, distribution-yield rankings and residual-momentum rankings produced six opportunities per signal on each of 63 completed formation dates starting November 1, 2021. Every rule faced the same 378 name-windows per signal, including names that continued into the next formation. Windows close on the following formation's execution open. The last completed window ended November 3, 2026. The November 2, 2026 formation lacked a full subsequent window at the November 30 cutoff. The funded accounts below continued through November 30. The cohorts are reconstructed stock screens. Timestamped, company-specific Equity theses have a separate evidence base. [Original selection](../../phase_iii/stocks/selection.py) · [All simulated opportunities](results/opportunity_slots.csv.gz)

The table shows mean net return differences per stock opportunity, in percentage points against immediate next-open entry. The later slice contains 37 formation dates and 222 opportunities per signal. Both sides cost 5 basis points each. The immediate strategy averaged 1.88% per yield window and 1.19% per residual window. Cash earned lagged Treasury interest.

| Rule | Yield difference | Residual difference | Yield missed | Residual missed |
|---|---:|---:|---:|---:|
| Next close | −0.03 | −0.24 | 0% | 0% |
| Three additional sessions | +0.18 | +0.33 | 2.7% | 2.7% |
| Three staged purchases | −0.05 | 0.00 | 0% | 0% |
| Trend confirmation | −0.33 | −0.19 | 25.2% | 23.9% |
| 2% pullback | −1.31 | −0.98 | 69.4% | 71.2% |
| Volatility-sized entry | −0.19 | −0.21 | 0% | 0% |
| Valuation gate | −0.52 | −0.18 | 39.2% | 52.3% |
| Exit after ten sessions | −0.74 | −0.49 | 0% | 0% |
| Signal invalidation | 0.00 | −0.10 | 0% | 0% |
| Volatility stop | −0.13 | −0.26 | 0% | 0% |
| 8% trailing exit | −0.11 | −0.45 | 0% | 0% |
| Sell half at +8% | −0.18 | −0.14 | 0% | 0% |

For yield opportunities missed by the pullback rule, immediate entry returned an average 3.21 percentage points more than waiting in cash. For residual opportunities the equivalent difference was 2.64 points. Waiting selected different paths. The residual pullback entries that did occur lost an average 0.51% from their fill open to the same close. There is no route-level order-book or arrival-price evidence to disentangle market conditions and the execution venue. [Opportunity-level records](results/opportunity_slots.csv.gz)

The 5th–95th percentile raw overnight opening gaps for immediate entry ran from −1.22% to +1.32% for yield and −1.63% to +1.28% for residual. A close-triggered residual volatility stop fired in 39 of 222 cases. The following open averaged a further −0.41% from the trigger close. The yield thesis proxy never fired in this slice, while the residual proxy triggered 23 times. The study measures rank deterioration. Actual thesis invalidation would require dated company-specific claims and observable disconfirming events. [Gap and trigger results](results/entry_summary.csv)

All daily triggers use completed closes. A trend needs a close above its 50-session average. A pullback needs a close at least 2% below formation. Both expire after five eligible opens. Three equal budget tranches use the first, third and fifth open available within the opportunity window. Volatility sizing caps a 20% annual volatility target at full exposure. The valuation gate uses the original annual earnings yield from an eligible SEC filing, at or above that date's universe median. The thesis proxy checks whether the daily signal drops below its current Dow median. The stop distance is twice formation daily volatility times the square root of five. Volatility uses 63 prior-through-formation daily returns. Trailing and profit triggers observe total-return-adjusted closes, then sell at the following open. The next-close comparison retains the common exit open. Uninvested funds remain as cash throughout the same window.

Each simulated slot begins independently with one unit of wealth. Budgets convert into fractional total-return units at the previous close and fills respect the slot's cash ceiling. The target-funded portfolio experiment below addresses actual share denominations and settlement. Turnover in the slot study includes forced liquidation at the window boundary even when the name reappears. The net slot returns therefore measure entry/exit decisions on individual opportunities. [Experiment code](entry.py)

## Common-signal allocation

All 13 portfolios share the same prices, funding model, dated eligible universe and decision dates. Eleven methods allocate on the yield signal, and Treasury cash and SPY provide context. The hurdle variant can retain an eligible incumbent from ranks 7–12. The hedge adds a funded position in the inverse ETF SH. Targets are recomputed from historical information at each formation. The $25,000 whole-share account is the registered primary comparison. It has 1,274 full-period returns and 731 returns from January 2024 through November 30, 2026. This slice carries in each strategy's positions. The table uses 5 basis points each side. Largest position and invested shares are mean fractions of NAV. Annual traded notional includes buys and sells.

| Allocation | CAGR | Worst drawdown | Annual volatility | Invested | Largest position | Annual traded notional / NAV |
|---|---:|---:|---:|---:|---:|---:|
| Equal | 27.68% | −11.62% | 14.90% | 97.9% | 17.4% | 2.74 |
| Rank confidence proxy | 24.70% | −11.39% | 15.51% | 97.9% | 28.2% | 2.63 |
| Expected excess return | 26.79% | −14.37% | 16.69% | 97.6% | 36.2% | 6.40 |
| Inverse volatility | 27.74% | −11.72% | 14.54% | 97.9% | 22.2% | 3.58 |
| Minimum variance | 29.38% | −12.49% | 14.52% | 97.1% | 36.6% | 7.10 |
| Equal risk contributions | 27.39% | −12.04% | 14.40% | 97.8% | 23.1% | 3.84 |
| Quarter Kelly | 22.13% | −17.03% | 19.60% | 93.1% | 60.1% | 9.03 |
| Uncertainty-adjusted quarter Kelly | 15.04% | −10.21% | 8.94% | 28.0% | 25.4% | 2.98 |
| 20% cash reserve | 22.47% | −9.10% | 11.94% | 78.7% | 13.9% | 2.18 |
| Replacement hurdle | 24.41% | −10.79% | 14.42% | 98.3% | 17.3% | 1.48 |
| Conditional SH hedge | 25.55% | −8.31% | 13.93% | 97.8% | 17.9% | 3.24 |
| Treasury cash | 4.58% | 0.00% | 0.18% | 0% | 0% | 0.00 |
| SPY | 17.25% | −18.51% | 15.90% | 99.0% | 99.0% | 0.01 |

Minimum variance yielded 29.1% versus equal weighting's 20.1% in 2024, 17.6% versus 24.6% in 2025, and 39.1% versus 35.7% through November 2026. Raising costs to 20 basis points reduced their 2024–26 CAGRs to 28.07% and 27.03%, respectively. Conditional hedging reduced observed equity beta from 0.34 to 0.21. Its performance includes funding the hedge by selling stock and the actual daily-reset ETF path. The replacement hurdle lowered annual turnover from 2.74 to 1.48 times NAV while annualized return fell 3.27 percentage points. These choices produce materially different exposures, concentration and tax-sensitive turnover. [All periods and sensitivities](results/allocation_summary.csv) · [SH objective](https://www.proshares.com/our-etfs/leveraged-and-inverse/sh)

Equal-weight average invested share in the later window rose with initial scale.

| Initial account in November 2021 | Whole shares | Assumed thousandth shares |
|---|---:|---:|
| $1,000 | 67.3% | 98.4% |
| $5,000 | 94.1% | 98.6% |
| $25,000 | 97.9% | 98.7% |
| $100,000 | 98.6% | 98.7% |

### Sizing and funding conventions

- Rank-confidence weights decline linearly from six to one. The evidence provides an ordinal ranking without calibrated success probabilities. The expected-return variant allocates in proportion to the positive part of each 126-session daily excess mean, shrunk halfway toward the contemporaneous 30-stock average. If every forecast is nonpositive it holds cash.
- Inverse volatility uses trailing 63-session standard deviations. Minimum variance minimizes portfolio variance with positive weights or zero weights and unit total exposure. Equal risk contributions solve for equal values of each weight times its marginal variance. Both use contemporaneous covariances with 20% diagonal shrinkage. [Allocation implementation](allocations.py) · [Markowitz](https://onlinelibrary.wiley.com/doi/abs/10.1111/j.1540-6261.1952.tb01525.x)
- The quadratic quarter-Kelly simulation uses estimated daily excess means and four times the covariance penalty of the full quadratic Kelly approximation, with long-only weights and at most 100% investment. Its uncertainty variant deducts one sample standard error from each shrunk mean using each stock's trailing 126-day volatility. The haircut represents one explicit sensitivity assumption. Serial dependence, joint estimation uncertainty and downside outside this sample can change it. [Kelly formulation and approximation](https://web.stanford.edu/~boyd/papers/kelly.html)
- The hurdle compares a new top-six name's estimated 21-day return advantage with a 10 basis point round-trip hurdle before evicting a still-eligible incumbent. The hurdle stays fixed under the 20 basis point cost stress. The hedge uses 75% stock and 25% observed SH only after SPY closes below its 200-session average at formation. The 20% reserve is fixed, with remaining capacity equally allocated.
- Decision-close NAV and contemporaneous share prices determine units. The earliest simulated fill is the next session's close. Whole or thousandth shares are rounded down. A $10 minimum applies to purchases and partial reductions, while full closures can liquidate smaller balances. Purchases spend settled cash and reserve their full consideration immediately. Sales create receivables. Unfilled units may retry for up to three sessions after the initial execution, subject to a newer instruction. Gap-related affordability cuts use proportional funding with deterministic unit rounding. This models a cash-capped fill using the observed execution price. An actual closing-auction instruction would need a price buffer or could be rejected. Fractional eligibility depends on the broker and instrument. Dollar spreads, commissions and slippage are represented by the aggregate 5/20 basis point one-sided scenarios. Actual auction fills, taxes, spread distributions and execution priority would need brokerage records.
- Sale settlement uses T+2 before May 28, 2024 and T+1 from that date. The model counts observed trading sessions excluding US federal holidays and includes focused checks for the transition and the October banking holiday. Only settled cash earns interest, using the three-month Treasury observation lagged seven calendar days and actual days/365. Accounts with a different cash sweep will earn a different amount. [SEC settlement transition](https://www.sec.gov/exams/educationhelpguidesfaqs/t1-faq) · [Federal Reserve H.15](https://www.federalreserve.gov/releases/h15/)
- Vendor split-normalized closes are translated into then-current share denominations using subsequent action ratios solely for unit conversion. Ordinary share splits alter the unit count. Reverse-split fractions below the allowed unit are monetized. Nonordinary IBM, MMM, HON and MRK distribution adjustments preserve parent shares and book the signed vendor-equivalent adjustment at the event close. This is an economic proxy for child holdings and special actions. Dividend entitlement enters NAV on the ex-date. The model delays spendability for a fixed 45 calendar days in the absence of dated payment records. Walgreens dividends are inferred from changes in the archived adjustment factor above two cents per share. These conventions limit precision of cash deployment, particularly for the smallest account. [Share and distribution bridge](market.py) · [Dated primary fills](results/allocation_trades_primary.csv.gz)
- Cash remains in the account throughout testing. Ending NAV marks open positions at the last close. Trade turnover divides each day's traded notional by prior NAV and annualizes. Drawdown includes the interval-opening NAV. HHI sums squared stock and hedge fractions of NAV. The primary daily file also provides interest, corporate-action entitlements, receivables, estimated cost and expired target dollars. The rounding field sums fractional target dollars rounded away at each formation and must not be interpreted as a cumulative trading loss. [Funded daily ledger](results/allocation_daily_primary.csv.gz)

## Uncertainty and reproduction

Chronologically later checks use annual 2024, 2025 and partial 2026 observations and a combined later window. Inputs had already appeared in earlier phases. The research generated no independent investment track record. The bootstrap samples matched formation dates in three-date circular blocks and funded returns in 20-session blocks. It uses 2,000 seeded replications, a two-sided centered null test and within-family Holm correction across 24 entry contrasts or ten allocation contrasts. Confidence intervals are marginal percentile intervals. Period slices are reported separately. These short samples and the previously studied signal limit power. In the later check the smallest adjusted p-values were 0.072 for entry/exit and 0.085 for allocation. Over the full span they were 0.192 and 0.550. A useful next application is to record a decision's intended clock, foregone alternatives, uncertainty and purchase feasibility before the outcome. The evidence does not justify selecting a new strategy or an automatic exit. [Entry inference](results/entry_inference.csv) · [Allocation inference](results/allocation_inference.csv)

From the repository root, the following commands use the committed data. An optional `inputs.py --fetch` refetches public opens and changes the capture timestamp. The archive covers 68,480 symbol-sessions across 44 symbols. Every opening bar had a contemporaneous close agreeing with the original close within 0.000001 basis point. Independent venues and auction-level volume remain outside the archive. [Sources and hashes](data/manifest.json) · [Open-price checks](data/open_checks.csv)

```sh
cd experiments/phase_v/construction
python3 inputs.py
python3 entry.py
python3 funded.py
python3 -m unittest -q test_construction
```

The complete run contains 13 entry/exit rules per signal at each of two cost levels and 208 funded histories across all 13 allocations, four account sizes, two unit settings and two cost levels. Formation targets, primary integer trades and daily cash balances allow the comparison to be audited without a brokerage connection. [Dated weights](results/allocation_targets.csv.gz) · [All funded returns](results/allocation_returns.csv.gz) · [Tests](test_construction.py)
