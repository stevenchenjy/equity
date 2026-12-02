# Prospective Nasdaq rotation ledger

The frozen 126-session strategy starts on **Wednesday, December 2, 2026**. Commit `bec14263ad312e4f836ae96f5ac3c597c7b09ae3` registered it on December 1 at **10:37:06 p.m. Eastern**, after the regular close and before the next open. The exact allocation, **25.963168314082946%**, comes from Phase II’s dated selection lock at `5f64b4ea`. Both that rule and its size were fixed before Phase II evaluated January–November 2026. Phase III registered the prospective study after those results had been seen. The study counts its first exchange session on December 2. [Registered specification](specification.json) · [Original selection](../../phase_ii/results/locked.json)

| Checkpoint | Scheduled regular-session close | Available after |
|---|---|---|
| 20 sessions | December 30, 2026 | 5:00 p.m. Eastern |
| 60 sessions | March 1, 2027 | 5:00 p.m. Eastern |
| 126 sessions | June 3, 2027 | 5:00 p.m. Eastern |

The dates use the published exchange holiday calendar, including the December 24 early close. A 60-minute buffer follows the scheduled close before the collector admits that session's finalized bars. Exceptional exchange closures would require documented calendar review. [NYSE holidays and trading hours](https://www.nyse.com/trade/hours-calendars)

## Opening evidence

The December 1 inception record contains four dated ETF quote receipts, the Treasury release, the account state, the frozen signal, and its next-close simulated order. The account started with $100,000 of virtual cash. The most recent scheduled decision was Monday, November 30. It called for one third of the strategy allocation in SQQQ, equal to **8.654389438%** of account NAV. The research ledger sealed a simulated $8,654.39 increase eligible for the December 2 close. The remaining intended 91.35% accrues Treasury cash. At activation, **zero prospective sessions, zero simulated fills and zero realized forward returns** were available. All orders throughout this study exist solely as local ledger records. [Sealed inception record](receipts/initial/ledger/2026-12-01.json) · [First scheduler receipt](receipts/activation.json)

## Signal and execution clock

The first trading session of each week is the decision session. At its close, QQQ above its trailing 126-close simple average selects the long regime. Positive 63-session QQQ growth and 21-session annualized daily volatility at or below 25% allocate the frozen sleeve to TQQQ. Other above-average states hold QQQ. Below the average, negative 63-session growth and volatility above 25% allocate one third of the sleeve to SQQQ. All remaining states and unused budget hold cash. The inception allocation follows the previously scheduled state, the same convention as the original Phase II outer-fold account. The implementation verifies the original signal module, ETF grid, selection record, and capital ledger hashes on each invocation. [Rule design](../../phase_ii/SIGNALS.md) · [Frozen execution model](../../multi_strategy/ENGINE.md)

Each account makes decisions using only a prior sealed state. Reductions are in fractional adjusted-price units, increases in committed dollars. The next session's close determines modeled fill units, with the Phase I affordability check, 0.5 bp commission, 1 bp half-spread and 1 bp slippage per side. The previously held units earn the intervening price change. Residual cash earns the latest eligible H.15 three-month Treasury yield with a seven-calendar-day lag and a 15-day observation-age limit. Carry uses ACT/365. QQQ, TQQQ and SQQQ enter via observed total-return prices, so the geared funds' daily resetting and embedded costs enter directly. All five benchmarks use the same clock and cost conventions. They are cash, SPY, QQQ, TQQQ and monthly QQQ sized to the exact frozen allocation with residual cash.

Daily Yahoo chart observations must identify a USD ETF, match the exact two adjacent exchange sessions, and have positive volume, close and adjusted close. The collector chains same-vintage daily adjusted returns onto the immutable previous mark. This avoids artificial P&L from an overnight vendor change in normalization. A distribution-adjusted raw-price consistency check rejects discrepancies above 30 basis points. Each accepted event stores the compressed original public responses, their SHA-256 identities, request URLs, and retrieval times. Dividend, split and capital-gain details remain in the observed responses. The study depends on one public ETF price vendor and published Treasury observations. An approximate closing fill and archived public data do not verify exchange liquidity, brokerage execution or the owner's interest rate.

## Persistent operation and recovery

The separate per-user macOS LaunchAgent `org.equity.research.nasdaq-shadow-v1` runs every 900 seconds and at login. The executable and hashed dependency bundle live under `~/Library/Application Support/EquityNasdaqShadow/releases`. Active records live under its sibling `state` directory, and scheduler output goes to `logs`. The release and state are independent of the working checkout, the production runtime, the account ledger, and the existing monitoring jobs. The recorded `launchctl` verification observed the installed Python process exit successfully after reading the actual inception ledger. [Installed path and job verification](receipts/activation.json)

From this directory the following commands verify the archived initial ledger, inspect the active ledger, run offline tests, and inspect the service in the current user's launchd domain.

```sh
python3 shadow.py verify --state receipts/initial
python3 shadow.py verify
python3 -m unittest -v test_shadow
launchctl print "gui/$(id -u)/org.equity.research.nasdaq-shadow-v1"
```

The host uses Python 3.13 with NumPy 1.26.4, pandas 2.3.3 and curl_cffi 0.15.0. To install the bundled research agent on this macOS host, run `python3 install_agent.py`. It only manages its own job label, virtual records and release directory. To retry collection immediately, use `python3 shadow.py collect`. Read-only verification and offline tests require no network. For historic inception replay, retain its source and ledger directories together. The rest of the project can reproduce the anchor without installing the agent.

The collector validates the chain, replays all records against the frozen inputs, acquires an exclusive writer lock, and appends one session at a time. Content-addressed source bodies and daily records are published atomically without replacing existing files. The high-water record detects a missing suffix and can recover after an interruption between committing a daily record and updating status. Read access and normal file permissions plus the archived opening receipt provide tamper evidence. A host administrator can rewrite local files and their hashes. Independent custody would require an additional witness.

A user needs to be logged in for the LaunchAgent to run. Sleep, network interruptions and vendor delays can postpone collection. The next successful run processes the missing dates in order. A seal after the following scheduled open marks that observation late. Late observations can mark holdings or complete a previously sealed simulated instruction, with an explicit late flag. They cannot create a retrospective decision or order. A permanently missing source or unresolved calendar discrepancy keeps the unverified session pending. The status file exposes the latest record, upcoming collection time, completed count and timely count. The research never substitutes a manufactured return for missing market data.

At each checkpoint the immutable record contains the dated number of timely and late observations, realized net return, excess total return against each benchmark, volatility, cash-relative Sharpe, loss depth, turnover, costs and simulated fill count. Later observations cannot alter an earlier checkpoint. The collector records through the 126th eligible session and then stops adding dates. Six offline tests cover the real inception receipt, frozen-signal parity, independent cash and NAV reconstruction, the full synthetic 126-session lifecycle, deadline and order causality, interrupted-write recovery, duplicate prevention, and tamper rejection. Fixture returns exist only in temporary test directories.
