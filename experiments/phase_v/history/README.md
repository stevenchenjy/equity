# What the historical decisions predicted

**The historical archive establishes what Equity reviewed. It provides little evidence of its ability to select outperformers.** Through December 1, 2026, 7,310 original recommendation snapshots produced 1,333 distinct symbol, decision-origin and action cases. Four ADD-review cases had five-session outcomes, all on SPY itself. Only one published capital instruction was an actionable ADD. The 20 original rejected research assessments reduce to 17 five-session cases. Those securities underperformed SPY by 3.26 percentage points on average. The single supported assessment underperformed by 16.06 points. On the **one** date represented in both groups, the supported name led that day's rejected group by **5.65 points**. The negative pooled comparison and positive same-date contrast illustrate the effect of calendar and sample composition. Neither supports a rule for accepting or rejecting opportunities. [Disposition comparisons on matched dates](results/matched_dispositions.csv) · [Every action and horizon](results/quality.csv)

## What the records cover

| Distinct evidence stream | Original records or versions |
|---|---:|
| System recommendation snapshots, with original classifications | 7,310 |
| Instructions in confirmed delivered envelopes | 1,517 |
| Published capital decisions, deduplicated across envelopes and bound generations | 3,155 |
| Versioned investment plan instructions | 166 |
| Authored theses | 109 |
| Valuation observations | 363, including 115 complete and 248 insufficient |
| Admitted company valuation case versions with verified availability | 57 of 59 |
| Analyst opportunity assessments | 177 |
| First detections and subsequent workflow transitions | 11,321 |
| Confirmed, applied owner fills | 43 |

The 24,218 records yield 15,116 distinct source, action, symbol and origin cases. Streams overlap. A delivered message may restate a snapshot, and the same closed price path can recur in several cohorts. The opportunity journal retains its full 71,686-event hash chain. Its 4,212 first detections and 7,109 status transitions represent decision opportunities. A further 60,365 observations update existing opportunities. Research queue capacity, data gaps, rejection on economics, researched support, capital eligibility, owner approval, and actual execution are separately observable states. [Original labels and counts](results/inventory.csv) · [Coverage](results/coverage.json)

Of 135 affirmative email delivery receipts, 107 resolve to decision bytes matching the original digest. Eight additional unique envelopes were recovered by searching the source, runtime review archives and workspace. The 28 unresolved receipts have hashes and delivery dates between July 24 and September 27, but accessible documents did not match. Twenty-five dated capital-publication manifests verified their member digests. Two additional manifests contained undated pending placeholders. A separate file-content audit inspected 2,060 candidate research and owner-review files outside identified rehearsals and fixtures, covering 1,330 unique file bodies. Of the 254 dated, symbol-specific documents with a decision or thesis field, 54 matched a canonical assessment exactly and 124 matched a canonical thesis. Twenty-six matched a review/version ID with different contents; 50 lacked a canonical match. Their original text and digests remain available for private review. [Report content audit](report_inventory.py)

The maintained system's 10,568 existing recommendation-outcome rows used its own horizon and price conventions. Its 228 retained opportunity-forward outcomes were explicitly classified as hypothetical market paths. The Phase V calculations use the archived forecast inputs and independently observed later prices. No later price or updated fair value was used to recreate an earlier investment decision. A date-only recorded fill remains an actual trade even when feedback was entered later. Its separate outcome cohort measures the underlying's subsequent market path. The account analysis covers observed holdings and cash. [Account attribution](../account/README.md)

## Comparable horizons

| Completed sessions after the origin close | 1 | 5 | 10 | 20 | 60 | 126 |
|---|---:|---:|---:|---:|---:|---:|
| System recommendation cases with complete absolute and SPY paths | 1,259 | 1,130 | 995 | 705 | 34 | 0 |
| Of those, with a contemporaneously supported sector ETF | 740 | 665 | 581 | 378 | 0 | 0 |
| Published capital decision cases | 1,333 | 1,233 | 1,133 | 752 | 0 | 0 |
| Analyst assessment cases | 155 | 151 | 146 | 121 | 0 | 0 |
| Broad opportunity workflow cases, price only | 10,381 | 9,860 | 7,792 | 4,775 | 0 | 0 |
| Actually filled symbol/side cases | 41 | 36 | 34 | 27 | 5 | 0 |

