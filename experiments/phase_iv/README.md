# Phase IV reproduction and evidence

[Decision report](REPORT.md) · [Hypotheses and failed experiments](REGISTRY.md) · [Machine-readable Phase IV registry](evidence/phase_iv_registry.csv) · [Historical evidence inventory](evidence/previous_evidence.csv)

This isolated research branch starts from `cde8f56a`. The Nasdaq attribution and checkpoint interpretation were registered in `ea389cd4`. The independent yield family and execution scenarios were registered in `ba561ac5`. The annual risk-matching sensitivity in `d86cbfcb` followed the fixed-weight historical comparison. No future trading session enters the historical tables. The yield panels are new historical datasets with an overlapping calendar period. Historical option and broker fills are absent from the theoretical execution cases.

## Reproduce the studies

The pinned data support offline replay. A separate checkout used Python 3.12.6 with NumPy 1.26.4, pandas 2.3.3, Matplotlib 3.10.9 and openpyxl 3.1.5. The original Nasdaq service runs on Python 3.13.2. The account measurement and mock broker have no live brokerage route. Run the commands from this directory in a separate checkout to preserve the delivered files. Release verification checks the immutable dependencies inherited from Phases I–III.

```sh
python3 evidence/baseline.py
python3 rotation/study.py
python3 rotation/annual_controls.py
python3 rotation/figure.py
python3 execution/study.py
python3 execution/figure.py
(
  cd yield_study
  python3 japan.py
  python3 published.py
  python3 mechanism.py
  python3 figure.py
)
for section in rotation forward execution account yield_study; do
  python3 -m unittest discover -s "$section" -v || exit 1
done
python3 -m unittest discover -v
```

The yield replay uses the protected historical source cache on the audited machine. To use a different location, set `EQUITY_YIELD_CACHE` to the authorized cache directory. Its manifests identify the original inputs. The source-specific guide explains restoration, restrictions and changed vendor vintages. Private account replay uses the dated database and archive of retained source bytes. The user-facing account coverage in the Git tree contains aggregate evidence counts only. [Yield sources and offline verification](yield_study/README.md) · [Private archive replay and owner requirements](account/README.md)

The operating audit is a dated snapshot of two local schedulers. Historical simulations and unit tests do not install jobs. On the running Mac, `python3 forward/audit.py` reads the current collector and witness. A new report date will give a different timestamp and may include additional real sessions. The account guide explains how to restore the original December 1 vintage into a temporary private directory. [Shadow operation and failure recovery](forward/README.md)

## Verification results

A detached checkout of `a7b24bb5` independently reproduced all **52 result files byte for byte** using the archived inputs. These comprised 14 rotation outputs, 10 execution outputs and 28 yield outputs, including the three static figures. All 37 Phase IV tests passed in that checkout. An independent restore of the protected account vintage reproduced seven private reports and ledgers and preserved the 13 original Phase III files. The 93 prior research tests passed. The existing application suite ran 2,255 tests with zero failures and one skip.

The independent Nasdaq witness executed from system cron at 11:47 p.m. Eastern on December 1. Its receipt matched the final code hash and the original ledger head. The independently scheduled local account collector also exited successfully. The static production-state guard and active display-name checks passed. The production and maintained `main` checkouts stayed at `0b68725d`. Everything under `experiments/phase_iv` was delivered locally on the research branch. [Service evidence](forward/operational_receipt.json) · [Private-data verification and coverage](account/README.md)

## Where to find the outputs

| Question | Results |
|---|---|
| How much Nasdaq profit came from exposure, leverage, timing, interest or fees? | [Daily dollar attribution](rotation/results/daily_attribution.csv.gz) · [Alternative signed-exposure bridge](rotation/results/exposure_timing.csv) · [Volatility and tracking](rotation/results/states_and_volatility.csv) |
| What do matched comparisons say? | [Same-date deletions](rotation/results/best_days.csv) · [Weekly closing-price forecasts](rotation/results/weekly_calls.csv) · [Annual controls and costs](rotation/results/annual_controls.csv) |
| Which yield result replicated? | [Three registered tests](yield_study/results/primary_tests.csv) · [Japanese monthly portfolio differences](yield_study/results/japan_monthly.csv) · [Factor attribution](yield_study/results/factor_attribution.csv) · [Dow payout definitions](yield_study/results/dow_construction.csv) |
| What does a different instrument actually buy? | [Execution simulator](execution/ledger.py) · [Observed-price replays](execution/results/observed_replay.csv) · [Synthetic risk-budget outcomes](execution/results/loss_matched.csv) · [Official capability matrix](execution/moomoo_matrix.csv) |
| How much actual account evidence is available? | [Coverage](account/coverage.json) · [Document and local input requirements](account/PACKETS.md) |
| Which research questions are still open? | [Evidence and eligibility decisions](REGISTRY.md) · [Original hypothesis and portfolio identities](evidence/historical_registry.csv) |
