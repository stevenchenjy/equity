# Investment intelligence

The existing research reporting service publishes a private Markdown decision report and matching JSON on exchange days. Open `current.md` in `~/Library/Application Support/EquityOperationalReports` and follow the investment intelligence link. Each report links to its company evidence, instrument comparisons, and brokerage and risk calculations. These files share the report’s original information cutoff and immutable publication receipt.

## Operating the report

The existing half-hour callback covers premarket research from 07:00 Eastern, regular-session monitoring and postmarket review until 20:00. The US exchange calendar defines holidays and early closes. A material change to a thesis or a research disposition receives a new decision record. Later observations of the same case link back to the existing decision. Each callback uses the evidence available when it actually runs. The service resumes with the current interval after sleep or downtime. The Mac must be awake with its user session loaded for timely collection.

The research register was committed at `10e9a132` before the first eligible observation. The private report database commits a packet and its decision records in one transaction. Restarting completes both report formats and all three supporting documents from those bytes. A weekly recommendation summary and monthly strategy comparison distinguish revisions, monitoring repeats and sealed performance outcomes. [Registration](registration.json) · [Publisher](publisher.py) · [Decision journal](journal.py)

Run these from the research checkout to check the installed service and regenerate the offline examples.

```sh
python3.13 -B -m experiments.operational_integration.operations.deploy status
python3.13 -B -m experiments.operational_integration.operations.deploy audit
python3.13 -B -m experiments.investment_intelligence.verify
```

## Reading an opportunity

The company report identifies the underlying thesis, investment horizon, dated evidence, invalidation conditions and competing uses of capital. A current or after-hours broker observation, a completed regular-session close and a filing acceptance time can have different clocks. In an earnings case, the order of those clocks determines whether a price could reflect the release.

The system compares up to two ranked companies and QQQ using an equal-notional research control. The instrument report identifies market observations, account-specific indications, model assumptions and missing inputs. Independently sourced prices support numerical scenario illustrations in the retained report. For the current contracts, use the read-only command printed in the report for the selected symbols. The live view includes numeric quotes, contract details, payoff and funding estimates in the terminal. Quotes and rates carry their individual timestamps. [Moomoo market-data documentation](https://open.moomoo.com/cli/market) · [Moomoo market-data terms](https://www.moomoo.com/terms)

The two account ledgers retain their own timestamps, buying power, settlement evidence and product constraints. Current household totals require compatible valuations and transfer coverage. Historical overlapping closes and funded paper controls remain available when that evidence is incomplete. The portfolio appendix contains the specific missing Chase records and the account-level shock calculations. No capital leaves a brokerage through this system. [Account calculations](portfolio/README.md)

## December 2 operational trial

The service registered twelve cases across ten symbols at 17:11 Eastern. Nine were deferred and three ended in no action. Eaton and Salesforce were the highest-priority company reviews. Ten implementation alternatives were considered for each of Eaton, Salesforce and QQQ. The broker returned nine standard option contracts and three spread indications. None of the three underlyings had a complete set of option books inside the five-second freshness window. The installed revision independently reproduced all twelve case identities and dispositions.

At 17:13 Eastern, the separate frozen Nasdaq ledger sealed its first session. The primary strategy recorded one simulated fill and its benchmarks recorded four. The independent copy matched the original record byte for byte. The five Phase VI shadow portfolios still had zero completed sessions and zero simulated fills at 17:17 Eastern.

## Verification

The operational trial, installed revision, original publication checks, frozen collector counts and offline regression results are recorded in the [deployment evidence](evidence/verification.json). All private financial records and the actual decision reports are stored outside Git.
