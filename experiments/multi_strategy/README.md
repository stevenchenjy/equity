# Multi-strategy ETF research

[Research findings and priorities](REPORT.md) · [Frozen experiment design](PROTOCOL.md) · [Signal and cost settings](protocol.json) · [Ledger mechanics](ENGINE.md) · [Data provenance](DATA.md) · [Literature, broker feasibility, and Equity baseline audit](research_notes.md)

This directory is a standalone research entry point in the Equity repository. All simulations read local public historical data. Source observations, experiment runs, ledgers, and the report live together on the research branch. The experiment has no production imports, account identifiers, scheduler, brokerage client, or delivery configuration. Running the experiment from this directory uses the included snapshots.

## Offline reproduction

The reference run used Python 3.13.2 on macOS with the package versions in requirements.txt. An independent run used a fresh Python 3.12.6 environment with the same package pins. An environment that already has the requirements can start at the data verification command. For a new Python 3.12 environment, install dependencies with the following commands.

```sh
python3.12 -m venv /tmp/equity-research-env
source /tmp/equity-research-env/bin/activate
python -m pip install -r requirements.txt
```

From the research checkout, run the commands below. The two phases are separate so the validation selection and implementation hashes can be checked before historical holdout evaluation. The second phase verifies the identities saved by the first. Generating a fresh data vintage is a separate opt-in operation described in DATA.md.

```sh
cd experiments/multi_strategy
python market_data.py
python run.py --phase development
python run.py --phase holdout
python supplement/analyze.py
python supplement/exposure_check.py
python options_model/model.py
python audit_ledgers.py
python make_figure.py
python -m unittest discover -v
python -m unittest discover -s supplement -p 'test_*.py' -v
python -m unittest discover -s options_model -p 'test_*.py' -v
```

`run.py --output /path/to/new/results` writes to a separate results directory. All baseline, train, validation, and test series restart from $100,000 per experiment. The daily ledger contains its prior-session cash anchor. The returns panel begins with the first subsequent session's cash carry and initial execution cost. The end value marks open holdings at the final close. Using a different vintage, calendar, signal timing, entry date, or liquidation convention can change results.

## Strategy rules

A weekly or monthly signal uses the first observed session close in its week or month. Its earliest simulated execution is the next session close. A newly funded period initializes from the latest scheduled allocation available at its anchor. For each rule the full ticker list, parameter values and eligible short instruments live in protocol.json. The independent accounts model simultaneous exposures where a strategy calls for them.

| IDs | Decisions |
|---|---|
| cash, spy, qqq, tqqq, value, growth | Accrue the lagged three-month Treasury yield or enter the named ETF once. Value uses IWD and growth uses IWF. |
| trend100m, trend150m, trend200m, trend200w | Own SPY above its trailing simple moving average. Otherwise hold cash. |
| inverse_regime, conditional_hedge | The inverse rule switches between SPY and SH at the monthly 200-day trend signal. The conditional hedge holds QQQ and targets a 50% NAV SPY short when SPY is below the average. |
| relative_momentum, style_rotation | Hold the highest trailing 126-session total-return ETF among SPY/QQQ/IEF/GLD or IWD/IWF. No absolute-return floor. |
| style_spread | Allocate +50% NAV to the leading style and −50% to the laggard. Dollar neutrality at rebalance leaves residual market beta. |
| multi_trend | Each of four assets gets up to 25% NAV, scaled by the fraction of positive 63-, 126-, and 252-session trailing returns. Unallocated weight accrues cash. |
| equal_weight, inverse_vol | Equal weight or inverse trailing 63-session volatility in SPY, IEF, and GLD. Inverse volatility does not equalize risk contributions when correlations differ. |
| blend | Jointly target 50% of the 200-day SPY/cash rule and 50% of the three-asset inverse-volatility allocation. Costs apply to the resulting net trades. |
| reversion | A simple two-session gain/loss RSI enters SPY below 10, exits above 70, and retains its state between crossings. |
| pairs | Standardize the QQQ/SPY log-price ratio against its trailing 63-session mean and standard deviation. Fade excursions beyond ±1.5 with two opposite 50% legs and exit at a zero crossing. This tests relative value without assuming cointegration. |
| vol_target, vol_target_15x | Set weekly SPY weight to 12% divided by trailing annualized 63-day volatility, capped at 1× or 1.5×. |
| spy_reset_1x, spy_reset_15x, spy_reset_2x | Submit a new exposure target daily. Financing applies to negative free cash and weights drift with next-close execution. |
| drawdown_guard | Each week, target 50% SPY when it closes at least 10% below its trailing 126-session high and 100% otherwise. |

