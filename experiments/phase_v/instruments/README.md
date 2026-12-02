# What does the implementation add to the same idea?

The answer depends on the exposure being sought, its holding period and the distribution of possible outcomes. Phase IV supplied 468 opening-delta cases and 160 stressed-loss cases for four account sizes. Phase V pairs each with cash invested over the same path and computes conditional cash hurdles. The results describe theoretical terminal payoffs and operating constraints. Historical option quotes, realistic early exercise and signal-conditioned scenario probabilities are unavailable. [Frozen comparison](protocol.json) · [Path results](results/path_comparisons.csv) · [Conditional payoffs and opening requirements](results/cash_hurdles.csv)

### A $25,000 hypothetical account

The account runs March 3–April 4, 2025, a 32-calendar-day span. The options have 30 calendar days from entry to April 3 expiry. The synthetic underlying starts at $100, volatility at 25% and rates at 4%. The underlying finishes 20% above or below its initial level in the two-state example. The account earns **0.35%** in cash over the simulated interval. The table gives percentage points earned above cash. A call can have positive expected value in the equal-weight two-tail scenario while losing money in a flat market because both tails are large relative to its premium. No historical estimate supports those scenario weights.

| Structure | Flat excess | Average excess if both tails have 50% probability | Probability of the up path at cash break-even | First tested capital within 10 points of signed opening delta |
|---|---:|---:|---:|---:|
| Ordinary shares or unleveraged underlying ETF | −0.31 | −0.31 | Above 51.0% favors the long | $1,000, with fractions |
| Daily-reset 3× long fund | −0.10 | −0.10 | Above 50.3% | $1,000, with fractions |
| Margin-permitted underlying at the same 77.9% exposure | −0.31 | −0.31 | Above 51.0% | $1,000 in the model, fully funded |
| Direct short | −0.06 | −0.06 | Below 49.4% | $5,000, subject to locate |
| Daily-reset inverse 3× fund | −0.03 | −0.03 | Below 49.7% | $1,000, with fractions |
| Long call | −3.71 | +8.29 | Above 15.5% | $100,000 |
| Long put | −1.10 | +2.90 | Below 86.2% | $25,000 |
| 100/110 call debit spread | −4.48 | +3.53 | Above 28.0% | $25,000 |
| 100/90 put debit spread | −1.05 | +0.95 | Below 73.7% | $25,000 |
| Underlying plus protective put | −0.52 | +3.48 | Above 35.5% | $25,000 |
| No trade, interest-bearing simulated cash | 0.00 | 0.00 | Matches itself in every case | All four sizes |

The hurdle solves for the up-state probability at which excess expected terminal wealth equals zero. The bearish target is −25.96% and the bullish target +77.89%, so cross-direction returns cannot rank competing long implementations. Rounding makes some option deltas materially smaller than the target even at $25,000. At $1,000 and $5,000 all five option packages rounded to zero. Account minimums above describe only the tested prices, date, tolerances and four sizes. Path probabilities, cash interest and available leverage are hypothetical. The machine results include 25% and 75% up-path sensitivity, flat and stressed cases, and the separate 5%-loss sizing basis. Where the loss-matched experiment only priced the adverse 20% direction, its two-state return is left empty. [Results and opening deltas](results/cash_hurdles.csv) · [Original ledger and costs](../../phase_iv/execution/README.md)

### Suitability for the opportunity

| Intended exposure | Cash, loss and implementation constraints |
|---|---|
| Single-company upside or diversified index upside | A fully funded share or ordinary ETF commits price × quantity plus spread/fees. Maximum invested-position loss is the purchase price. Market exposure can be bought through an unleveraged index ETF. Individual-company alpha requires that company or a defined replicating basket. An index ETF can leave a large security-specific basis difference. |
| Levered long beta or inverse index hedge | Daily-reset funds economize on initial cash and limit a fully paid holding's loss to principal. Reset compounding, fund expenses, tracking, slippage, liquidity and leverage policy matter. In the simulated whipsaw, the synthetic 3× account lost 11.71% while the ordinary account gained 0.04%. Synthetic paths omit internal fund financing/expenses. Verify available fund, premium to NAV and tradable depth. [SEC investor bulletin](https://www.investor.gov/introduction-investing/general-resources/news-alerts/alerts-bulletins/investor-alerts/sec) |
| Financed long or direct short | Leverage consumes margin headroom and incurs funding on debit balances. A 1.95× long lost 97.69% on a 50% gap. A larger loss can exceed account equity. A direct short requires margin, an actual locate, borrow fee, dividend payments and recall/closeout capacity. Its price-loss exposure is unbounded. Signed short proceeds do not equal available buying power. [Margin and short-sale assumptions](../../phase_iv/execution/README.md) |
| Options expressing direction, timing or tail protection | A long call or put costs premium, bid-ask and fees. Its maximum contractual loss is premium plus costs. Before expiry, delta changes with price, volatility and time. A debit vertical caps both its expiry upside and its loss under paired exercise/settlement; early assignment, pin risk and exercise funding can change actual exposures. A covered protective put floors expiration proceeds for its matched shares while the put is effective. Expiry, basis, lots, legs, assignment handling and tradable spreads matter. [OCC risk disclosure](https://www.theocc.com/company-information/documents-and-archives/options-disclosure-document) |
| Hedge or retain cash | Size an index hedge against the measured portfolio exposure, leaving single-name, sector, correlation and basis risk explicit. The Phase IV two-asset basket assumes a 35% response to the index shock. Hedge effectiveness in a future portfolio needs actual positions and covariance. Cash gives up rallies but avoids implementation drag and tail loss on new exposure. Match the benchmark cash yield, horizon and settlement clock. [Portfolio stress ledger](../../phase_iv/execution/results/scenarios.csv) |

At $100,000 the ordinary long committed $77,936, the 3× vehicle $25,979, 14 calls $4,314 and 18 call spreads $5,018. The protective package committed $80,249 and lost 8.17% in the 50% gap scenario versus 38.91% for ordinary stock. The thinner book lost 35 of 52 attempted method/size cases to available depth, with three fills, ten zero-size and four cash controls. Neither listed contracts nor a broker's documented API imply an account can execute the package. A comparison would need same-time quotes, expiries and strikes, borrow/house margin, fractional eligibility, spread limits, exercise treatment and consent for that jurisdiction/account. [Public broker capability matrix](../../phase_iv/execution/moomoo_matrix.csv)

For the prior observed Nasdaq rule, an unleveraged long-only QQQ/cash implementation returned 6.55% in Jan–Nov 2026, the original fund implementation 11.46%, and signed weekly-reset QQQ 12.45% under its financing/borrow assumptions. These are three implementations of one retrospective exposure signal. The cash framework identifies when evidence about direction, magnitude or timing would actually change the choice; it supplies no new alpha or advanced-instrument authorization. [Historical implementation comparison](../../phase_iv/execution/results/observed_implementations.csv)

