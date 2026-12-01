# Historical simulator

`simulate(prices, targets, rates, config)` returns `(daily, executions, closed_trades)`. The function has no network, account, file-writing, or broker dependency. Experiments pass in their complete daily session calendar. Prices, targets, and rates use a sorted, unique, timezone-naive `DatetimeIndex`. All dollar values share one base currency. Each row of `targets` contains instrument weights observed at the end of that session. An omitted or entirely missing row means hold. A zero vector requests exit. A partially missing vector fails validation.

## Execution clock

1. The simulation starts in cash at the close of its first session. This row is the anchor. It earns zero return and can generate a decision for the next session. A benchmark buying at the first executable close pays the same entry costs as an active portfolio.
2. At each close, the engine marks existing units, accrues carry over actual calendar days since the previous close using ACT/365, and fills orders submitted after the previous close. Any new signal then sees the updated account. A movement into the execution close belongs to the position carried overnight. The new position first participates in the subsequent close-to-close interval.
3. For each desired weight the engine budgets a signed market value using signal-date NAV and closing marks. Reductions fix the quantity of units to cancel. Increases fix a dollar budget. Reversals close the old units and budget the new opposite-side leg. Fractional units settle at the next available session's closing mark. This models a fund-level dollar allocation with closing-auction execution. A brokerage offering only whole shares, earlier order deadlines, or unit-only close orders would have different fills. Weights can drift from the requested targets during the execution gap. A daily leverage rule consequently approximates a fixed exposure multiple.
4. The engine scales over-limit signal weights proportionally, using the smaller of `max_gross` and the reciprocal of `initial_margin`. On execution it applies reductions and clips all additions pro rata to fit the receiving account’s gross limit after modeled costs. A target with gross weight at most one incurs no intentional margin debt to finance its entry. Existing overweight holdings can drift until a new signal or maintenance event. `order_scaled` records affected execution days, including full-investment entries with a small reduction to cover fees.
5. With positive execution friction, buys receive `mark × (1 + half_spread + slippage)` and sells receive the corresponding discount. The cash ledger books mark notional, spread, slippage and commission exactly once. The rate inputs are in basis points of mark notional per side. Reversals can appear as one execution that closes one direction and opens another. An execution represents a research fill. No exchange quote, size priority, broker receipt, or guaranteed auction fill is available. Terminal positions remain marked to market and incur no hypothetical exit cost.

The simulator works in fractional adjusted total-return units. The data must already incorporate splits and reinvested distributions. Holding a positive unit captures the asset's total-return change. A negative unit owes its dividend equivalent through the total-return change. These units cannot reconstruct raw share counts, cash dividend pay-date balances, taxes or dividend-reinvestment delays. A real leveraged or inverse ETF enters through its observed adjusted prices, which already contain its daily reset path, internal fees, distributions and tracking differences. The engine does not multiply the underlying index's cumulative return to create longer fund histories.

## Carry, borrow, margin, and short availability

The rate supplied for date `t` must already be knowable at the start of the interval ending on `t`. The engine never backfills an interval rate. Free cash equals prior cash less the prior absolute market value of shorts held as restricted collateral. Positive free cash earns the supplied annual rate. A deficit pays the annual rate plus the modeled financing spread, floored at zero. Restricted short collateral earns zero rebate. Short market value also pays an annualized borrow fee. Both financing and borrow accrue on the previous close's balance so weekends and market holidays enter with their actual lengths.

`shortable` is a supplied list of eligible instruments. Unavailable negative targets go to zero without redistributing the budget. `short_availability` optionally accepts a fully populated Boolean frame with one observation per session and instrument, restricted to that list. A fill-day locate withdrawal prevents a pending short increase while permitting a scheduled reduction. An existing unavailable short is targeted for closing at the next close, even on hold days. Historical availability and fee histories require a separate data source. A static eligibility assumption estimates a scenario.