## Result files and units

- `results/{train,validation,test}/metrics.csv` contains one row per strategy. All return, cost-rate, weight and risk numbers are decimal fractions unless the column says USD or days. Drawdown, VaR and CVaR are loss magnitudes. Returns and alpha retain their signs. Cash-relative Sharpe and Sortino use realized daily cash carry. Alpha is an annualized arithmetic intercept on the SPY excess return. More detailed factor attribution uses the French library's own risk-free series.
- Each of those directories includes daily net returns, marked NAV and weights, simulated executions, closed FIFO lots, monthly and annual returns, market episodes and skipped candidates. Delta returns against every eligible benchmark use identical start/end sessions. A trailing lot is open at the study end. Win rate, profit factor, holding period and expectancy describe matched FIFO lots. A partial close creates a lot match. Those statistics can differ from the experience of an investor treating a continuous position as one trade.
- Turnover sums the absolute notional of both purchases and sales divided by prior NAV, then annualizes the sum. A buy-and-hold position incurs entry turnover and entry friction. Net return already includes embedded fund expenses, simulated fees, half-spread, slippage, financing, short borrow and positive cash carry. Modeled means are session-weighted. Annual compounding uses elapsed calendar time. Annualized daily risk uses 252 sessions. Weekly and monthly losses use calendar buckets including boundary fragments.
- Drawdown recovery includes the start peak date, trough, and full-recovery date when observed. `dd_underwater_calendar_days` is peak-to-recovery, censored at period end if still underwater. `dd_trough_to_recovery_days` is missing for an unrecovered drawdown. A blank ratio denotes a zero/undefined denominator or an empty matched-trade set. The capital-efficiency measure divides CAGR above cash by mean gross exposure. TQQQ gets 3× look-through exposure for this denominator. Maintenance utilization is a portfolio financing convention, not the embedded risk inside a fund.
- `results/selection.json` records dated expanding-window choices and the validation-frozen rule. `results/walk_forward/` contains one continuous strategy account for validation with actual simulated switching capability. `results/train/tqqq_overlap.csv` and `results/tqqq_history/` compare after TQQQ's first usable close. Its mechanical 3× QQQ daily path excludes fees, financing and tracking differences and is a theoretical reference.
- `results/test/` also contains the return correlation matrix, return/risk frontiers, paired block-bootstrap intervals and familywise one-sided p-values, incremental leverage tables, and adverse-friction/zero-short-availability comparisons. The `worst_static_shock` column applies the simultaneous signed asset shocks in protocol.json to each day's close holdings. The squeeze assumes every held short rises 50% with other assets flat. These are deterministic loss estimates on the sampled positions. They do not estimate event probabilities.
- `supplement/results/` contains same-date historical Cboe index comparisons and six-factor attribution. The exposure-control table compares the two diversified portfolios with SPY/cash weights estimated from validation. It is a post-hoc diagnostic. `options_model/` is a separate theoretical contract exercise. Only actual ETF market history enters the main comparisons. Publication vintages, limits of auction pricing, hypothetical margin and short terms, ETF selection bias, and restrictions on executable options claims are discussed in the linked reports.
