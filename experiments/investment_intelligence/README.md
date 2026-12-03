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

## Opportunity follow-up

The private decision report opens with changes since the previous observation. The table lists the holding period and next check for each case. The company appendix records what was obtained, what still needs evidence, conditional valuation and downside, and the investment or implementation constraint behind the disposition. The first follow-up also retains the audit of the original twelve cases if a new screening lead enters the active list. The portfolio appendix remains the single checklist of missing Chase records.

The separately registered observer assigns an opportunity ID to each symbol, purpose and horizon. A half-hour snapshot has its own event ID. Material evidence gets a thesis version. A change in disposition, qualifying terms or paper funding gets an investment decision ID. Reassessing a company can keep its existing decision ID. Public filings and observed leadership changes have distinct discovery events. The sealed JSON contains the current and cumulative counts. The Nasdaq and Phase VI order and fill references and Phase V completed outcome references identify their originating ledgers. Each source supplies its total and up to twelve recent references. [Registration](resolution/protocol.json)

The existing half-hour callback groups material changes into one Codex review. The owner report links to the assessment, its recorded status and reported token usage. The tool-free analyst receives selected public evidence via the existing ChatGPT login. Routine observations use deterministic rules. The private research database reserves each review before invoking Codex. If the provider is unavailable or an interrupted request has unknown completion, its record displays the diagnostic. Identical snapshots cannot resubmit it. Each packet records public closing-price requests and cache hits, broker read counts, processing errors and the source of market-hours evidence.

Regular-session validation starts with a genuine callback after 09:30 Eastern on December 3. The option comparison requires synchronized underlying and leg books, broker market states, source timestamps and the original five-second freshness check. An indicative spread can still lack a firm complex-order quote. Fixture coverage and actual market observations have separate status values. [Instrument operating guide](instruments/README.md)

The December 2 follow-up, sealed at 18:39 Eastern, recorded ten revised theses and two unchanged controls among the twelve original cases. BellRing Brands entered as a thirteenth opportunity with a deferred disposition. The original nine deferrals had explicit next checks. One grouped Codex assessment received dated source clarifications, including the scope of Eaton’s Electrical Global backlog growth and BellRing’s annual margin comparison. An isolated replay over the same evidence produced thirteen monitoring events and zero additional inference calls. [Opportunity-resolution verification](evidence/resolution-verification.json)

## Verification

The operational trial, installed revision, original publication checks, frozen collector counts and offline regression results are recorded in the [deployment evidence](evidence/verification.json). All private financial records and the actual decision reports are stored outside Git.

## Continuous research operations

The report follows the 13 economic subjects in the December 2 18:30 slot even if a subsequent publication changes the shortlist. Each subject retains its symbol, strategy and holding horizon. New dated leads enter alongside that cohort. The two ranked companies and QQQ continue to receive instrument comparisons on the existing callback. Each market-hours check has its own source clocks. Subsequent reports link back to the regular-session evidence, including incomplete observations.

The existing eligibility label groups together companies with quantified downside and companies that still lack a usable payoff estimate. The proposed research triage records whether dated issuer evidence, a three-case sensitivity and a specific operating test exist. It also identifies benchmark, hedge and market-trigger cases where a mandate or observable trigger is the relevant constraint. A company may have manageable business uncertainty while its financing, borrow or entry evidence remains insufficient. These annotations are descriptive. They confer no entry eligibility and establish no probabilities, valuation hurdles or funding authority.

Each unique deferred, rejected or no-action decision now has counterfactual checkpoints at 1, 5, 10, 20, 60 and 126 sessions after its next-session closing anchor. The report distinguishes decisions enrolled from older sealed records and newly observed decisions. It measures adjusted security and SPY paths, with sector comparison where available. The original decision and measured direction control which cases can support missed-upside and avoided-loss estimates. A benchmark control or an uncalibrated hedge can still have a measurable instrument return. See the [dated measurement specification](resolution/counterfactual_protocol.json).

The December 2 callback sealed its 19:00 slot at 19:06:55 Eastern. It covered all 13 prior subjects, added Five Below and revised Salesforce. A repeat of the same evidence produced 14 monitoring observations and zero additional Codex calls. The existing data sources covered both eligible company dossiers and all three recent native filings. The last broad ranking was dated November 30, and the earnings calendar verified zero of ten requested dates. Broader discovery therefore remains incomplete. [Operational verification](evidence/continuous-operations-20261202.json)
