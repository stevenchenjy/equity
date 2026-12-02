# Phase III research and reproduction

[Decision report](REPORT.md) · [Hypothesis registry](hypotheses.csv) · [Evidence review](LITERATURE.md) · [Failed and deferred experiments](FAILED.md) · [Live shadow study guide](forward/README.md)

This research branch descends from `60fa457c`. The prospective specification was committed at `bec14263` on December 1, 2026, after the US close. The retrospective rotation and pair grids were committed at `c600f78c`. The stock study publishes its primary protocol and the registration sequence for its secondary experiments. The cutoff for all historical return comparisons is November 30, 2026. The forward collector alone uses later observations, beginning with its December 1 cash anchor.

## Offline reproduction

Run these commands from the repository root in a separate worktree if you want to preserve the published outputs. Python 3.12 with NumPy 1.26.4, pandas 2.3.3, Matplotlib 3.10.9 and openpyxl 3.1.5 supports the public studies. The original machine also has Python 3.13.2 with those numerical packages. Source retrieval is optional. The normal commands read pinned inputs. They do not submit orders or install a scheduler.

```sh
python3.12 -m venv /tmp/equity-phase-iii-venv
source /tmp/equity-phase-iii-venv/bin/activate
python -m pip install -r experiments/multi_strategy/requirements.txt openpyxl==3.1.5
cd experiments/phase_iii
python evidence/parent_inventory.py
python rotation/study.py
python rotation/continuity.py
python pairs/study.py
python events/sources.py
python events/study.py
python derivatives/sources.py
python derivatives/study.py
(
  cd stocks
  python sources.py
  python accounts.py
  python inference.py
  python filing_events.py
  python valuation.py
  python quote_audit.py
  python income_audit.py
  python -m unittest -v test_stocks
)
(
  cd concentration
  python alternatives.py
  python event_audit.py
  python make_figure.py
  python -m unittest -v test_concentration
)
python implementation/study.py
python leaderboard.py
python figures.py
python -m unittest discover -v
python -m unittest discover -s forward -v
python -m unittest discover -s account -v
```

The gold sponsor workbook is privately retained on the audited machine because redistribution is restricted. On another machine, supply an authorized copy or use the sponsor-download command in the concentration guide. The free source’s normalized 206-row digest identifies whether the event window still agrees with the audited vintage. The private account reproduction additionally requires the pinned broker evidence and public-close cache. Those files and investor-level returns stay outside the Git branch. The reconciliation guide has independent offline commands, source counts and the missing-record list. [Gold source and reproduction](concentration/README.md) · [Account reproduction](account/README.md)

The rotation, pair, 8-K, derivative, implementation and aggregate commands accept `--out /path/to/results`. The stock commands use `--output`. A comparison against the historical output requires the same pinned inputs. Scripts that combine modules read the upstream results in their standard locations. To reproduce the entire dependency chain in isolation, run it in a fresh research worktree. Package-level tests can be run separately from the study as shown above. The existing repository regression suite runs from the repository root with `python3 -m unittest discover -s 09_scripts/equity_research/tests`.

## Reproduction results

A fresh Python 3.12.6 environment replayed the published studies from a detached checkout of `f98b9af4` using the archived market inputs and an explicitly supplied copy of the issuer workbook. All 47 stock-selection outputs, 15 rotation outputs, 12 pair outputs, eight filing-event outputs and six stock-implementation outputs matched the published files byte for byte. All three leaderboard windows recovered the same strategies, classifications and frontier memberships. The maximum absolute numerical difference across their tables and the risk-matching table was below 1.1 × 10⁻¹² in the reported units. Both aggregate PNGs were byte-identical. A separate replay using the original Python 3.13.2 environment also reproduced the seven derivatives outputs and all 18 aggregate outputs byte for byte.

All 34 Phase III tests passed, including the hash check against the privately archived sponsor workbook. The existing application suite ran 2,255 tests with one skip and zero failures. These checks cover the historical results, the recorded opening state and the collector’s behavior on test data. Real forward performance will first be measurable after the December 2 session.

## Where to find the evidence

