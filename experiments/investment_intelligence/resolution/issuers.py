"""Dated public-source follow-up on the original Eaton and Salesforce cases.

Scenario prices are conditional illustrations. None of these inputs changes a
frozen instruction, creates an order, or estimates a probability-weighted return.
"""


def etn_scenarios(years):
    """FCF in USD millions, 389.6 million diluted shares held constant."""
    cases = [
        ("bear", 3900, 0.00, 25),
        ("base", 4100, 0.10, 30),
        ("bull", 4300, 0.15, 35),
    ]
    output = []
    for label, guided_fcf, growth, multiple in cases:
        fcf = guided_fcf * (1 + growth) ** years
        price = fcf / 389.6 * multiple
        description = f"${guided_fcf / 1000:.1f}B FY26 FCF"
        if years:
            description += f" growing {growth:.0%} annually for {years} years"
        description += f", 389.6M diluted shares and {multiple}× ending price/FCF."
        row = {
            "label": label,
            "price_usd": round(price, 2),
            "price_return_pct": round((price / 352.11 - 1) * 100, 2),
            "assumptions": description,
            "free_cash_flow_usd_millions": round(fcf, 2),
            "ending_price_to_fcf": multiple,
        }
        if years:
            row["annualized_price_return_pct"] = round(
                ((price / 352.11) ** (1 / years) - 1) * 100, 2
            )
        output.append(row)
    return output


def crm_event_scenarios():
    observed = 171.27
    price_gap = 192.14 - observed
    cases = [
        (
            "bear",
            observed - price_gap,
            "Another drop equal to the observed dollar gap.",
        ),
        ("base", observed, "The post-release price persists."),
        (
            "bull",
            observed + price_gap,
            "The regular close in the same Nasdaq feed is recovered.",
        ),
    ]
    return [
        {
            "label": label,
            "price_usd": round(price, 2),
            "price_return_pct": round((price / observed - 1) * 100, 2),
            "assumptions": assumption,
        }
        for label, price, assumption in cases
    ]


# This timestamp is later than the filings and independently collected market
# observations. Publishing code also gates availability on the review release.
AS_OF = "2026-12-02T23:32:51+00:00"
ETN_Q = "https://www.sec.gov/Archives/edgar/data/1551182/000155118226000040/etn-20260930.htm"
ETN_RELEASE = "https://www.sec.gov/Archives/edgar/data/1551182/000155118226000037/etn09302026exhibit99.htm"
ETN_SLIDES = "https://www.eaton.com/content/dam/eaton/company/investor-relations/quarterly-earnings/filings/2026/q3/q3-2026-analyst-presentation.pdf"
CRM_RELEASE = "https://www.sec.gov/Archives/edgar/data/1108524/000110852426000258/crm-q3fy27xexhibit991.htm"
CRM_PRIOR = "https://www.sec.gov/Archives/edgar/data/1108524/000110852426000187/crm-q2fy27xexhibit991.htm"
CRM_YEAR = "https://investor.salesforce.com/news/news-details/2026/Salesforce-Delivers-Record-Fourth-Quarter-Fiscal-2026-Results/default.aspx"
CRM_NASDAQ = "https://api.nasdaq.com/api/quote/CRM/info?assetclass=stocks"
CRM_YAHOO = "https://query1.finance.yahoo.com/v8/finance/chart/CRM?period1=1796216400&period2=1796254194&interval=1m&includePrePost=true"


def source(label, url):
    return {"label": label, "url": url}


