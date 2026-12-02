# Allocation and timing attribution

This secondary descriptive comparison asks how much of a dynamic rule's realized performance could have come from holding a static mix of its own ETFs. It uses the unleveraged and 1.5× four-asset trend rules, weekly Nasdaq rotation, and monthly 200-session leverage regime. Each static control uses the dynamic portfolio's **earlier mean signed, realized end-of-session ETF weights**, excluding its initial cash anchor. Remaining capital stays in cash. A negative residual draws financing under the shared model. The Nasdaq control keeps actual TQQQ and SQQQ holdings together, preserving the prior mixture of funds with distinct daily-reset return paths.

The controls for 2019–25 use only 2016–18 accounts. The controls for January–November 2026 use only 2023–25 accounts. The two phases record the calibration windows, ETF weights at full precision, the method and data identities, and a SHA-256 digest. The evaluation checks all identities and weights before opening its selected period. Every account starts in cash with $100,000 and submits its first target at the shared anchor. The static control rebalances on the first session of each month. Dynamic candidates keep their original schedules, including weekly Nasdaq decisions. Both account types use the same next-close execution model, cash rate, financing and fee settings. CAGR is annualized even for the partial 2026 period. Full-period total returns are also provided.

Run these commands from the Phase II experiment directory.

```sh
python3 timing/attribution.py lock
python3 timing/attribution.py evaluate --period examined
python3 timing/attribution.py evaluate --period reserved
python3 -m unittest discover -s timing -p 'test_*.py' -v
```

Use `--output /path/to/new/folder` for each command to rebuild the controls and both comparisons separately. The resulting comparison CSVs contain signed dynamic-minus-static differences, total return, CAGR, drawdown magnitude, ex-cash SPY beta, volatility, costs, financing, turnover and look-through gross exposure. The daily return CSVs pair both accounts over the exact same dates.

An advantage over the static control can arise when the portfolio's overall exposure changes between calibration and evaluation. Costs, cash carry, evolving market beta and the path of asset correlations can also contribute. Consequently the return difference cannot identify predictive skill. The four secondary comparisons remain outside the primary familywise tests. [Specification](design.json) · [Calibration records](weights.json)

## What the comparisons found

| Dynamic rule | 2019–25 dynamic / static CAGR | Jan–Nov 2026 dynamic / static total return | Jan–Nov 2026 dynamic / static maximum drawdown |
|---|---:|---:|---:|
| Four-asset trend, 1× | 11.58% / 12.70% | +0.32% / +0.50% | 8.95% / 11.22% |
| Four-asset trend, 1.5× | 15.65% / 17.47% | −1.77% / −1.59% | 14.24% / 16.91% |
| Nasdaq rotation, 200 sessions | 22.72% / 36.03% | +1.70% / +1.29% | 32.13% / 43.64% |
| Regime leverage, 200 sessions | 14.32% / 15.22% | −8.52% / −6.31% | 22.38% / 19.73% |

Both trend rules delivered less growth than their static ETF mixes over 2019–25 and in the shorter reserved interval. Each also had a shallower drawdown in both comparisons. The Nasdaq rotation’s reserved maximum drawdown was 11.51 percentage points smaller than the static comparator’s. Its realized SPY beta was 1.70 against 3.39 for the static portfolio. Their respective simulated execution costs were $867 and $35. Much of the difference in risk coincided with different market exposure. Regime leverage reduced drawdown over 2019–25 but lost more and experienced a deeper drawdown in the reserved period. [Examined results](examined_comparison.csv) · [Reserved results](reserved_comparison.csv)

The locked control weights were committed before the reserved evaluation at `5f64b4ea`. The four reserved dynamic daily-return paths reproduce their corresponding primary accounts, and compounding the four static return series reproduces their reported total returns.
