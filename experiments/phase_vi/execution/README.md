# Simulated execution and instrument comparison

The execution module records funded holdings, cash obligations and linked simulated fills across shares, ETFs and vanilla options. The comparison module retains a cash alternative and gives a reason for every theoretical or rejected route. Both operate without account credentials or a broker connection. The Phase IV position, option-coverage and margin formulas and Phase I option pricing model provide the common conventions. [Registered assumptions](config.json) · [Execution kernel](simulator.py) · [Prior ledger](../../phase_iv/execution/ledger.py)

## What the comparisons show

Two directional opportunities in a hypothetical $100 underlying face the same seven 20-session paths. Seven account sizes and two share precisions produce 308 instrument comparisons and 2,156 path payoffs. Each noncash route targets absolute opening delta equal to 50% of NAV, subject to granularity, funding, costs and direction. For this target, the margin-enabled share route needs no debit loan. The ledger separately exercises a funded 1.8× starting share position, financing charges and forced reduction.

| $25,000 bullish example with whole shares | Units | Weighted net P&L | Worst modeled loss | Evidence |
|---|---:|---:|---:|---|
| Ordinary shares | 125 shares | $145 | $3,727 | Hypothetical spot and modeled costs |
| Long 3× fund | 83 shares | −$24 | $3,672 | Hypothetical daily-reset path |
| Long call | 2 contracts | $519 | $602 | Theoretical premium and volatility |
| Bull call spread | 3 spreads | $121 | $830 | Theoretical two-leg book |
| Shares with protective put | 1 × 100-share package | $225 | $1,028 | Theoretical insurance cost |
| Cash | — | $79 | $0 | Assumed 4% annual cash yield |

The seven weights are assumptions without predictive calibration. P&L includes unallocated cash interest and modeled entry/exit costs. The protective put's strike is 90% of starting spot. Integer option units rarely produce exactly the target exposure. A small account can have a credible thesis and zero implementable contracts. The worst loss here covers the tested paths. Direct short selling still has unbounded theoretical loss. [Instrument comparisons](results/instrument_comparisons.csv) · [Individual path payoffs](results/scenario_payoffs.csv)

