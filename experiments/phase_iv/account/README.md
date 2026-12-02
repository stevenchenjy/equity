# Actual account performance and evidence coverage

Phase IV retained **all 42 Phase III public-close valuations** and all 13 original private reports and ledgers byte for byte. Six more timestamped broker valuations satisfy the cash-plus-holdings identity for the primary USD account. The archive now contains 14 observed valuations, nine adjacent intervals with verified flow coverage, seven exact holding-period time-weighted returns and nine money-weighted returns. Three intervals also support a directly aligned SPY comparison. The second account still lacks independently dated complete valuations and activity. There is no measured household return or account alpha estimate. [Aggregate results](coverage.json) · [Phase III reconciliation and strategy comparisons](../../phase_iii/account/README.md)

| Measurement at the December 1, 2026 research cutoff | Coverage |
|---|---:|
| Phase III public-close marked sessions, September 2–24 and October 19–November 23 | 42 |
| Original broker observations | 8 |
| Additional broker observations | 6 |
| Adjacent intervals between observed valuations | 13 |
| Intervals with independently covered external cash flows | 9 |
| Exact TWR / dated MWR | 7 / 9 |
| Intervals with insufficient flow evidence | 4 |
| Combined-account intervals | 0 |
| Inputs pending source reconciliation | 0 |

The six additional observations come from September 28, October 30, November 8, November 9, November 30 and December 1. September 28, November 9 and December 1 are intraday. The November 8 weekend statement uses marks from the preceding exchange session. Two of the new post-close observations overlap Phase III's marked windows. Their detailed share quantities, trade-date cash and marked NAV agree with the reconstruction within a cent. November 30 adds a later observed after-close valuation. December 1 supplies an intraday checkpoint. Complete intervening cash-flow activity is still required to measure a return across the late-November gap. Source timestamps refer to the underlying brokerage display. The collector's own capture time is recorded separately.

The maintained local source, private runtime, previously audited brokerage and owner-requested captures, original private archive and local export directories were checked. No new brokerage access was used. The canonical performance stream, overlapping all-activity receipts and separately retained household observations were compared by content digest. Separate UI observations on November 9 were one minute apart. The 14:55 holdings table supplies a self-consistent NAV, cash and position vector at that timestamp. The 14:56 balances page has a different marking time. The secondary brokerage's retained records still lack an independently verified account-data timestamp and complete activity.

## Calculations and reconciliation

- **NAV and exposure.** A complete broker snapshot must tie signed position market values and cash including sweeps to the reported NAV within two cents. Gross exposure sums absolute market values and divides by NAV. Net exposure uses signed values. A NAV-only source leaves gross exposure unknown. Missing cash-flow coverage leaves the standalone NAV visible.
- **Flows and P&L.** Each connected interval requires a certified, continuous all-flow window. Its dated flow IDs must match the available flow register. External account flows are excluded from economic P&L, calculated as ending NAV less beginning NAV and net contributions. All-activity imports admit signed bank movements and exclude internal cash sweeps, trading proceeds, dividends and interest. New transaction types need source review. A new statement contributes completed dates only. An intraday capture does not establish the rest of that day's activity.
- **TWR and MWR.** A flow-free interval earns its NAV ratio minus one. With external flows, exact TWR chains the returns from the opening valuation to each independently timed pre-flow NAV, then from the post-flow balance to the next valuation. Missing pre-flow NAV or ordering leaves TWR blank. MWR solves the discounted investor-cash-flow equation and is reported for the actual holding period. Timestamped flows use elapsed time. Date-only records use calendar dates. Non-conventional flows with multiple sign reversals or without a verified unique root in the supported numerical range leave MWR blank.
- **Realized and unrealized P&L.** A broker's signed market value minus its reported basis supplies unrealized P&L when each holding has a basis. The 15 independently reconstructible Phase III flat-to-flat trade segments remain in the private ledger. New period realized P&L is the change in an explicitly supplied cumulative realized series only where the account and basis identity match at both endpoints. A basis change, wash-sale adjustment or open partial lot requires broker tax-lot evidence.
- **Benchmark.** SPY uses the Phase II adjusted-close total-return series. A dated extension must link to the preceding verified level on the same basis. Comparisons use exact after-close endpoints, or an observed preceding Friday for weekend statements within an available benchmark calendar. Intraday observations retain their original clock. Missing dates, fees or transfers never become a zero-return placeholder.
- **Combined accounts.** Both named accounts must have aligned endpoint snapshots and verified flow coverage. Internal transfers require two opposite, equal-value USD legs with one explicit transfer reference across different accounts. A transfer recorded by only one brokerage or an account-level deposit of unknown household origin leaves consolidated performance unresolved. Exact household TWR after a household-external contribution requires a household pre-flow valuation. Both sides of an in-transit transfer must fall inside the interval. [Calculation code](measurement.py) · [Tests](test_account_iv.py)

