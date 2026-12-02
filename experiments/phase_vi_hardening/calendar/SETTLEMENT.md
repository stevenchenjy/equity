# November 2028 settlement review

**Status on December 2, 2026.** The installed Phase VI calendar places T+1 settlement for a Thursday, November 9, 2028 trade on Monday, November 13. A research candidate uses Friday, November 10. The published Federal Reserve schedule and a past DTC clearing notice support testing Friday. DTC’s 2028 settlement instructions remain unverified. The candidate has been exercised in temporary copies of the funded simulator. The installed release and research ledger retain their original bytes. [Dated evidence](../evidence/settlement.json) · [Candidate generator](settlement_review.py)

## What the institutions published

| Institution and date | Evidence and scope |
| --- | --- |
| Federal Reserve Financial Services, retrieved December 2, 2026 | The five-year table marks Veterans Day 2028 on Saturday, November 11, with the footnote that Reserve Banks and Branches open on the preceding Friday. This directly covers Friday, November 10, 2028. [Holiday schedules](https://www.frbservices.org/about/holiday-schedules/) |
| DTC Settlement Operations, October 11, 2023 | Notice B#19155-23 confirmed normal processing on the Friday preceding Saturday Veterans Day in 2023. Its T+1 table shows a Thursday, November 9 trade settling Friday, November 10, and a Friday trade settling Monday, November 13. Its applicability ends with the 2023 holiday. [2023 Veterans Day notice](https://files.dtcc.com/download/assets/19155-23/a4c71ae8369511f09a845e09fb65ecc7) |
| DTC Settlement, October 15, 2025 | The anticipated 2026 calendar distinguishes full, limited and unavailable settlement services. It says DTC will distribute a notice before each holiday. A notice declaring the facility open can still limit cash or security settlement. [DTC anticipated 2026 settlement schedule](https://files.dtcc.com/download/assets/23036-25/9fd437c6cea411f0b57c0aec4933d5f6) |
| DTC Important Notices, queried December 2, 2026 | The public catalog returned the 2023 notice by number. Searches for `Veterans Day 2028` and `Anticipated Holiday Schedule: 2028` each returned zero records. These search results leave room for a differently titled or later publication. The evidence file records the queries, source URLs and document digests. [DTC notice archive](https://www.dtcc.com/legal/important-notices) |
| Options Clearing Corporation, verified December 2, 2026 | OCC specifies T+1 business-day delivery of shares after exercise of a standard equity option. The Phase VI calendar also controls option premium debits/credits. Confirm the applicable OCC premium-clearing and exercise/delivery instructions for the holiday before approving the shared calendar. [OCC product specification](https://www.theocc.com/clearance-and-settlement/clearing/equity-options-product-specifications) |

## Measured effect in the funded simulator

The baseline applies a preceding-Friday closure whenever November 11 is a Saturday. The candidate changes that decision for November 10, 2028 only. The generator verifies the full digest of the reviewed calendar and stops on source drift. Both test copies import the Phase VI simulator, configuration and Phase IV ledger. Their baseline digests matched the files in the collector’s installed release on December 2. The artificial quote and order fixture lives in the research checkout. [Input hashes and results](../evidence/settlement.json)

The test uses $1,100 of settled cash, zero interest, unchanged $100 artificial marks and the frozen modeled fees and slippage. The simulator buys 10 shares Wednesday, sells them Thursday and receives an instruction Thursday to buy nine shares of a second symbol at Friday’s close. The instruction and quotes are identical in both runs. To measure buying power immediately before reinvestment, the test also advances a copy of Thursday’s book to Friday without that instruction.

| Synthetic cash-account result | Installed-rule copy | Candidate copy |
| --- | ---: | ---: |
| Thursday sale proceeds and settlement date | $999.70, Monday Nov 13 | $999.70, Friday Nov 10 |
| Friday buying power before reinvestment | $99.70 | $1,099.40 |
| Friday 4 p.m. ET order | Rejected for insufficient settled cash | Filled nine shares, settles Monday Nov 13 |
| Friday closing equity | $1,099.40 | $1,099.13 |
| Monday settled cash | $1,099.40 | $199.13 |
| Monday holdings | None | Nine shares worth $900 |

An independent $25,000 artificial account buys one option contract at the Thursday close. The simulator assigns its premium debit the same Monday baseline and Friday candidate dates. Across 1,255 exchange sessions and two settlement paths from 2024 through 2028, the two November 9 product results are the only differences. Both versions continue to require official 2029 exchange dates to settle trades on December 29, 2028. The enumeration verifies the scope of the change. Other holiday conventions have not been certified by this comparison. [Contract tests](test_settlement.py) · [Exchange calendar review](README.md)

## Release gate and dates

1. Check the DTC archive when the anticipated 2028 schedule becomes available. **October 2, 2028** is the research maintainer’s review due date. Check again when DTC publishes the holiday-specific instructions. Save the publication time, official notice identifier, PDF digest, applicable product and explicit Thursday-to-Friday T+1 treatment. Obtain applicable OCC confirmation for option premiums and delivered shares, plus relevant NSCC instructions if these specify exceptions. [DTC notices](https://www.dtcc.com/legal/important-notices) · [OCC information memos](https://infomemo.theocc.com/infomemos)
2. Decide **before 9:30 a.m. ET on Thursday, November 9, 2028**, ahead of the first affected trade. This is an internal operational deadline. If final notices support Friday across the modeled paths, regenerate against the reviewed release, check the diff, run the settlement and full Phase VI suites, then use the separately authorized research release procedure. Where final instructions differ by product, a product-specific candidate needs its own review. [Phase VI operating procedure](../../phase_vi/shadow/OPERATIONS.md)
3. If authorities confirm Monday, retain the baseline and record the confirming evidence. If instructions remain unresolved, leave the candidate blocked and flag November 9–13 settlement-sensitive results as provisional. Preserve existing observations and the release identity. Any later correction belongs in a dated reconciliation. The zero-interest synthetic comparison records no trades, balances or funding outcomes for any real account. [Dated evidence](../evidence/settlement.json)

## Reproduce from the research checkout

```sh
python3 -m experiments.phase_vi_hardening.calendar.settlement_review audit
python3 -m unittest -v experiments.phase_vi_hardening.calendar.test_settlement
scratch=$(mktemp -d)
python3 -m experiments.phase_vi_hardening.calendar.settlement_review prepare --out "$scratch/veterans-2028.patch"
git apply --check "$scratch/veterans-2028.patch"
```

`audit` runs two isolated Python processes against temporary copies. `prepare` emits a new patch file and the gate status. `git apply --check` validates the diff without applying it. The inspected baseline calendar source has SHA-256 `e33c7f80b359c9d82529596e42091af32894ca3d0dcdc2389cece4a4db37610a`. The reviewed candidate patch has SHA-256 `b38c366acd3f786a8ff4ec9d0f79da3f711793d7ac78632a360904bc8bf2e734`. [Machine-readable run and source evidence](../evidence/settlement.json)