The engine tests maintenance at the end of each session. If the required fraction of gross market value exceeds equity, all open units are scheduled for liquidation at the *following* close. That action supersedes any strategy signal for that fill. Further losses can occur during the delay. A positive post-liquidation account can act on new signals. Once NAV becomes nonpositive the account permanently stops accepting risk. It liquidates residual units on the next available close and preserves the actual marked deficit. NAV ratios are undefined at nonpositive equity. Daily returns are undefined when the starting NAV of the interval is nonpositive. Any terminal maintenance call remains visible if the dataset ends before the next fill. Intraday calls, dividends due after default, borrow squeezes, delayed settlement, tax, market impact curves and security-specific broker house rules are outside this daily model.

## Ledger interpretation

| Output | Units and interpretation |
|---|---|
| `daily.equity`, `cash` | Post-execution marked account value and cash in dollars. Cash includes restricted short proceeds. |
| `gross_exposure`, `net_exposure`, `long_exposure`, `short_exposure`, `max_weight`, `weight_<ticker>` | End-of-day market values divided by NAV. Short exposure is a positive magnitude. Per-symbol weights are signed. Gross measures fund market value before look-through leverage. |
| `margin_utilization` | Maintenance collateral required divided by NAV. A value above one indicates a maintenance breach. |
| `daily_return`, `turnover` | Net equity change and absolute mark notional traded, each divided by prior closing NAV. Turnover counts both buys and sells. |
| `cash_interest`, `financing_cost`, `borrow_cost`, `transaction_cost` | Per-session dollar accruals or charges. Trading costs include spread, slippage and commission. |
| `executions` | Signal/fill dates, instrument, direction (`buy`/`sell`), absolute adjusted units, mark and friction-adjusted execution price, mark notional, each expense component and event reason. |
| `closed_trades` | FIFO matched lot slices. Gross P&L uses signed mark changes. Net P&L deducts prorated entry and exit costs plus accrued borrow on the matched short units. Shared financing and cash interest remain at account level. |

FIFO holding periods use calendar days between simulated fills. A fill can match several lots. Partial closures produce separate matched records. Open lots are right-censored for win rate, profit factor, holding time and expectancy. A buy-and-hold benchmark can have an equity return and zero realized trades. For a fully liquidated account, final equity reconciles to starting capital plus matched net P&L plus cash interest less pooled financing, subject to floating-point precision.

## Configuration and tests

| Setting | Default |
|---|---:|
| `starting_capital` | 100,000 |
| `commission_bps` / `half_spread_bps` / `slippage_bps` | 0.5 / 1 / 1 |
| `financing_spread_bps` / `short_borrow_bps` | 150 / 50 |
| `initial_margin` / `maintenance_margin` | 0.50 / 0.25 |
| `max_gross` | 2.0 |
| `shortable` / `short_availability` | empty list / absent |

Inputs with absent marks on held positions, trade dates or nonzero signal dates raise an error. Unheld pre-inception instruments may have missing marks. The source ingestion layer is responsible for session-calendar coverage, provider price conventions and stale or missing observations.

From this directory run `python3 -m unittest -v test_engine`. The tests use hand-calculated fixtures for timing, allocation after price gaps, cash, financing, short borrow, FIFO losses and total costs, forced closeout, deficit preservation, availability/recall and pre-inception data. The existing Equity momentum observer evaluates independently triggered forward ticker paths with a frozen implementation. Its observed-outcome ledger is outside this simulator. The existing account risk module marks a private confirmed inventory against timestamped sources and does not expose a multi-asset hypothetical capital ledger. This study shares neither production inputs nor output routes with those modules.

Run `python3 audit_ledgers.py` after producing the study outputs. It independently rebuilds each stored baseline-cost account's quantities, cash, carrying charges, dollar equity, turnover and exposures from simulated fills, source prices, Treasury observations and the experiment configuration. It compares every daily return, period total return, drawdown, closed-lot profit and holding time against the published ledgers. It also verifies that each passive fund benchmark has exactly one initial fill. The command covers the train, validation, annual walk-forward and final test account files.
