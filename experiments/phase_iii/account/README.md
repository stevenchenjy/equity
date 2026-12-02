# Actual Equity account reconstruction

One brokerage account has enough evidence to reconstruct **42 daily closing valuations in two noncontiguous windows**. Eight timestamped broker valuations give six directly observed intervals. Five have no external cash flow and permit exact holding-period time-weighted and money-weighted returns between the displayed valuations. The sixth has a dated deposit and permits a date-based money-weighted return. Three intervals, collectively spanning November 17–23, align with the same exchange closes as the SPY total-return benchmark. The second account's transaction details, dated balances and external transfers were unavailable. Whole-household returns and investment-process alpha remain unmeasured. [Aggregate coverage](coverage.json)

The complete private investor report is **ACCOUNT_REPORT.md** in the local evidence directory named **phase-iii-account-20261201.local**, a sibling of the research worktree. It shows the broker NAVs, flows, P&L, TWR, MWR, benchmark differences, holdings exposure and reconciliation discrepancies. The private daily, holdings, snapshots, observed_intervals, realized_round_trips and marked_windows CSVs contain the supporting values. The research branch contains only the reconstruction code, aggregate coverage and simulated cohort statistics.

## What could be recovered

| Evidence | Coverage | Result |
|---|---|---|
| September broker all-activity view | 23 signed rows, September 2–24, 2026 | Sixteen complete share-and-cash valuations at public session closes and two flat-to-flat realized trade segments. A sale separates two of three September 24 intraday and evening account observations. |
| October/November account activity | Four overlapping extracts with 63, 66, 20 and 26 displayed rows | The content-checked overlap register contains 86 distinct records from October 19–November 23. Twenty-six complete public-close valuations and 13 flat-to-flat segments. |
| After-close accounts | September 24 and November 17, 18, 22 and 23 | All five share inventories and cash/sweep balances match the reconstructed closing balances to display precision. Public-mark NAV differs from broker NAV by at most 1.335 basis points. The weekend screenshot uses the preceding Friday close. |
| Premarket account and dated deposit | November 9–17 | The interval admits observed dollar P&L net of the deposit and a dated MWR. The start includes extended-hours activity. Valuation immediately before the deposit is missing. |
| Incomplete manual and second-account records | Manual ledger, household observation references, November 30 selected terminal trade confirmations | Confirmed fills establish those individual trades. Selected fills and planning estimates alone cannot establish independent NAV, continuous activity, or inter-account transfers. |

The inventory covered the maintained source checkout, authoritative runtime's private positions, manual snapshots, historical versions, complete statement receipts, current execution register and journal, retained owner-requested captures, household source observations, and the Equity audit workspace. Desktop, Documents and Downloads were also checked for plausible broker statements, OFX/QFX/QIF files, CSV exports and relevant archives. The downloaded Equity audit ZIP contained software and strategy audit evidence. The production performance observation stream contains one canonical intraday NAV record. The additional dated observations came from original retained source captures. Current local snapshots, duplicate backups, research recommendations, buying power, pending orders and planning capital were assessed separately.

## Valuation and reconciliation

The procedure starts at each window's observed ending shares and **cash plus sweep**. It reverses signed trades, dated external bank movements, dividends and interest to reconstruct each prior closing inventory. Internal sweep deposits, withdrawals and cash-fund reinvestment move assets within the same cash sleeve. Deduplicating overlapping statement windows reuses the maintained register logic, verifies its byte-for-byte equality against the private canonical register, and verifies each retained window's SHA-256. The code checks for negative shares, mismatched reported NAV, and each post-close share/cash discrepancy. Premarket and intraday snapshots use their observed holdings at that instant and are shown separately.

For each session, marked NAV equals trade-date cash plus shares times raw, as-traded public closes. Cash movements already include broker-displayed net trade amounts. Adjusted stock prices would double-count any separately recorded cash dividend. The first source is the retained market-close ledger, followed by retained as-traded daily bars and a privately pinned extract of individually requested public Yahoo charts for gaps. The chart data included zero splits for the 20 queried securities over the capture. Gross exposure is stock market value divided by NAV, with per-security quantities, marks and weights in the private holdings ledger. Positive cash, securities and any unsettled proceeds are counted once through broker cash plus sweep.

Date-to-date P&L is ending NAV less beginning NAV and net external contributions. On a flow-free interval, TWR and holding-period MWR equal the NAV ratio minus one. With dated contributions, the annual XIRR solves for zero present value of the initial outlay, later contributions and terminal value. The report converts that rate to the actual window length. Public-close returns on deposit dates have no exact TWR without another valuation at the transfer time. Thirty-six flow-free public-mark daily returns are available across the two windows. The comparison uses the frozen SPY adjusted-close total return on the same closing dates. Source timestamps and closing-market differences remain visible.

