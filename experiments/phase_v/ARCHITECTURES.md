# Six choices for a future Equity system

The owner can decide the purpose of the portfolio before choosing its instruments. The existing research supports different ways to organize that decision. It does not identify a winning mandate. Each alternative below can use the same immutable research record, explicit no-action option and separately reconciled account ledger. All capital examples refer to hypothetical accounts.

### 1. Passive core with an active company sleeve

**Purpose and evidence.** Provide market participation and make each company decision answerable to a passive alternative. Phase I's diversified allocation reduced losses and earned less than SPY on the historical holdout. US and Japanese distribution-yield cohorts had raw advantages, while the factor-adjusted intervals included zero. A passive benchmark also resolves what cash and selective concentration cost. [Diversification study](../multi_strategy/REPORT.md) · [Independent yield study](../phase_iv/yield_study/README.md)

**Implementation choice.** Existing core and reviewed-company adapters already track shares, cash and allocation constraints. A future design would expose sector overlap, net incremental company return, and a documented comparison with buying more core or retaining cash. Implementation complexity is lowest for cash equities/ETFs. Whole shares constrain small accounts; assumed fractional access increased average deployment substantially in the $1,000 simulation. Broker support, liquidity and any chosen sleeve size need confirmation. **Gate:** establish a benchmark, capital base, acceptable tracking error and a forward record of the discretionary sleeve. [Funded portfolios](construction/README.md)

### 2. Fundamental selection with systematic entry and exit

**Purpose and evidence.** Keep the analyst responsible for business quality, valuation and invalidation. Use explicit entry deadlines and a common market-data clock to measure implementation costs. None of the 24 later-window entry/exit comparisons cleared the family threshold. Waiting for a pullback systematically changed which opportunities filled. A rank drop is only a proxy for an issuer-specific thesis failure. [Execution study](construction/README.md)

**Implementation choice.** Add a prospective intended entry, alternative execution time, maximum acceptable spread, investment horizon and separately recorded reason to close. Tie the actual fill to the original recommendation version. Cash-stock execution has moderate operational complexity; staged whole-share positions require enough capital for each tranche. Actual spread, auction eligibility and venue matter. **Gate:** validate timing on the *same* future admitted ideas, including missed trades and expired instructions, with fees and timely marks. Ordinary unexecuted recommendations can already be evaluated.

### 3. Multiple horizons with one opportunity register

**Purpose and evidence.** A strength of this design is choosing the right outcome. A quarterly filing can confirm a margin view even when the stock falls. The original 10-Q forecast and 60-session return forecast both failed their registered improvement tests. Intraday sleeves are especially sensitive to costs and large portions of a quarter's results can be public before the filing. [Corporate outcomes and horizon comparison](hybrid/README.md)

**Implementation choice.** Store separate thesis/question, first-public-information timestamp, economic exposure, expected horizon and falsifier. Group correlated ideas about the same issuer before sizing. One cash account can support multiple research labels; layering several mandates on the same shares creates funding and attribution ambiguity. Overlapping horizons, catalyst timestamps and unfilled decisions make the evaluation moderately complex. Broker compatibility depends on actual position and order granularity. **Gate:** enough independent forecast dates and first-public, attributable outcomes in each chosen horizon, with one binding capital decision per economic position.

### 4. Tactical Nasdaq exposure and a defensive allocation

**Purpose and evidence.** Make exposure or loss control explicit. The frozen weekly Nasdaq rule earned 11.46% in the 2026 retrospective interval; removing its best five days produced a loss. From 2012 its annualized return trailed a prior-year-volatility-matched QQQ control. Phase IV traced its 2026 gain to market exposure, timing and cash carry, with drag from daily-reset products. [Attribution and annual controls](../phase_iv/rotation/README.md)

**Implementation choice.** An exposure target, cash return, rebalancing calendar, gap limits and turnover ledger would be needed. Long-only cash/ETF exposure has moderate operating demands; inverse or leveraged products add reset effects, permissions and different path losses. Small accounts need sufficiently divisible positions. **Gate:** preserve the frozen 20/60/126-session record and evaluate the registered controls, delays, dependence on exceptional days and risk matched to the owner's mandate. This program registered one trading rule for shadow evaluation. [Independent operating receipt](evidence/nasdaq_status.json)

### 5. Portfolio of competing strategies

**Purpose and evidence.** Diversification and cash can change drawdown without establishing alpha. In the funded $25,000 whole-share experiment, a conditional hedge reduced the later-period drawdown from 11.62% to 8.31% and also lowered return. Minimum variance increased historical CAGR, traded more and concentrated more capital in its biggest position. Kelly estimates changed sharply after allowing for estimation error. [Capital allocation research](construction/README.md)

**Implementation choice.** Introduce a shared settled-cash ledger, net underlying exposures across sleeves, a covariance estimate with vintage, risk contributions, and rules for reallocating scarce capital. Tax lots, indivisible positions and correlated signals increase complexity. A consolidated household version requires synchronized account values and actual transfer legs at both brokers. **Gate:** establish multiple independently justified sources of return or an explicit diversification objective, then test combined net outcomes on later data against a simple reference that uses the same risk budget.

### 6. Instrument selection after signal validation

**Purpose and evidence.** Match the payoff to the requirement, such as limiting the dollar loss over an event or preserving cash for other opportunities. The strongest case in this program is a measurable difference in exposure, tail loss and cash use; historical executable option alpha remains unknown. At $1,000 and $5,000 none of five tested option packages fit the exposure budget. [Installed-cost and cash comparison](instruments/README.md)

**Implementation choice.** Specify direction, magnitude, horizon and probability before comparing ordinary stock, an appropriate ETF, an option package, hedging and cash. Separate margin calls, stock loan, bid/ask and depth, contract multipliers, early assignment, expiry funding and settlement from terminal modeled payoff. This has the highest operational complexity. Documented broker APIs do not establish permissions, historical two-sided depth, affordable contracts or an actual locate. **Gate:** first validate the underlying signal or an owner-specified hedging need, then obtain eligible account terms and timestamped executable evidence for the proposed structure. [Public broker capability review](../phase_iv/execution/moomoo_matrix.csv)