ISSUERS = {
    "ETN": {
        "as_of_utc": AS_OF,
        "summary": "Eaton targets delivery of about $18.86B of its $26.2B firm backlog within twelve months. Its December 2 close implied 33.5× the midpoint of guided FY26 free cash flow.",
        "evidence": [
            "The September 30 10-Q, accepted November 3 at 12:07 ET, puts 72% of firm backlog in the twelve-month delivery window. A scheduled delivery can slip. Electrical Americas book-to-bill was 1.3×, Electrical Global 1.1× and Aerospace 1.2×.",
            "September-quarter Electrical Americas margin reached 29.8%, up 230 basis points sequentially but down 50 year over year. Electrical Global reached 21.1%, up 200 year over year. Aerospace fell 100 basis points to 24.9%. Global backlog rose 121% in total and 77% organically.",
            "The U.S. Census October estimate put private data-center construction at a $105.19B annual rate versus $97.39B in September (+8.0%). This supports end-market demand. On the November 3 call, Eaton's CEO described seasonal margins and a learning curve at its new transformer plant, both relevant to conversion.",
            "Nine-month operating cash was $2.943B and capex $0.721B. FCF of $2.222B grew 12.2%. Management's $3.9B–$4.3B FY26 FCF guidance therefore requires $1.678B–$2.078B in Q4. It guides Q4 organic sales growth to 13%–15% and segment margin to 25.4%–25.8%.",
        ],
        "valuation": "At the $352.11 December 2 regular close, midpoint FY26 guidance implies 33.7× GAAP EPS, 25.6× adjusted EPS and a 3.0% FCF yield at constant Q3 diluted shares. Three-year price sensitivities use the guided FY26 cash range, 0%/10%/15% annual FCF growth and 25×/30×/35× terminal FCF versus today's implied 33.5×. Excludes dividends, trading costs, dilution and any Mobility distribution. Scenario weights and expected total return are unknown.",
        "scenarios": etn_scenarios(3),
        "missing": "Realized shipment timing, Q4 cash collection, normalized post-separation FCF, diluted shares and the eventual exit multiple. Individual backlog delivery cohorts are not disclosed.",
        "confirmation": "Look for Q4 organic growth ≥13%, segment margin ≥25.4% and full-year FCF ≥$3.9B. Assess FY27 FCF per diluted share on a comparable post-Mobility basis when management provides the bridge.",
        "invalidation": "Q4 FCF below $1.678B fails the FY26 cash-floor case. A reduction in the 72% firm delivery target or backlog cancellations alongside lower margins would undermine the conversion thesis.",
        "trigger": "Reassess on an Eaton guidance update, Mobility transaction terms or its Q4/FY26 release. Compare fresh Q4 figures against the cash and margin floors and reprice the published scenarios at the contemporaneous mark.",
        "watch": "Compare prospective equity gains with cash and an industrials benchmark. Holding cash avoids a single-company multiple contraction while the Q4 cash hurdle is outstanding.",
        "sources": [
            source("Eaton Q3 10-Q, Note 3 and segment tables", ETN_Q),
            source("Eaton Q3 operating results and Q4 guidance", ETN_RELEASE),
            source(
                "Eaton Q3 presentation, slides 8–14 and cash reconciliation", ETN_SLIDES
            ),
            source(
                "Census private construction monthly series, seasonally adjusted",
                "https://www.census.gov/construction/c30/xlsx/privsatime.xlsx",
            ),
            source(
                "Eaton Q3 call transcript, analyst questions on 2027 margins",
                "https://stockanalysis.com/stocks/etn/transcripts/721435-q3-2026/",
            ),
            source(
                "Eaton regular-session price history",
                "https://finance.yahoo.com/quote/ETN/history/",
            ),
        ],
    },
    "CRM": {
        "as_of_utc": AS_OF,
        "summary": "Salesforce growth excluding disclosed Informatica revenue accelerated to 8.8% from 6.4% in Q2. Nine-month cash flow was nearly flat. The first independent after-hours sources show an approximately 11% decline from their respective closes.",
        "evidence": [
            "The October-quarter earnings 8-K was accepted December 2 at 16:06:37 ET. Revenue of $11.630B exceeded the prior $11.50B guidance ceiling by $130M. Removing $470M of Informatica sales and comparing with $10.259B gives 8.8% growth. Q2's equivalent was ($11.345B − $0.456B) / $10.236B − 1 = 6.4%. FX and other acquisitions remain in this bridge.",
            "Q3 FCF fell to $1.466B from $2.177B. Nine-month FCF rose 0.5% to $9.120B. Quarterly FCF per diluted share fell to $1.78 from $2.29 despite a lower share count. Quarterly interest expense rose to $467M from $67M. The $25B accelerated buyback reduced the outstanding share count by 14%.",
            "FY27 revenue guidance is $46.25B–$46.40B. The FCF growth guide of 4%–5% on FY26's $14.402B implies $5.858B–$6.002B in Q4 versus $5.323B a year earlier. Q4 cRPO growth guidance slows to about 9% nominal from 14% reported in Q3. Dollar FX headwinds and the acquisition anniversary affect comparisons.",
            "At 18:30 ET Nasdaq showed $171.27 versus its $192.14 regular close (−10.86%). At 18:29:49 ET Yahoo reported $171.1479 versus its $192.37 regular close (−11.03%). These indicative extended-hours observations preceded the next regular session. No trader-specific fill or causal attribution is established.",
        ],
        "valuation": "At the $171.27 Nasdaq post-release mark, FY27 midpoint multiples were 16.1× GAAP and 9.9× adjusted earnings. At 807M guided Q4 diluted shares, midpoint FY27 FCF implies a 10.9% yield. Deducting guided stock compensation of 9% of midpoint sales gives a 7.9% sensitivity. GAAP includes investment gains and adjusted earnings exclude stock compensation. The 1–20-session scenarios use one observed earnings gap as a stress scale. None estimates a probability or an executable price.",
        "scenarios": crm_event_scenarios(),
        "missing": "A regular-session post-release confirmation, detailed October-quarter acquisition and working-capital disclosures, and evidence that full-year collections can overcome the $5.858B Q4 cash requirement. Other acquisitions and FX prevent a pure organic estimate.",
        "confirmation": "For the event, compare the first regular-session close with $171.27 and $192.14. For cash conversion, verify at least $5.858B Q4 FCF and roughly 9% nominal Q4 cRPO growth against management's guidance.",
        "invalidation": "A regular close below $171.27 fails immediate price stabilization. Q4 FCF below $5.858B misses the implied FY27 floor. A subsequent guide cut or further contractions in comparable per-share cash would weaken the operating case.",
        "trigger": "Recheck price and spreads during the December 3 regular session and compare the close with both Nasdaq references. Incorporate the October 10-Q when filed and test collections when FY27 results arrive.",
        "watch": "Cash preserves event optionality and diversified software exposure spreads issuer risk. A short-dated call can lose its premium if implied volatility drops even when shares stabilize.",
        "sources": [
            source("Salesforce FY27 Q3 earnings exhibit and cash tables", CRM_RELEASE),
            source("Salesforce FY27 Q2 report and prior guidance", CRM_PRIOR),
            source("Salesforce FY26 FCF comparison", CRM_YEAR),
            source("Nasdaq after-hours and regular-session prices", CRM_NASDAQ),
            source("Yahoo Finance independently timestamped CRM chart", CRM_YAHOO),
        ],
    },
}


def issuer_case(symbol, horizon):
    """Select the horizon of the original opportunity without changing its rules."""
    row = dict(ISSUERS[symbol])
    if symbol == "ETN" and "quarter" in horizon.lower():
        row.update(
            valuation="For the next reporting cycle, apply 25×/30×/35× to $3.9B/$4.1B/$4.3B FY26 FCF with 389.6M diluted shares. The December 2 close of $352.11 implied 33.5× midpoint FCF. Outcomes assume an earnings-date revaluation at those multiples and exclude dividends, costs and any Mobility distribution. No calibrated weights or expected total return are available.",
            scenarios=etn_scenarios(0),
            missing="Q4 actual organic sales, margins and cash. Eaton disclosed the firm delivery schedule but has not quantified realized shipments from the September backlog cohort.",
        )
    return row
