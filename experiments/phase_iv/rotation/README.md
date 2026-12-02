# Did the Nasdaq signal forecast the market?

The previously selected 126-session rule gained 11.46% in the 229 sessions through November 30, 2026. A weekly QQQ/cash account sized using 2025 volatility alone gained 6.00%. Their realized annualized volatilities were 11.87% and 11.86%. The timing rule experienced a 5.70% maximum drawdown versus 9.96% for this control. This eleven-month result was already known. A synchronized 20-session block bootstrap put the annual arithmetic advantage at 5.53 percentage points, with a pointwise 95% interval of −10.80 to +23.69 points and a one-sided p-value of 0.402 after adjustment across the five controls. [Funded controls](results/controls.csv) · [Differences and uncertainty](results/control_uncertainty.csv)

![Growth of a dollar and contribution to the 2026 Nasdaq return](results/attribution.png)

## Where the money came from

Over 2026 the simulated account earned $11,457.93 per $100,000 of starting capital. The following contributions use the actual units held before each daily close-to-close move and the actual prior NAV. Adding the rows reconciles every daily account change to within one millionth of a dollar. [Daily reconstruction](results/daily_attribution.csv.gz) · [Period totals](results/attribution.csv)

| Contribution | 2026 dollars | Interpretation |
|---|---:|---|
| Passive QQQ at 25.96% | +2,352.13 | Original allocation times each QQQ return and previous account value |
| Average directional exposure below 25.96% | −679.60 | Cost of the lower average signed weight when each ETF leg counts once |
| Changes in that directional weight | +1,908.89 | Gains from varying between long, inverse and cash around the period mean |
| Additional leverage | +6,227.72 | Additional two units of signed QQQ exposure per dollar invested in TQQQ or SQQQ |
| Fund tracking relative to daily ±3× QQQ | −1,235.39 | Actual adjusted fund returns minus this daily target approximation |
| Cash interest | +3,050.96 | Treasury accrual on actual free cash |
| Execution costs | −166.78 | Commissions, spread and slippage on the simulated fills |

The timing term depends on how leverage is assigned. Counting all three units of the geared funds in effective market exposure gives a complementary exact calculation. The average net QQQ exposure of 43.35% contributed $3,927.06. Varying exposure around that mean contributed $5,882.08. On the longer, separately funded 2011–25 path, varying exposure around its 53.98% mean **cost $62,331.72**. Dollar figures on that fifteen-year path reflect a growing account. The two decompositions allocate the same P&L in different ways and should be read separately. These bridges use the realized account's changing NAV. Funded counterfactual portfolios have their own NAV paths. [Signed-exposure bridge](results/exposure_timing.csv)

**Volatility and daily resetting.** The TQQQ leg was held over 114 return intervals in 2026. QQQ annualized volatility on those days was 20.56%. On those dates, compounding idealized daily 3× QQQ produced a cumulative log return 0.05754 below three times QQQ's cumulative log return. The second-order realized-variance approximation was −0.05728. Actual TQQQ returned a further −0.04698 in log terms relative to that daily synthetic index. The thirteen SQQQ intervals had 48.76% QQQ volatility. Their synthetic inverse-reset gap was −0.07016 and their actual tracking difference was +0.01065. These are instrument-level log diagnostics over nonconsecutive intervals. QQQ is a tradable proxy for the sponsors' Nasdaq-100 index target. Its fees and tracking, each geared fund’s embedded financing and trading, and returns across volatile days all affect comparisons. The records do not separately identify swap financing or the price of implied volatility. [State diagnostics](results/states_and_volatility.csv) · [ProShares TQQQ](https://www.proshares.com/our-etfs/leveraged-and-inverse/tqqq) · [ProShares SQQQ](https://www.proshares.com/our-etfs/leveraged-and-inverse/sqqq)

## Forecasts and exceptional dates

The historical signal uses the first close of each exchange week. Orders fill at the next close. We tested the QQQ return from that fill to the next scheduled fill, excluding incomplete intervals and the initialization carried over from a previous week. The direction test scores long and short predictions; the covariance test includes cash calls and uses the actual signed leverage target. All lagged rotations of the weekly call series form the directional null. This preserves the order of the historical calls and carries a stationarity assumption. Four-week block intervals and four-test Holm adjustments accompany the raw scores. Only two of the 36 nonflat 2026 calls were short. [Every weekly call and both closes](results/weekly_calls.csv) · [Forecast tests](results/forecast.csv)

| Observed window | Complete weeks | Nonflat calls | Correct direction | Always up on the same calls | Balanced accuracy |
|---|---:|---:|---:|---:|---:|
| 2011–25 | 782 | 720 | 58.89% | 60.00% | 51.39% |
| Jan–Nov 2026 | 46 | 36 | 50.00% | 44.44% | 55.00% |

A bullish weekly baseline was unusually difficult to beat in the longer sample. The smaller 2026 sample favored the timing rule; the uncertainty intervals allow both small and material differences. The smallest adjusted directional-test p-value was 0.445. Neither sign accuracy nor exposure–return covariance establishes persistent forecasting ability. [Forecast results](results/forecast.csv)

Across **the same five best rotation dates**, deleting those observations from every account left −0.95% for rotation, −1.77% for risk-matched QQQ and −7.59% for full QQQ. Deleting **QQQ's five best dates** from all three left +8.13%, −3.97% and −12.03%, respectively. Deleting each portfolio's **own** five best left −0.95%, −3.97% and −12.03%. The first comparison asks whether the same shocks paid each portfolio. The third measures each portfolio’s concentration in its own winning days. The machine-readable table includes the dates and the 1/3/5/10-day comparisons for both windows and all nine portfolios. [Best-day sensitivity](results/best_days.csv)

## Risk and exposure controls over time

The 2026 prefit weights were 25.96% for same funded capital, 56.72% for prior signed Nasdaq exposure, 64.58% for gross equivalent exposure, 49.13% for volatility-matched QQQ and 59.49% for volatility-matched SPY. Their gains were 4.96%, 6.31%, 6.60%, 6.00% and 6.43%. Applying the original scale to the entire 2011–25 history uses a weight selected for 2026. Fitting constant weights over that full history is descriptive. [Weights and outturns](results/controls.csv)

A supplementary test re-estimated weights on each completed year and carried funded portfolios continuously from January 2012. The prior-year-volatility control earned 10.22% annualized with a 24.77% drawdown through November 2026. The rotation earned 8.61% annualized with a 19.14% drawdown. Realized volatilities were 12.71% and 10.87%, respectively, so the lower loss came with lower risk. The signed-exposure control permits simulated QQQ borrowing at the registered 50 basis points per year. Its 2023 target was −15.43% following the 2022 drawdown. Historical locates are unverified. This supplementary diagnostic was specified after viewing the first fixed-weight comparisons. [Year-by-year training and application dates](results/annual_fits.csv) · [Continuous-account results](results/annual_controls.csv) · [Supplementary protocol](rolling_protocol.json)

## Offline reproduction

From this directory, run the following commands using the Phase III Python environment. The prior research files remain pinned at the parent commit.

```sh
python3 study.py
python3 annual_controls.py
python3 figure.py
python3 -m unittest discover -v
```
