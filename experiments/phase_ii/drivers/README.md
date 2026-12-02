# What drove the reserved-window drawdowns and rotation gap?

An independent replay on two Python versions also checks all portfolio paths and supplies stable, per-account FIFO statistics. [Replay evidence](REPRODUCIBILITY.md) · [Per-account lot statistics](economic_lots.csv)

These post-hoc calculations explain two outcomes already observed in the January–November 2026 test. They use the frozen original allocations and fills. They supply attribution for this particular market path and cannot establish that the faster rotation will outperform again.

## Gold accounted for almost the entire unleveraged drawdown

The equal-weight stock, bond and gold portfolio peaked at **$108,667 on January 29** and reached **$94,212 on November 20**. Its $14,455 drawdown was 13.30%. GLD alone lost **$14,436** in the account. The SPY gain and IEF loss nearly offset. Across those same endpoint closes GLD fell from $495.90 to $322.87, or **34.89%**. SPY's total return was +0.17% and IEF's was −1.30%. Gold represented **38.19% of NAV** at the peak following its run-up, with a mean daily opening weight of 33.26% over the drawdown. Monthly rebalancing and drift make the account's realized contribution path-dependent. [Dollar and return contributions](pnl_windows.csv) · [Independent close checks](quote_check/nasdaq_closes.csv)

Each row below uses its own peak NAV. All five equal-weight leverage variants happened to reach their maximum drawdowns between the same two closes. Negative costs reduce NAV. Component rounding can produce a one-dollar difference in displayed totals.

| Exposure target | Net drawdown | SPY P&L | IEF P&L | GLD P&L | Financing | Cash interest less execution fees | Net P&L |
|---|---:|---:|---:|---:|---:|---:|---:|
| 1× | 13.30% | +$439 | −$450 | −$14,436 | $0 | −$8 | −$14,455 |
| 1.5× | 21.18% | +$749 | −$697 | −$21,689 | −$2,237 | −$13 | −$23,888 |
| 3× | 41.63% | +$1,978 | −$1,503 | −$43,627 | −$8,922 | −$40 | −$52,114 |

For the 1.5× primary portfolio, gold cost **19.23 percentage points** of peak NAV. Financing took another **1.98 points**. The full eleven-month account loss was smaller at 7.11% because the drawdown begins after January gains and ends before the last November session. [Daily dollar P&L](pnl_daily.csv.gz) · [Full-period and drawdown windows](pnl_windows.csv)

## The Nasdaq gap came mainly from a few differently invested days

The 126-session rotation finished up **29.39%** while the 200-session rule finished up **1.70%**, a 27.70 percentage-point difference in cumulative returns. The ratio of ending wealth was 1.2723. Its natural logarithm, **0.24086**, is the additive return gap used in the tables. The portfolios entered just **34 of 229 sessions** with different dominant holdings. In all 34, the faster rule held cash while the slower rule held QQQ (24 sessions) or TQQQ (10). The TQQQ price component contributed 0.19376 of the full log gap. SQQQ's contribution was −0.00018. [Daily holdings, fills and log contributions](nasdaq_daily.csv)

On the signal from October 26, the 126-session rule exited TQQQ at the October 27 close. The slower rule held TQQQ into October 30, when the fund fell 10.47% from $69.26 to $62.01. The faster account earned cash carry that day. That single session contributed **0.11069**, or **45.95% of the net log gap**. The slower rule switched to QQQ on November 3 and lost 6.38% on November 5 while the faster account was still in cash. On February 25 the same kind of difference worked against the faster rule as the slower account gained 4.16%. [Executed research fills](../results/reserved/executions.csv.gz) · [Verified closing prices](quote_check/nasdaq_closes.csv)

October and November added **0.17689**, or **73.44% of the net log gap**. The five sessions with the largest absolute gaps contributed 92.29% of the final net difference after summing their signed contributions. They account for 45.90% of the sum of all *absolute* daily gaps. Signed percentages can exceed 100% when other sessions reverse gains. [Monthly attribution](nasdaq_monthly.csv) · [Day concentration](nasdaq_concentration.csv)

## Reproduction and reconciliation

Run from `experiments/phase_ii` after the reserved ETF study. Both commands use the frozen inputs offline.

```sh
python3 drivers/attribute.py
python3 drivers/check_quotes.py
```

`attribute.py` uses prior closing NAV × prior post-fill weight × each fund's adjusted close-to-close return. It independently reconstructs holdings from cumulative signed fills and checks market values against reported weights. Cash carry, debit interest and borrow are recalculated from opening balances, the lagged Treasury curve, actual elapsed calendar days and frozen fee assumptions. Commission, spread and slippage come from that day's fills. Their sum reconciles to the daily cost ledger. Seven funded accounts and 1,603 daily NAV changes were checked. The largest absolute daily residual was below $0.000001, reflecting rounding in the saved ledgers.

For daily arithmetic components `c` and portfolio return `r`, the attribution allocates `c × log(1+r)/r` to each component, using a multiplier of one at `r=0`. Components therefore add to each account's daily log return. Subtracting the 200-session components from the 126-session components and adding over time reconciles to the log ending-wealth ratio. A day's exposure columns refer to the holdings at the preceding close. The last-fill and last-signal columns give their most recent execution and decision dates. The ledger remains the authority for exact trade quantities.

`check_quotes.py` compares 42 Nasdaq historical closes for six ETFs on seven diagnostic dates with the split-adjusted closing field in the retained Yahoo observations. All agree within half a cent plus floating-point precision. The largest difference was TQQQ on November 5, when Nasdaq reported $50.465 and the primary feed rounded to $50.47. This check covers price levels on selected dates. The main data audit covers distributions and full-calendar consistency. URLs, fetch times and hashes accompany the pinned quotes. `python3 drivers/check_quotes.py --fetch /tmp/equity-driver-quotes` captures a separate vintage to a new directory using `curl_cffi`. [Quote receipts](quote_check/receipts.json) · [Full market data audit](../DATA.md)
