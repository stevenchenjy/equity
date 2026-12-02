"""Public observations reviewed after the original December 2 publication."""

import json
from pathlib import Path

SOURCES = json.loads(Path(__file__).with_name("case_sources.json").read_bytes())
REVIEWED_AT = "2026-12-02T23:33:31+00:00"

SENATE = "https://www.banking.senate.gov/hearings/protecting-americas-ai-advantage-oversight-of-us-export-controls"
GEV_CALENDAR = "https://www.gevernova.com/investors/events"
GEV_10Q = "https://www.sec.gov/Archives/edgar/data/1996810/000199681026000163/gev-20260930.htm"
SNOW_Q2 = "https://investors.snowflake.com/financials/quarterly-results/default.aspx"
PROSHARES = "https://www.proshares.com/our-etfs/leveraged-and-inverse/sh"
SPONSOR = "https://www.ssga.com/us/en/intermediary/etfs/spdr-sp-500-etf-trust-spy"
NASDAQ = SOURCES["dec2_breadth"]["roster_url"]


def ref(label, url):
    return {"label": label, "url": url}


def filing(symbol):
    return ref(f"{symbol} quarterly results", SOURCES[symbol]["url"])


def scenarios(bear, base, bull):
    return [
        {"label": label, "assumptions": text}
        for label, text in (("bear", bear), ("base", base), ("bull", bull))
    ]


