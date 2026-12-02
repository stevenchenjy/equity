# Actual account evidence through December 1, 2026

The private replay preserved all **42 independently marked market days**, all **14 observed primary-broker NAVs** and all **13 adjacent observed intervals**. A new scan of authorized local records yielded **zero additional qualifying valuations**. Nine intervals have complete flow accounting and money-weighted returns. Seven have exact time-weighted returns. Three support synchronized SPY comparisons. The earlier 15 completed flat-to-flat trading segments and two broker-to-market close cross-checks remain in the protected evidence archive. The two brokerages still have zero synchronized household valuations. [Public coverage](coverage.json) · [Prior calculations and source reconciliation](../../phase_iv/account/README.md)

## Did recorded recommendations cause the trades?

Of 43 confirmed, applied fills, **40** have no explicit link from the applied feedback journal to a versioned plan or delivered recommendation. **Two** fills name the exact plan ID, version and verified record hash. Both referenced instructions were HOLD. One plan version was recorded after the underlying fill. For the other, the fill record gives the date and omits the execution time. **One** additional fill names a cryptographically verified delivered email version. Its date-only fill leaves the ordering within the day unknown, and an email envelope can contain multiple instructions. These three links identify the records referenced at feedback entry. None establishes that a particular recommendation caused the fill. Recommendation-attributable dollars remain unknown. [Source-link and chronology checks](audit.py)

The private output contains the keyed execution, side, units, price, fee, source reference and chronology. The earlier flat-to-flat ledger gives observed trade P&L where opening and closing inventory could be reconstructed. Establishing realized contribution from a particular recommendation also requires an attributable lot, confirmed fees, the relevant position history and applicable corporate actions. The historical study evaluates subsequent market paths following actual fills separately. [Historical decision-quality analysis](../history/README.md)

## Records that would extend coverage

| Brokerage or measure | Evidence needed |
|---|---|
| Chase primary account | Full consecutive activity from September 24 through October 19 and from November 23 onward, including funding, withdrawals, transfers, fees, splits, distributions and settlement. Provide dated cash/sweep, market values and complete holdings at interval endpoints. Existing intraday and closing snapshots stay usable at their recorded times. |
| Moomoo secondary account | Original, independently dated complete account statements with total equity, cash/sweep, signed holdings, USD treatment or FX marks, and continuous all-activity exports. Partial holdings without an original valuation timestamp leave household NAV unknown. |
| Combined household | Synchronized NAV at both endpoints and identified household-external flows. Provide both legs of every internal transfer with a shared reference, amounts, currencies and settlement clocks. This prevents a transfer between the two accounts from appearing as investment performance. |
| Exact return and benchmark timing | A pre-flow valuation at each external-flow boundary allows exact TWR. Complete dated net flows and endpoint NAV allow MWR and economic P&L. Same-clock exchange closes or a verified matching intraday benchmark allow additional relative-return comparisons. |
| Realized trade and decision attribution | Opening lots, fills with execution clocks, basis corrections, fees and lot dispositions. An explicitly recorded pre-trade decision/plan version and the specific instrument and instruction within its publication support decision-level attribution. |

The existing 21:25 local-time read-only account collector continues to watch authorized sources and the protected inbox. Its job was loaded and its last exit code was zero at verification. Phase V restored the frozen Phase IV vintage into a separate private location and polled local evidence there. Its output includes a private detailed report and machine-readable reconciliations. The historical evaluation requires the existing protected archive, its December 1 vintage and the frozen recommendation evidence. [Existing packet contract](../../phase_iv/account/PACKETS.md)

~~~sh
cd experiments/phase_v/account
python3 audit.py
python3 -m pytest -q test_account_v.py ../../phase_iv/account/test_account_iv.py
~~~

The default command reconstructs outputs offline. A one-time source scan for this vintage was run with the additional option --collect. Later account evidence belongs in a new dated capture. To inspect the existing worker, use the local command below.

~~~sh
launchctl print "gui/$(id -u)/org.equity.research.local-account-evidence-v1"
~~~

The account evidence directory is ~/Library/Application Support/EquityAccountResearch. The Phase V private snapshot is under ~/Documents/equity/.research-data-private/phase-v-decisions-20261202/account.