The private ledger computes realized net trade P&L for 15 observed flat-to-flat position segments. Partial exits of pre-existing positions need opening tax-lot basis and disposition instructions for a complete tax-realized result. At each broker snapshot, reported holdings value minus reported cost supplies unrealized P&L. Observed P&L less the change in unrealized P&L is also tabulated. Income, wash-sale basis adjustments, and the broker's fee allocation can affect that residual.

## Direct comparison with experimental strategies

The private strategy comparison covers the three close-aligned broker intervals and the combined November 17–23 window. The four sessions are compared against six published net paths from the Phase III leaderboard: the frozen 26% Nasdaq sleeve, its static exposure control, the distribution-yield stock portfolio, the equal-weight stock universe, the unleveraged three-asset defensive benchmark and SPY. Each account held its published exposure at the opening close. The short window cannot identify persistent relative performance. The two intraday September intervals and the flow-bearing November interval have no synchronous close-to-close comparison.

For the two longer public-marked windows, a second test starts every comparator at the actual opening marked NAV and applies every later dated external flow. Two scenarios fund each portfolio before or after the day's close-to-close return. The resulting ending wealth, P&L difference, period MWR, and separate underlying strategy TWR are reported for each of 24 cases. Account values and comparator results remain in the private STRATEGY_COMPARISON.md report linked from ACCOUNT_REPORT.md. [Reproduction code](compare_portfolios.py) · [Common experimental returns](../results/observed_2026/daily_returns.csv.gz)

## Historical testability of the Equity process

The local archive contains dated recommendations, input evidence and publish attempts. A delivery entry proves a workflow event. A completed fill must have independent execution evidence. The 278-row delivery register includes retries and unknown outcomes, and the manual order register has 43 filled and one cancelled row at the audited vintage. Linking recommendations with confidence requires the original timestamp, version, instrument, order condition, expiry, cancellation, partial fills and intervention history. Rebuilding an earlier discretionary decision solely from a current score would introduce hindsight.

One archived research component supports an empirical replay. Through November 30 it recorded 1,418 timestamped momentum observations and 1,246 outcomes. The full hash chain validates. Of 1,053 matured, eligible outcomes, the breakout-only rule had 15 modeled entries and 34 skipped triggers. The volume-confirmed rule had three modeled entries and one skipped trigger. Their mean per-entry net returns at 25 basis points per side were −4.37% and −6.42%. The canonical selection had two candidates requiring an unspecified entry implementation and the tactical cohort had zero selected candidates. Another 193 outcomes required a corporate-action or correction review, and 172 observations had no recorded outcome by the cutoff. Per-entry results overlap, have no funded allocation, and measure a narrow research rule. Rebuilding those returns from archived entry/exit fields verifies their arithmetic. [Archived shadow cohort counts and results](archived_shadow_cohorts.csv)

## Remaining evidence needed from the owner

A whole-household comparator requires account-wide statements for each brokerage covering identical start/end dates, daily net liquidation values, and complete signed activity including external transfers, cross-account transfers, cash distributions, fees, interest, corporate actions and settlements. An export with transaction and settlement dates, quantities, fills, net amounts, tax lots and broker cost basis would resolve the gap between September 24 and October 19 and the period following November 23. Dated values immediately before external transfers would support exact TWR at those boundaries. Complete second-account activity and dated valuations are necessary to eliminate inter-account transfers when consolidating. These can be supplied as local exports without brokerage access.

## Reproduce locally

Run from this directory. The first run writes private data into a mode-0700 directory outside all Git worktrees. It pins the consumed source bytes and fetches public closes by symbol. Research accounts have no route to execution.

```sh
private="$HOME/Documents/equity/phase-iii-account-20261201.local"
python3 reconstruct.py --runtime "$HOME/LocalRuntime/equity" --workspace "$HOME/Documents/equity" --private-output "$private" --pin-private-inputs --fetch-public-closes
python3 archive_check.py --runtime "$private/evidence/runtime" --private-output "$private"
python3 compare_portfolios.py --private-output "$private"
python3 private_report.py --private-output "$private"
python3 coverage_report.py --private-input "$private" --output coverage.json --cohorts archived_shadow_cohorts.csv
python3 -m unittest -v test_reconstruct
```

On the audited machine, the snapshot already exists. A network-free repeat uses the command below and the archive, comparison, private reporting, coverage and test commands above. The source manifest covers 26 private inputs. The supplemental quote CSV has a separate checksum and receipt for every source response. The fresh quote download uses curl_cffi. The offline reconstruction requires Python and pandas.

```sh
python3 reconstruct.py --runtime "$private/evidence/runtime" --workspace "$private/evidence/workspace" --private-output "$private"
```