NOTES = {
    "SNOW": {
        "summary": "Product growth accelerated and beat the company's prior guidance. The after-hours price already reflected a positive reaction.",
        "evidence": [
            "Q3 FY27 product revenue was $1.682B versus the prior $1.588B–$1.593B guide, 5.6% above its high end. Net revenue retention rose from 126% to 129%.",
            "FY27 product revenue guidance rose from $6.070B to $6.232B. Q4 guidance is $1.719B–$1.724B. GAAP operating margin was about −13%.",
            "The December 2 18:29 ET public chart showed $319.80 versus the $298.75 pre-release regular close, +7.05%. This after-hours observation carries no firm execution price.",
        ],
        "missing": "A regular-session reaction after the filing and a reviewed event valuation that allows for dilution, liquidity and the cost of entering after the gap.",
        "confirmation": "Compare the first completed post-release regular close with $298.75 and the $319.80 evening reference. At the next filing, test Q4 product revenue against $1.719B–$1.724B and retention against 129%.",
        "invalidation": "A revision below $1.719B would weaken the operating case. A regular close below $298.75 would reverse the observed event gain.",
        "trigger": "December 3 first regular-session quotes, then its 16:00 ET close. Reassess again on a product-revenue guidance change or the next earnings release.",
        "valuation": "At the 18:29 ET reference, loss of the $21.05 post-release gain implies −6.58%. Repeating it implies +6.58%. These are short-horizon gap stresses with no assigned probability.",
        "scenarios": scenarios(
            "Return to the $298.75 regular close.",
            "Retain the $319.80 evening reference.",
            "Add a second $21.05 gap to $340.85.",
        ),
        "sources": [
            filing("SNOW"),
            ref("Previous Snowflake guidance", SNOW_Q2),
            ref("After-hours observation", SOURCES["barsSNOW"]["url"]),
        ],
    },
    "NVDA": {
        "summary": "Demand accelerated, while management guided to a lower margin through the product transition. Export oversight is an immediate catalyst.",
        "evidence": [
            "Fiscal Q3 revenue reached $115.8B. Data Center generated $107.6B, up 110% year over year. GAAP gross margin was 74.8%.",
            "Q4 guidance calls for $130B revenue ±3% and a 71%–72% gross margin, assuming zero China Data Center compute revenue. The quarter has an extra week.",
            "The Senate Banking Committee lists an export-control hearing for December 3 at 10:00 ET.",
        ],
        "missing": "Actual Q4 margin, the effects of export action outside China, and a current long-horizon cash-per-share valuation incorporating the October quarter.",
        "confirmation": "Check Q4 revenue against $126.1B–$133.9B and GAAP margin against 71%–72%. Look for a dated statement confirming that customers outside China can still receive shipments.",
        "invalidation": "Revenue below $126.1B, GAAP margin below 71%, or a demonstrated inability to ship to significant non-China markets would require a new thesis review.",
        "trigger": "December 3 at 10:00 ET Senate hearing, any export filing or license decision, then the Q4 release.",
        "valuation": "The $151.72 close equals 14.05 times four times Q3 GAAP EPS of $2.70. This single-quarter run rate is sensitive to investment gains and mix and cannot establish a normalized P/E.",
        "scenarios": scenarios(
            "Revenue misses $126.1B and transition margins fall below 71%.",
            "The company delivers its $130B midpoint with margin in the 71%–72% range.",
            "Revenue exceeds $133.9B and margin exceeds 72% without new export restrictions.",
        ),
        "sources": [filing("NVDA"), ref("Senate committee hearing", SENATE)],
    },
    "RBRK": {
        "summary": "Recurring revenue and cash improved, while dilution and the price paid for those cash flows remain material.",
        "evidence": [
            "October subscription ARR reached $1.78B, up 32%. Quarterly FCF was $96.3M, versus $76.9M one year earlier.",
            "The company guides to $1.900B–$1.904B year-end subscription ARR, $332M–$342M annual FCF and around 228M full-year weighted shares in its outlook.",
        ],
        "missing": "Sustainable FCF after dilution and a reviewed terminal valuation. Any simulated reduction requires its own available paper shares. Actual outstanding orders belong to the separate brokerage reconciliation.",
        "confirmation": "Compare year-end ARR with $1.900B, annual FCF with $332M and the guided diluted-share assumption of 228M.",
        "invalidation": "ARR below $1.900B alongside FCF below $332M, or materially higher diluted shares with flat FCF, would weaken the per-share growth case.",
        "trigger": "Next ARR/guidance revision or fiscal-year release. Revisit the existing holding separately upon confirmed order or share-availability changes.",
        "valuation": "At $102.01, applying the 228M share assumption to guided FCF gives roughly $1.46–$1.50 per share, or 68–70 times annual guided FCF. No exit multiple was adopted.",
        "scenarios": scenarios(
            "FCF below $332M and dilution above guidance reduce per-share cash.",
            "Management delivers $332M–$342M FCF and 228M weighted shares.",
            "FCF exceeds $342M without extra dilution and recurring revenue exceeds the guide.",
        ),
        "sources": [filing("RBRK")],
    },
    "ACM": {
        "summary": "A large backlog supports revenue, but cash absorption on two construction projects limits near-term distributable cash.",
        "evidence": [
            "FY26 backlog rose 13% with a 1.3 book-to-burn ratio. Fiscal-year FCF was $344M despite a $337M pretax construction-project charge.",
            "For FY27 AECOM guides to about $300M of FCF including roughly $500M of cash use on two projects, about 130M diluted shares and GAAP EPS of $5.65–$5.90.",
        ],
        "missing": "Quarter-by-quarter cash use on the two projects, final completion costs, and a reviewed multiple for recurring cash after those outflows.",
        "confirmation": "Track cumulative project cash use against $500M and FY27 FCF against $300M, alongside backlog conversion.",
        "invalidation": "Additional project loss charges, projected project outflows above $500M or a reduction in the approximately $300M FCF outlook would require a new review.",
        "trigger": "Next project milestone, charge or guidance filing. Reconcile at the next quarterly cash-flow statement.",
        "valuation": "At $83.73, FY27 guided GAAP earnings imply 14.2–14.8 times earnings. Guided FCF of $300M divided by 130M shares implies $2.31 per share and a 2.76% FCF yield.",
        "scenarios": scenarios(
            "Additional project losses pull cash below the annual guide.",
            "The projects absorb about $500M and company FCF reaches about $300M.",
            "Projects complete within estimate and subsequent filings demonstrate the outflows are falling.",
        ),
        "sources": [filing("ACM")],
    },
    "GEV": {
        "summary": "The equipment backlog rose, but customer advances and acquisition funding complicate the reading of cash flow.",
        "evidence": [
            "Q3 backlog reached $197B. Adjusted EBITDA margin was 15.4%. GE Vernova raised FY26 FCF guidance to $16B–$17B.",
            "It announced a $9B agreement for Trench Group, targeting a late-2027 close. The CEO is scheduled to speak December 3 at 08:00 ET.",
        ],
        "missing": "A normalized cash-flow bridge separating advance payments and repeatable operating cash, acquisition funding terms, and a refreshed long-horizon valuation.",
        "confirmation": "Test the year-end operating guide of 13.5%–14.5% adjusted EBITDA margin, customer advances and subsequent cash conversion alongside the $197B backlog.",
        "invalidation": "A margin outlook below 13.5%, large backlog cancellations or deterioration in repeatable cash after advances would weaken the case.",
        "trigger": "December 3 CEO fireside at 08:00 ET, a Trench financing development, then January 27, 2027 Q4 results.",
        "valuation": "The $819.28 close and 264.68M September 30 shares imply about $216.8B equity value and 12.8–13.6 times FY26 guided FCF. Working-capital inflows prevent treating this as a steady-state multiple.",
        "scenarios": scenarios(
            "A reversal of advances and Trench funding strain reduce available cash.",
            "The $16B–$17B annual cash guide is met; repeatable cash remains unquantified.",
            "Margin expansion and evidence of recurrent cash survive deposit normalization.",
        ),
        "sources": [
            filing("GEV"),
            ref("September 10-Q", GEV_10Q),
            ref("GE Vernova investor calendar", GEV_CALENDAR),
        ],
    },
}


