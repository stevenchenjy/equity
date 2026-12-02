# Gold concentration and unleveraged diversification

The January 29–November 20, 2026 loss was a real price move amplified by the portfolio's allocation. The market price of GLD fell **34.89%**. The issuer's separately determined NAV per share fell **34.17%**. All 206 exchange closing prices in the issuer's historical archive agree with the frozen Phase II observations within **$0.00001465**. The issuer values bullion around 10:30 a.m. New York time, which helps explain why the NAV's daily changes differ from exchange closing-price changes. GLD had zero splits and zero cash distributions in the source data. [Issuer data and valuation times](https://www.spdrgoldshares.com/usa/gld/) · [Source workbook digest and audit](results/sponsor_check.json)

Gold lost **$14,435.63** in the account, or **99.87%** of its $14,454.79 net drawdown. SPY gained $438.95, IEF lost $449.98, idle cash earned $0.39 and execution costs totaled $8.52. The original $100,000 account was worth $108,667 at its January peak. The timing of the gold decline, the equal-dollar allocation and the offset between stock and bond contributions explain the result. [Daily P&L and opening weights](results/frozen_event_daily.csv) · [Audit summary](results/event.json)

![Cumulative dollar P&L by asset and prior-close weights during the equal-weight drawdown](results/gold_drawdown.png)

## Attribution, weights and covariance

Each day the audit rebuilds adjusted units by adding the signed original fills. Yesterday's units multiplied by today's change in adjusted close gives asset P&L. The sum of asset P&L, cash interest and trade friction matches every daily NAV change to within $0.00000089. Thirty fills occurred at ten rebalance closes during the 205 return intervals, one session after the signal. Targets were sized at the signal close. Price changes before execution and between monthly rebalances let the weights drift. The strategy entered the drawdown with 38.19% in gold; the daily opening gold weight ranged from 29.89% to 38.19% and averaged 33.26%. SPY paid three distributions and IEF ten. Reconstructing their daily total returns from raw close and distributions differed from the adjusted series by at most 0.000000192 in decimal return. [Fill ledger](results/frozen_event_fills.csv) · [Daily computations](event_audit.py)

| Pair | Preceding 126 returns ending January 29 | Drawdown's 205 returns |
|---|---:|---:|
| SPY and GLD | 0.080 | 0.418 |
| IEF and GLD | 0.053 | 0.263 |
| SPY and IEF | −0.013 | 0.181 |

Positive co-movement increased in all three pairs, reducing the opportunity for the other holdings to offset losses when gold fell. Realized correlation describes the event; the dollar attribution identifies which holdings generated the actual loss. [Pearson correlations, adjusted close-to-close returns](results/event_correlations.csv)

## Five unleveraged allocation rules

Every portfolio uses SPY, IEF and GLD. Decisions occur on the first session each month and execute at the following regular close. The 126-session covariance uses only returns ending before the signal session. Off-diagonal estimates receive 10% shrinkage toward zero. The model uses the Phase II assumptions of 0.5 bp commission, 1 bp half-spread and 1 bp slippage per side, fractional total-return units and the lagged cash rate. Accounts start with $100,000 and the same information. Gross target weights sum to one; actual weights can drift on the way to the fill. The definitions were chosen after the 2026 findings and are retrospective diagnostics.

- **Equal dollars** assigns one third to each ETF.
- **Inverse volatility** assigns each weight in proportion to the reciprocal of its estimated standard deviation.
- **Equal risk contributions (ERC)** solves for equal signed contributions to predicted portfolio variance.
- **40% maximum asset risk contribution** starts at equal dollars. If any estimate exceeds 40% of variance, it moves toward ERC in one-percentage-point steps, stopping at the first feasible allocation. The cap applies to the forecast at the signal close. Realized risk and the next fill can differ.
- **Bounded minimum variance** minimizes the same covariance estimate over long allocations between 10% and 60% per asset. The solver enumerates the possible active weight bounds.

| Construction | CAGR, Feb 2006–Nov 2026 | Annual volatility | Full-period maximum drawdown | Net return during frozen gold drawdown | Average end-of-day gold weight in event |
|---|---:|---:|---:|---:|---:|
| Equal dollars | 8.25% | 9.28% | 21.26% | −13.30% | 33.23% |
| Inverse volatility | 6.76% | 6.65% | 17.39% | −5.96% | 10.54% |
| ERC | 6.69% | 6.49% | 17.84% | −5.82% | 10.43% |
| 40% risk cap | 7.01% | 6.80% | 17.45% | −6.70% | 12.44% |
| Bounded minimum variance | 6.50% | 6.42% | 18.44% | −4.59% | 9.97% |

All four alternatives reduced realized volatility, event loss and long-sample CAGR. Full-period annual two-sided turnover ranged from 34.9% for equal dollars to 59.8% for the risk-cap portfolio. The risk-based outcomes reflect investment in lower-volatility assets, including bonds that can suffer together with equities. Low drawdown on one gold decline supplies no independent alpha evidence. Retain equal dollars as the unleveraged defensive comparator; the other designs are comparisons for the risk leaderboard. [Full and subperiod results](results/summary.csv)

The long-run results cover 5,240 sessions per construction from February 1, 2006, through November 30, 2026. The event comparison resets each account at the Phase II December 31, 2025 anchor to match the original study. Equal dollars, inverse volatility and ERC reproduce all 229 published 2026 returns within 10⁻¹². The daily CSV uses the continuous account path. Turnover is two-sided absolute notional divided by prior NAV, transaction_cost is USD and cost_return is a fraction of prior NAV. [Daily accounts](results/daily.csv.gz) · [Monthly forecasts and targets](results/decisions.csv.gz) · [Continuous executions](results/executions.csv.gz)

## Reproduction

Run in this directory. The default event audit is offline. It reads the frozen Phase II inputs and a retained copy of the issuer's 2026-12-01 workbook named GLD_US_archive_20261201.xlsx in the sibling directory phase-iii-market-source-20261201.local. The workbook expressly restricts redistribution and stays outside Git. The default audit validates its exact SHA-256, recalculates the date/close/NAV digest across all 206 rows and verifies the published statistics. The workbook reader requires openpyxl. On a different machine, pass an existing copy with --sponsor-xlsx or use the public-download command below. The frozen interval digest also verifies later archive releases that append new sessions. Revisions inside the frozen window cause an explicit failure.

```sh
python3 alternatives.py
python3 event_audit.py
python3 make_figure.py
python3 -m unittest -v test_concentration
archive_dir="$(mktemp -d)"
python3 event_audit.py --download "$archive_dir/sponsor.xlsx"
```

To check an existing sponsor download, use `python3 event_audit.py --sponsor-xlsx /path/to/archive.xlsx`. The original source was the issuer's NYSE USD historical archive. [Public sponsor download](https://api.spdrgoldshares.com/api/v1/historical-archive?product=gld&exchange=NYSE&lang=en)
