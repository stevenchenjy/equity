# Nasdaq forward-test reliability

The first eligible trading day remains December 2, 2026. The **126th trading session, June 3, 2027, is the primary evaluation**. December 30, 2026 and March 1, 2027 are interim checks on collection, order simulation and preliminary performance. The registration specifies five benchmark accounts, transaction costs, $100,000 starting capital and the exact 0.25963168314082946 allocation. The Phase IV protocol records how to interpret the checkpoints. [Original registered specification](../../phase_iii/forward/specification.json) · [Checkpoint interpretation](protocol.json)

## What was observed

On December 1 the registered collector retrieved four ETF responses and one Federal Reserve cash-rate source, validated the adjusted closes and sealed the inception entry at 10:39:52 p.m. Eastern. The record carried the November 30 weekly signal into the December 1 inception and sealed a simulated $8,654.39 SQQQ instruction eligible at the December 2 close. The account held $100,000 cash through inception. The original LaunchAgent, its arguments and the hash of its property list match the Phase III activation. Both local archives replay the same opening record. The audit counts zero completed prospective sessions, zero simulated fills, and zero late observations. The data-source, session, seal, executable and hash fields are available for inspection. [Read-only operating receipt](operational_receipt.json) · [Original opening records and public data](../../phase_iii/forward/receipts/initial/ledger/2026-12-01.json)

December 24 is an early close. Regular sessions become eligible for collection at 5 p.m. Eastern and early-close sessions at 2 p.m. Eastern. A source acquired after the next market open cannot authorize a retroactive decision. A timely sealed order may be valued on a late observation, with its lateness recorded. The published 2026–27 exchange holiday calendar agrees with the frozen schedule through the primary endpoint. Exceptional future closures still require documented review. [Exchange hours and holidays](https://www.nyse.com/trade/hours-calendars) · [Original collection and failure rules](../../phase_iii/forward/README.md)

## Local collection through logout

One user-cron entry now runs a research witness under the existing system cron daemon. It has its own private directory, separate from the original collector and the production checkout. Each quarter hour it verifies the registered executable bundle, replays the original ledger, rebuilds the strategy and five benchmarks from signed simulated fills and prior cash, and preserves ledger entries and compressed source bytes in a second directory. It checks prior order IDs, fee and funding arithmetic, account units and daily returns. At checkpoints it also recalculates drawdowns, volatility, cash-relative Sharpe, turnover, notional, execution costs, fill counts, lateness and each benchmark return difference. A shorter or conflicting source archive is rejected. [Implementation](witness.py) · [Local schedule installer](install_witness.py)

While the original GUI job is healthy, the witness copies and verifies observations. If that job is absent and a session is due, the witness invokes the **same frozen release with its existing ledger and exclusive writer lock**. If the GUI job is present but a session remains unrecorded 45 minutes after its collection threshold, the same fallback applies. At 11:47 p.m. Eastern the system cron daemon ran the final installed witness revision while the GUI job was present. The receipt identifies its code hash and the replayed ledger head. In a temporary offline fixture, an absent GUI job and a failed first market download left both archives at inception. After the missing data became available, the next run recorded exactly one session and one simulated strategy fill. A further retry recorded neither twice. [Service receipt](operational_receipt.json) · [Test cases](test_witness.py)

The test did not log the owner out. A locked or sleeping Mac, loss of power, FileVault before first unlock, unavailable market data or a stopped system cron service can still delay collection. Cron does not wake the computer or replay tasks missed during sleep. The original application handles catch-up at the next eligible run. The second archive shares the machine and its administrator. It protects against a missing or conflicting first copy but offers no independent off-host custody. The production repository and its remote were excluded from this data path. [Apple’s scheduling documentation](https://developer.apple.com/library/archive/documentation/MacOSX/Conceptual/BPSystemStartup/Chapters/ScheduledJobs.html)

## Reproduction and operation

Run from this directory on the audited host. The first command only reads the service and ledger evidence. The second independently verifies the archived opening receipt on another checkout. The third exercises temporary evidence and synthetic sessions. A fourth command tests the inherited frozen implementation.

```sh
python3 audit.py
python3 ../../phase_iii/forward/shadow.py verify --state ../../phase_iii/forward/receipts/initial
python3 -m unittest discover -v
python3 -m unittest discover -s ../../phase_iii/forward -v
```

The exact authorized local deployment is reproducible with `python3 install_witness.py` on this Mac. Its tagged crontab line is the only entry it manages. A manual `python3 witness.py retain` verifies and copies already collected observations without creating signals. The archive under `~/Library/Application Support/EquityNasdaqShadowWitness` contains the immutable daily ledger and source bytes, `head.json` and receipts from the most recent scheduled and manual runs. The registered strategy continues writing to its existing `EquityNasdaqShadow/state` directory.