MARKET_EVIDENCE = [
    "Through December 2, QQQ rose 4.41% over five sessions and fell 2.78% over twenty. SPY rose 2.79% and fell 2.05% respectively. These are price changes before distributions.",
    "QQQ closed 0.89% above its twenty-session mean. Of 100 usable names in Nasdaq's November 2 roster of 101 securities, 69 closed above their own twenty-session mean, 48 advanced and 52 declined on December 2. One name lacked a complete series.",
]
MARKET_SOURCES = [
    ref("Nasdaq dated index roster", NASDAQ),
    ref("QQQ completed bars", SOURCES["barsQQQ"]["url"]),
    ref("SPY completed bars", SOURCES["barsSPY"]["url"]),
]

NOTES["market_swing"] = {
    "summary": "The five-session rebound has breadth support in a dated cohort, but relative performance remains negative over twenty sessions.",
    "evidence": MARKET_EVIDENCE,
    "missing": "A current signed swing entry, exit and risk size. The original production regime supplied no current constituent coverage. The independent November membership cohort has one missing series.",
    "confirmation": "Reassess if both five- and twenty-session returns exceed SPY while a majority of the dated cohort remains above the twenty-session average.",
    "invalidation": "A close below the twenty-session average with no more than half of the cohort above its own average would weaken the rebound case.",
    "trigger": "At the December 3 close, refresh both relative-return windows and independently dated breadth. Reopen sooner if a bounded native swing instruction appears.",
    "valuation": "An index trend has no issuer cash-flow target. A move back to the December 2 twenty-session average implies about −0.88% from $666.26 before distributions.",
    "scenarios": scenarios(
        "The rebound loses its twenty-session average and breadth.",
        "Five- and twenty-session relative performance continue to disagree.",
        "Both windows turn positive against SPY and a majority participates.",
    ),
    "sources": MARKET_SOURCES,
}
NOTES["tactical_directional_short"] = {
    "summary": "The index remains above its twenty-session mean with majority participation in the dated cohort. The frozen source supplied no directional short entry.",
    "evidence": MARKET_EVIDENCE,
    "missing": "A bounded bearish trigger and verified current borrow, rate and recall terms for a direct short. Leveraged inverse funds add daily-reset risk.",
    "confirmation": "Reopen the bearish review if QQQ closes below its twenty-session average and no more than half the dated cohort remains above its own.",
    "invalidation": "Strengthening five- and twenty-session relative performance with majority participation would undermine a directional short.",
    "trigger": "December 3 close for breadth and relative returns, or a new signed bearish instruction. Validate locates, rates and comparable put quotes during market hours.",
    "valuation": "A 5% upward gap loses about 5% of initial short notional before borrow fees and slippage. There is no finite maximum loss on an uncovered direct short.",
    "scenarios": scenarios(
        "QQQ rallies and the direct short loses before borrow fees.",
        "QQQ is flat and financing creates negative carry.",
        "QQQ falls and the short gains before financing costs.",
    ),
    "sources": MARKET_SOURCES,
}
NOTES["portfolio_hedge"] = {
    "summary": "The daily inverse S&P 500 objective is verified. An account-specific hedge remains unsized.",
    "evidence": [
        "ProShares specifies a −1× one-day S&P 500 objective before fees. A +10% index day followed by a −9.09% day leaves the index flat and the ideal daily inverse fund about 1.82% lower."
    ],
    "missing": "A dated hedge objective, measured sleeve beta, size, hedge window and exit conditions. Household holdings are asynchronous; paper sleeve exposures can be tested separately.",
    "confirmation": "Reassess when a specified drawdown event and end date, same-cutoff holdings, measured beta and maximum hedge cost are all available.",
    "invalidation": "Remove the research hedge if measured net beta is nonpositive or the hedged event has passed.",
    "trigger": "Next synchronized exposure update or the December 8–9 FOMC window if a protective mandate is recorded.",
    "valuation": "For a $100 reference hedge and a single 5% index decline, the theoretical daily objective gains about $5 before costs. Repeated days require pathwise calculation.",
    "scenarios": scenarios(
        "The market rises and the hedge loses.",
        "The market round-trips and daily compounding can reduce hedge value.",
        "A one-day decline offsets part of a measured positive beta.",
    ),
    "sources": [ref("Daily inverse objective", PROSHARES)],
}
NOTES["strategic_beta"] = {
    "summary": "Retain the broad-market comparison. A specific new allocation or instrument impairment would warrant reopening the control.",
    "evidence": [
        "SPY tracks the S&P 500. The December 2 regular close was $738.86 and the five-session nominal price return was +2.79%."
    ],
    "missing": "An independently justified change in core exposure or a persistent tracking or structure problem. Fresh account settlement is needed only for real deployable cash.",
    "confirmation": "Review a documented change in desired core exposure or signed allocation, or multi-session evidence of material abnormal tracking after distributions and costs.",
    "invalidation": "A material fund-structure change, sustained tracking impairment or an identified change in the need for equity exposure would invalidate the maintain decision.",
    "trigger": "December 4 after the completed close, or earlier upon a material fund or capital-allocation event.",
    "valuation": "The benchmark is measured by its total return against cash. No incremental issuer payoff is assigned to continuing the control.",
    "scenarios": scenarios(
        "Broad equities decline and retained beta participates.",
        "The control tracks the underlying index after ordinary expenses.",
        "Broad equities rise and the unchanged control participates.",
    ),
    "sources": [
        ref("SPDR S&P 500 ETF Trust", SPONSOR),
        ref("SPY completed bars", SOURCES["barsSPY"]["url"]),
    ],
}