The origin is the close of the first US session **strictly after** the New York recording date. A recommendation produced Friday morning therefore starts at Monday's close if Monday is open. Horizon one ends one additional session later. All returns are hypothetical gross close-to-close observations, without fill or trading-cost assumptions. The point of comparison is a security's subsequent outcome rather than an executable portfolio. Published dates, source binding and decision-time fields are kept for each private individual record. An undated draft, later-authored retrospective, missing mark or missing sector remains identifiable. Repeated records in a source/action group use the first available observation for one symbol and origin. Review repetitions on later dates remain visible, along with their shared market exposure.

The detailed table gives mean and median absolute and SPY-relative returns, sector-relative means, and maximum favorable/adverse **close** excursions relative to the origin, including zero at inception. Each row gives the eligible count, maturities, full-price counts, sector-paired counts and distinct origin dates. Closing extrema understate intraday swings. SPY-relative and sector-relative values are arithmetic differences in total returns for the focused panel. [Full checkpoint table](results/quality.csv)

| System classification | Measured five-session cases | Mean SPY-relative return | Mean maximum favorable close excursion | Mean maximum adverse close excursion |
|---|---:|---:|---:|---:|
| ADD review | 4 | 0.00% | +3.03% | −0.91% |
| HOLD | 126 | +0.41% | +3.46% | −3.16% |
| TRIM review | 18 | +1.44% | +5.36% | −4.71% |
| EXIT review | 12 | +0.49% | +4.99% | −4.70% |
| WATCH | 839 | −0.73% | +4.06% | −5.71% |

These figures describe the **underlying** after each instruction. A trim may respond to concentration or funding needs, and HOLD and WATCH carry no verified directional price forecast. The HOLD five-day relative mean has a pointwise descriptive 95% origin-block interval of **−0.62 to +1.68 points**. WATCH spans **−2.19 to +0.82 points**. The interval uses 999 circular resamples of consecutive recorded origin dates, preserving the within-date cross section and weighting by case count. Block length is the greater of five dates and the horizon. A minimum of four blocks is required. Rows without this coverage have no interval. Correlated issuers, repeated thesis versions and overlapping paths further reduce effective information. There are no confirmatory p-values or multiplicity-adjusted discoveries here.

At five sessions, 4,519 capacity-deferred workflow cases averaged **+1.82 points** relative to same-source SPY, with a median of **+0.56 points**. Excluding 34 paths with any absolute single-day price change above 40% reduced the mean to **+0.37 points**. Large moves may be genuine or reflect corporate-action vintage differences. This sensitivity does not classify them as bad data. Capacity deferral is a research scheduling decision. It supplies no investable entry, rejection rationale or opportunity-size constraint.

## Valuations, catalysts and forecast accuracy

The case archive had 1,310 appearances of 59 distinct company valuation versions across 42 admission snapshots. A separate series of 472 prepared input bundles contained 1,777 input records including repetitions. The earliest dated immutable projection naming each admitted case or its complete store established availability for 57 versions. Two lacked that corroboration. Six distinct original horizon descriptions concerned future fiscal operating periods or price scenarios extending into 2027/28. Those endpoints were still ahead of the cutoff. The separate recommendation ledger first recorded new numeric conviction or technical scores on November 30 after the close. **Zero** of its 260 newly scored snapshots had a mature one-session outcome under the origin convention. Qualitative confidence groups are reported with denominators. They carry no numeric success probability. [Confidence cohorts](results/confidence.csv)