Real product paths offer a separate check. From the December 31, 2025 close to November 30, 2026, QQQ gained 7.50% across 229 sessions. TQQQ returned −3.89% versus +5.63% for ideal daily 3× resetting and +22.50% for three times the whole-period gain. SQQQ returned −32.93% versus −41.63% for ideal daily −3× resetting and −22.50% for the simple period multiple. The frozen adjusted exchange prices reflect actual product behavior and distributions. Fees, tracking, financing and other fund effects cannot be isolated from this difference alone. [Observed and modeled daily paths](results/observed_products.csv) · [TQQQ objective](https://www.proshares.com/our-etfs/leveraged-and-inverse/tqqq) · [SQQQ objective](https://www.proshares.com/our-etfs/leveraged-and-inverse/sqqq)

A deterministic mixed account starts with $25,000. Its first order buys 25 shares, a lower-strike call and a cash-settled put, and sells a higher-strike call. Hypothetical early assignment delivers 100 shares, leaving a 75-share short. The account owes a $75 distribution, incurs $9.62 in borrow and receives $500 when the put settles. At the final $95 underlying mark, NAV is $26,302.79 including the remaining short liability. [Daily cash, liabilities and Greeks](results/mixed_book.csv) · [Orders, fills and events](results/mixed_book_trace.json)

## Calling the simulator

From the repository root:

~~~python
from experiments.phase_vi.execution.simulator import advance, initial_state, submit

d0 = "2026-12-02T16:00:00-05:00"
d1 = "2026-12-03T16:00:00-05:00"

def book(at, mark):
    return {"SPY": {"asof": at, "mark": mark, "bid": mark * 0.9995,
                    "ask": mark * 1.0005, "depth": 100, "spot": mark,
                    "delta": 1, "source": "illustrative quote and depth"}}

state = initial_state(25_000, fractional=False, max_leverage=1)
state = advance(state, at=d0, quotes=book(d0, 100),
                rates={"cash_rate": 0.03, "debit_spread": 0.035})
state = submit(state, {"id": "sim-order-1", "decision_id": "decision-1",
                      "opportunity_id": "idea-1", "created_at": d0,
                      "eligible_at": d1, "expires_at": d1, "tif": "DAY",
                      "type": "market", "partial": True,
                      "legs": [{"symbol": "SPY", "quantity": 10}]})
state = advance(state, at=d1, quotes=book(d1, 102))
~~~

State is JSON-safe and each transition returns a fresh value. The same order ID and payload are idempotent. Conflicting IDs and out-of-order ticks fail. The root shadow service supplies persistent receipt storage and replay. The kernel supplies causal state transitions and linked identifiers. The quote as-of field identifies the market timestamp. A quote’s available-at timestamp, when supplied, must fall between the market observation and the recorded decision information cutoff. A later receipt can value an already scheduled simulated close fill. A decision made at 14:30 Eastern can first fill at the same day's regular close if its source clock, exchange calendar and order window permit. An after-close decision first becomes eligible on a later session. Recording a cancellation after an execution tick cannot change that tick.

| Behavior | Convention |
|---|---|
| Markets and limits | A supplied regular-session tick must meet the limit after spread and adverse slippage. Daily high and low extrema do not establish an executable limit touch. DAY/GTC instructions expire at their stated boundaries. Recent decision marks and fresh execution marks are required. |
| Liquidity | Per-side depth is shared across orders on the tick. A single-leg order can partially fill if authorized. A multi-leg group needs capacity and marketable prices on every leg. An unfilled DAY remainder expires. Actual queue position remains unknown. |
| Costs | Each stock transaction pays 1 basis point with a one-cent minimum, plus its side spread and 2 basis points adverse slippage. Options cost $1 per contract per side. The analytical comparison applies the same slippage and fee schedule to each side, including the stock leg of a protective put. |
| Funding | Pending debits reserve cash. Sale credits become spendable at settlement. Shares use T+1 from May 28, 2024 and T+2 before the transition. Options use T+1. Eligible settlement dates exclude exchange and specified bank holidays. Short collateral earns no sweep interest. At each preceding tick the shadow service passes 3% cash and a **3.5 percentage point incremental debit spread** for 6.5% all-in modeled financing. [SEC settlement transition](https://www.sec.gov/exams/educationhelpguidesfaqs/t1-faq) |
| Short positions | New exposure needs explicit locate units and borrow rate at decision and fill plus a margin-enabled research account. Previous marked exposure accrues the preceding supplied borrow rate over calendar days/365. Recall or margin deficiency schedules reduction at the next available tick. Actual depth and a subsequent price gap can leave negative NAV. |
| Dividends and splits | A stable ID, known time, effective date and amount or ratio bind each action. Opening holders receive a dividend entitlement or short payable. Simultaneous split and dividend events require an explicit pre- or post-split per-share basis. Ambiguous amounts halt accounting. Splits adjust units, basis, pending quantities and limit prices, and monetize a below-step remainder. Total-return units reject duplicate distribution or split events. Outstanding options require explicit adjusted contract terms. |
| Options | Each instrument requires whole contracts, a positive integer multiplier, strike, expiry, settlement type, fresh spot and Greeks. Long options and covered debit verticals with a matching underlying, type, multiplier and expiry can open. Early exercise or assignment needs an explicit American-contract scenario. Physical delivery exchanges signed strike cash and shares. Cash settlement pays intrinsic. The expiry assumption exercises contracts at least $0.01 in the money. Actual holder instructions and official settlement can differ. [OCC investor guidance](https://www.optionseducation.org/referencelibrary/faq/options-exercise) |
| Risk | The simulator checks modeled fill prices, available cash, initial margin and the sum of absolute leg dollar deltas divided by post-cost NAV before booking. A marked overage permits partial reductions of existing positions. Opposing funds cannot create room under this ceiling. The separate effective-leverage metric nets economic delta by underlying. A dated margin-schedule event can change initial and maintenance requirements. A breach, recall or insolvency generates a risk decision and reduction at the next tick. No independent market prints are inferred when a held mark is missing. |
| P&L | Realized trading P&L uses average acquisition price. Unrealized P&L marks open assets and liabilities. NAV reconciles to initial capital plus realized/unrealized P&L, distributions and interest, less financing, borrow and fees. Spread and slippage are already reflected in the trading price. Cash, receivables and signed marked positions provide a second reconciliation. |

### Comparing an arbitrary opportunity

Call **comparison.compare_opportunity(opportunity, capital=…, spot=…, capabilities=…)**. The canonical opportunity supplies identity, underlying, direction, disposition and holding period. When the originating research omits a horizon, the response labels its illustrative 20-session fallback. Standard public product mappings are QQQ to TQQQ/SQQQ and SPY to SH. Another mapping can be supplied explicitly. Each route needs its own dated quote/depth for modeled execution, and a reduction requires an existing holding.

The response distinguishes modeled feasible, theoretical, unavailable, inapplicable and no trade. The option comparison remains theoretical because templated contracts lack a bound executable series and current NBBO. The execution ledger can separately test an explicitly specified contract and book. Shadow portfolios route only their registered implementation. An assumed expected-payoff ranking does not promote a new strategy. [Comparison implementation](comparison.py)

## Broker-independent contract

The fixture-backed mock and funded simulation adapter implement market data, balances, positions, modeled buying power, eligibility, option chains, short availability, margin requirements, order preview, status and fill reconciliation. Preview operates on a copy. Reconciliation matches identifiers, timestamps, quantities, prices and fees. The simulation adapter exposes separate methods for local order creation, tick processing and cancellation. [Adapter contract](adapters.py) · [Contract tests](test_execution_vi.py)

The Phase IV matrix identifies Moomoo's documented snapshot, market depth, option chain, funds, margin-ratio, order-history and deal-history capabilities. A future authorized adapter can translate read responses into this contract with explicit instrument identity, currency, timestamp, data entitlement and source provenance. Actual buying power, borrow, account-specific permissions and historical option NBBO require additional evidence. The research adapters contain no broker transport or credential interface. [Existing capability matrix](../../phase_iv/execution/moomoo_matrix.csv) · [MCP catalog](https://open.moomoo.com/mcp-docs/available-tools) · [Option chains](https://open.moomoo.com/api/quote/derivatives/option-chain) · [Account funds](https://open.moomoo.com/api/trading/account/get-funds) · [Margin ratios](https://open.moomoo.com/api/trading/trade/get-margin-ratio)

### Reproduction

~~~sh
python3 -m experiments.phase_vi.execution.study
python3 -m unittest -q experiments.phase_vi.execution.test_execution_vi
~~~

The historical product file is checked against the Phase IV frozen digest. Scenario reproduction uses no random draws or market downloads. Pass --out to write a fresh directory. [Input and output hashes](results/manifest.json)