| Question | Files |
|---|---|
| How can a single day help the fast rule without being a winning day for it? | [All leave-one-out returns and contemporaneous controls](rotation/results/leave_one_out.csv.gz), [best 1/3/5/10 days](rotation/results/best_days.csv), [recomputed flat-market counterfactual and alternative implementations](rotation/results/accounts.csv) |
| Did the scaled rule reproduce the Phase II account? | [229 daily returns](rotation/results/recent_returns.csv.gz), [dated fills](rotation/results/executions.csv.gz), [opened and closed FIFO positions](rotation/results/trade_lots.csv.gz), [terminal P&L including cash and fees](rotation/results/pnl_reconciliation.csv), [regression test](test_phase_iii.py) |
| What do historical splits and multiple testing say? | [Nasdaq DSR](rotation/results/dsr.csv), [CSCV splits](rotation/results/pbo.csv), [block bootstrap](rotation/results/bootstrap.csv), [annual pair selections](pairs/results/walk_forward.csv), [stock nested results](stocks/results/nested_selection.csv), [all 16 stock comparisons](stocks/results/all_16_uncertainty.csv) |
| Can actual stock selection be measured without today's index constituent list? | [Dated roster, fundamentals, selection methods and missing inputs](stocks/README.md), [ranks and decision-day data](stocks/results/signals.csv.gz), [stock weights](stocks/results/positions.csv.gz), [trade-level data](stocks/results/trades.csv.gz) |
| Which event and relative-value cases were actually run? | [8-K sources and accession-level metadata](events/data/manifest.json), [filing decision clocks](events/results/scored_events.csv), [bank event fills](events/results/executions.csv.gz), [all 28 pair formation distances by year](pairs/results/formation.csv), [state changes](pairs/results/events.csv), [pair executions](pairs/results/executions.csv.gz) |
| How much do funding, hedging and options change the result? | [Stock implementation matrix](implementation/results/comparison.csv), [dated hedge sizes](implementation/results/decision_hedges.csv), [public Cboe receipts](derivatives/data/manifest.json), [actual common index dates](derivatives/results/coverage.csv), [hypothetical spread outcomes](derivatives/results/theoretical_spreads.csv) |
| Can the earlier gold loss and the actual account be reconciled? | [Gold prices, weights, correlations and alternatives](concentration/README.md), [account coverage and records needed](account/README.md), [dated recommendation cohorts](account/archived_shadow_cohorts.csv) |
| Which return and risk combinations were observed? | [2022–25](results/observed_2022_25/leaderboard.csv), [January–November 2026](results/observed_2026/leaderboard.csv), [all portfolios carried into 2026](results/observed_2026_carry_in/leaderboard.csv), [prefit risk matches](results/2026_prefit_controls.csv), [frontier dimensions](results/observed_2026/frontier.csv) |
| Is forward collection actually active? | [Operating guide](forward/README.md), [registration](forward/specification.json), [activation receipt](forward/receipts/activation.json), [opening record](forward/receipts/initial/ledger/2026-12-01.json) |

## Definitions and comparison limits

**Day influence.** Removing a realized return divides terminal wealth by that day’s growth factor. The comparable benchmark loses the same date. Removing the best days chooses them separately for each portfolio. Removing the October 30 underlying shock instead rebases all three fund price paths from that close, reruns the signals and trades and charges the resulting costs. These ask different questions. A delayed signal is shifted one or two additional sessions before the normal next-close execution.

**Bootstrap, DSR and PBO.** Block tests resample synchronized return differences to keep contemporaneous market shocks and short-range serial dependence. The rotation comparison uses a weekly QQQ/cash control at the same capital fraction. Its family contains the three main lookbacks and six neighbors. DSR estimates the probability that daily excess Sharpe exceeds an expected maximum under the chosen trial-count and Sharpe-dispersion assumptions. It includes skew and kurtosis, and does not correct serial dependence on its own. The 52-trial calculation is a sensitivity estimate. Highly correlated nearby windows are not 52 independent experiments. PBO selects from eight contiguous blocks in all 70 four-versus-four partitions, with average ranks for ties. It counts the rate at which a training winner finishes at or below the complementary sample’s median. Some complementary observations precede the training observations. Annual nested results, prospective signals and these symmetric splits have distinct interpretations. [Statistical implementation](shared.py)

**Risk matching.** The aggregate panel fits separate nearest-volatility and nearest-beta SPY/cash controls on 2025 closes. Eligible monthly SPY targets range from zero to 300% in ten-point increments. The control at 100% is a monthly SPY account. The nearest match may be imperfect, particularly when realized betas change or the target lies below zero. The output shows fitted and realized quantities and the 2026 outcome of each control. Factor regressions use annualized arithmetic intercepts and five-lag Newey–West intervals on overlapping daily excess returns. French factors are a modern research vintage. Factors stop on September 30, 2026. Stock-sector attribution and matched comparator results are in the stock study.

**Leaderboard and frontier.** Each row provides cumulative and annualized growth, cash-relative ratios, tail loss, costs normalized by prior NAV, gross/net exposure, largest-position weight, correlation, six-factor exposures and uncertainty. Capital efficiency divides CAGR above cash by average absolute look-through exposure, counting 3× for TQQQ and SQQQ. The capital frontier ranks return against that exposure. Neither measure captures every margin or short-borrow constraint. Pareto membership uses finite-sample dominance on one risk measure at a time. Recent annualized growth extrapolates eleven observed months. Cash and other zero-risk denominators have blank ratios. The nested stock selector starts in 2024 and has a separate result series. The options index study excludes three historical sessions absent from its source intersection and never fabricates a quote. The four-session actual-account comparison has its own clock and benchmark values.

**Market capacity.** Hypothetical $100,000 accounts assume fractional next-close execution. Recorded volume and multi-source adjusted marks support price checks, but do not establish auction depth or the ability to fill every name, spread or short. Primary stocks use five basis points per side, with twenty basis points and higher borrowing charges in sensitivity runs. Rotation uses the Phase II 2.5-basis-point base and 15-basis-point adverse frictions. Holding a properly funded inverse ETF, financing the underlying, and shorting it have different settlement, collateral and tracking behavior. Position-level option chains and locates remain unavailable.