A diagnostic compares a frozen base scenario with the later price in the same share denomination. It requires the independent nominal quote to agree within 0.5% of the archived reference close on the original reference session. A target at or above the reference is reached at its first qualifying close at or above the target; the downward analogue applies below the reference. A barrier already crossed at the origin receives zero sessions. At 20 sessions, 120 recommendation cases could be compared. Median absolute base-scenario error was **43.6% of the terminal price**, and **12.5%** touched the level by then. Among 35 directly corroborated admitted case comparisons, the median error was **23.3%** and **17.1%** touched their base level. The endpoint diagnostic cannot establish accuracy at the author's fiscal horizon. [Price scenario diagnostics](results/scenarios.csv)

Fifty assessments explicitly referenced 24 named earnings events and preceded the estimated reporting session. Twenty-six assessments occurred on the anticipated event date ahead of an estimated after-close release. None of these schedule rows supplied an exact release clock. Only a schedule scan completed by the assessment time was admitted. For 14 distinct events, the issuer had an SEC Form 8-K Item 2.02 results filing after the assessment on the scheduled day or within four subsequent calendar days. The other ten remain unconfirmed by this particular test, which has limited coverage of foreign issuers and other reporting forms. Among the 37 matched assessment occurrences, the median time from assessment to results filing was **one calendar day**. An 8-K acceptance date gives evidence of a results disclosure, rather than its precise press-release clock or market surprise. All 20 explicit later thesis-to-original links classified the specific business outcome as “not yet observable.” The archive supplies neither a completed thesis success rate nor a distribution of time to fundamental realization. [Evidence and clocks](results/coverage.json)

## Prices, bias and reproduction

The independent public quote panel covers 430 of 432 requested symbols, in USD through the close of December 1. Its nominal price returns were compared against 29,576 independently retained Massive grouped price returns across 430 symbols. The median difference was below 0.001 basis point, the 99th percentile was 5.56 basis points, five differences exceeded one percentage point, and none exceeded five. The broad workflow cohort uses the 70 dated local grouped cross sections through November 30, split-adjusted as published and excluding cash distributions. Each path requires every expected session. Baselines use the same feed and denomination. The contemporaneously available version of the production sector seed determines the mapped broad sector ETF. ETFs and unknown stock sectors remain unpaired. Sector coverage is especially sparse for reductions and exits. [Frozen historical protocol](protocol.json) · [Dated supplemental grouped-price scope](supplemental_scope.json) · [Market source capture](markets.py)

Selection by the existing research process, missing early publications, current vendor coverage and repeated review of held names shape these cohorts. One cannot infer relative skill by treating unobserved ideas as rejected, hypothesized scenarios as delivered targets, or nonexecution as a discretionary veto. Closed-date observations provide no intraday limit-fill, liquidity, fill priority or causal trade attribution. Promote immutable recording of *all* dispositions, score versions and clocked assumptions for prospective evaluation. The present sample supplies no historical basis for automatically promoting a decision class.

Run from the isolated worktree with Python 3.13, NumPy and pandas. The second command exercises synthetic and published-result tests. The default study verifies the protected vintage and runs offline.

~~~sh
cd experiments/phase_v/history
python3 study.py
python3 -m pytest -q test_history_v.py ../account/test_account_v.py
python3 verify.py
~~~

The first local capture used the following sequence. The optional market retrieval step uses curl_cffi for ordinary public ticker lookups. The final historical vintage is protected at ~/Documents/equity/.research-data-private/phase-v-decisions-20261202. Aggregate tables can be reproduced from that vintage without access to a broker or current web data. Another host needs the authorized original private archive. Re-downloading later public market histories or regenerating mutable production data can produce different bytes.

~~~sh
python3 archive.py
python3 receipts.py
python3 markets.py
python3 report_inventory.py
python3 study.py
~~~

The private evaluation directory contains the original record keys and timestamps, per-decision checkpoint observations, and the keyed catalyst-to-filing ledger. Original private documents and receipts are retained outside Git. The shared files contain cohort counts and aggregate research findings.