NOTES["BRBR"] = {
    "as_of_utc": "2026-12-02T23:37:20+00:00",
    "summary": "BellRing is a newly surfaced recovery review. Protein volumes increased while weaker prices, mix and inventory charges reduced margins. Management withdrew its long-term targets.",
    "evidence": [
        "FY26 net sales grew 3.5% to $2.398B as volume increased 7.6% and price/mix fell 4.1%. GAAP gross margin fell from 33.3% to 26.6%.",
        "Management guided to $2.32B–$2.42B of FY27 sales and $310M–$350M adjusted EBITDA. It intends to provide revised long-term targets at the FY27 second-quarter earnings call.",
        "FY26 diluted EPS declined from $1.68 to $1.25. Year-end long-term debt was about $1.046B versus $20.1M of cash and equivalents.",
    ],
    "missing": "Evidence that volume can grow without continued price concessions, the path from EBITDA to free cash per share, and revised long-term targets.",
    "confirmation": "Compare quarterly price/mix with FY26's −4.1% and gross margin with 26.6%; test whether FY27 adjusted EBITDA remains within $310M–$350M.",
    "invalidation": "Lowered guidance below $310M adjusted EBITDA alongside continued negative price/mix would undermine the margin recovery case.",
    "trigger": "Next quarterly release or guidance change, then the FY27 second-quarter call for the replacement long-term targets.",
    "valuation": "The December 2 regular close of $16.19 was about 13.0 times FY26 GAAP EPS of $1.25. This is a trailing multiple after a year with inventory charges.",
    "scenarios": scenarios(
        "Price concessions persist and EBITDA misses $310M.",
        "Guided FY27 sales and EBITDA ranges hold.",
        "Price/mix stabilizes and EBITDA exceeds $350M as exceptional inventory charges fade.",
    ),
    "sources": [
        ref(
            "BellRing FY26 SEC exhibit",
            "https://www.sec.gov/Archives/edgar/data/1772016/000162828026074645/brbrexh991-q42026earningsr.htm",
        ),
        ref(
            "BellRing FY26 10-K",
            "https://www.sec.gov/Archives/edgar/data/1772016/000177201626000027/brbr-20260930.htm",
        ),
        ref(
            "BRBR completed bar",
            "https://query1.finance.yahoo.com/v8/finance/chart/BRBR?period1=1796187600&period2=1796274000&interval=1d&includePrePost=false",
        ),
    ],
}