These observations describe actual balances in one account. A four-session comparison against experimental portfolios was already recovered in Phase III. It remains available privately. The additional valuations do not establish a repeatable investment advantage.

## Ongoing collection

A dedicated user-domain LaunchAgent runs at **21:25 local time daily** and on loading. The installed worker uses the Python standard library. It reads existing authorized local files and an optional private inbox. It has no network or brokerage interface. The private SQLite database retains source bytes, SHA-256 identities, capture timestamps, accepted facts, any rejected input and an invocation log. Each candidate uses a database savepoint. A malformed or conflicting candidate remains pending private review while unrelated valid inputs can progress. A process interruption leaves the last committed state intact. Repeated captures are idempotent. Normalized account data, supporting documents and reports remain outside all Git worktrees. [Collector](capture.py) · [Read-only source adapters](sources.py) · [Agent installer](install_agent.py)

The service is named `org.equity.research.local-account-evidence-v1`. Its deployed version is stored in a content-addressed release directory under the private state root. It was bootstrapped and exercised through the actual macOS user launch domain. The process ran successfully without adding duplicate evidence. This job reads retained observations. It cannot obtain a fresh brokerage valuation when nobody has supplied one. The user session must be active and the evidence volume available for collection. A subsequent invocation scans the retained files again. The daily schedule uses the Mac's local timezone.

The private state root is **~/Library/Application Support/EquityAccountResearch**. Its `ACCOUNT_REPORT.md`, `observations.json`, `intervals.json`, `combined.json`, `combined_snapshots.json` and `additional_crosschecks.json` contain the detailed account results. The `phase_iii` subdirectory preserves the original research outputs. The frozen December 1 checkpoint and its digest are under `vintages/`. The state directory has owner-only permissions. The export committed here contains coverage counts only.

## Reproduce

Run from `experiments/phase_iv/account`. On the audited machine this command re-reads the private state, verifies the archived Phase III source and artifact digests, and regenerates the reports without querying the brokerage or polling the runtime.

```sh
state="$HOME/Library/Application Support/EquityAccountResearch"
python3 capture.py --state "$state" --report-only
python3 -m unittest -v test_account_iv
```

To reproduce the original Phase IV vintage without later local additions, restore its verified checkpoint into a new owner-only directory. The rebuilt five main private reports, including the account presentation, were compared against the original. All 13 retained Phase III output files were independently compared with their originals.

```sh
replay="$(mktemp -d)"
python3 capture.py --state "$replay" --from-vintage "$state/vintages/2026-12-01.sqlite3"
```

To initialize on another authorized local installation, the Phase III private archive, the maintained evidence directory and the public Phase II reference market panel are required. The command supports `--runtime` for an alternate local directory. Seeding is a one-time operation.

```sh
python3 capture.py --state "$state" --seed "$HOME/Documents/equity/phase-iii-account-20261201.local" --benchmark-prices ../../phase_ii/data/prices.csv.gz
python3 install_agent.py --state "$state"
launchctl print "gui/$(id -u)/org.equity.research.local-account-evidence-v1"
```

An ordinary manual capture is `python3 capture.py --state "$state"`. A one-time protected vintage is created with `--freeze-vintage YYYY-MM-DD`. An existing vintage is retained. Re-running the capture with `--public-summary /path/to/coverage.json` intentionally produces the same aggregate-only schema. The scheduler never writes the shared report.

## Inputs still needed

1. Complete primary-account activity, including deposits, withdrawals, transfers, fees, cash distributions, settlements and corporate actions, for September 24–October 19 and from November 23 onward. The current snapshots and selected confirmed fills do not establish exhaustive flows in those gaps.
2. Matching primary- and secondary-account statements containing independent dated total equity, actual cash/sweep, all holdings, and consecutive full activity. Cross-account movements need a shared reference and both settlement legs. The secondary account's displayed partial holdings and undated account details cannot supply a household baseline.
3. Timestamped pre-flow valuations for exact TWR on external-flow dates. Dollar P&L and MWR can still be measured with complete dated flows and endpoint NAVs.
4. Opening tax lots, disposals, basis adjustments, transfers and itemized fees for full realized P&L. A consistent cumulative broker realized-basis series can cover later intervals. Same-clock closes or a suitable intraday total-return comparator would extend benchmark comparisons.

Local exports can be added to the protected inbox. The source file and normalized packet are both retained with their digest. [Private packet contract](PACKETS.md)
