"""Five Below's dated December earnings evidence for the existing opportunity register."""

from datetime import date

from experiments.phase_vi.shadow.common import NY, next_session, stamp

REVIEWED = "2026-12-03T00:01:20+00:00"
ACCEPTED = "2026-12-02T21:09:37+00:00"
ACCESSION = "0001177609-26-000083"
RELEASE = "https://www.sec.gov/Archives/edgar/data/1177609/000117760926000083/q32026fivebelowexhibit991.htm"
PRIOR = "https://www.sec.gov/Archives/edgar/data/1177609/000117760926000023/q22026fivebelowexhibit991.htm"
CHART = "https://query1.finance.yahoo.com/v8/finance/chart/FIVE?range=1d&interval=1m&includePrePost=true"
REGULAR = 207.2599945
EXTENDED = 222.89


def active(cutoff):
    end = date(2026, 12, 2)
    for _ in range(20):
        end = next_session(end)
    return stamp(REVIEWED) <= cutoff and cutoff.astimezone(NY).date() <= end


def event():
    return dict(
        ticker="FIVE",
        form="8-K",
        filing_date="2026-12-02",
        accession_number=ACCESSION,
        source_url=RELEASE,
        accepted_at=ACCEPTED,
    )


def review():
    scenarios = []
    for label, eps, multiple in (
        ("bear", 10.57, 17),
        ("base", 10.69, 20),
        ("bull", 10.81, 23),
    ):
        value = eps * multiple
        scenarios.append(
            dict(
                label=label,
                price_usd=round(value, 2),
                price_return_pct=round(100 * (value / EXTENDED - 1), 2),
                assumptions=f"${eps:.2f} adjusted FY26 EPS at an illustrative {multiple}×.",
            )
        )
    return dict(
        as_of_utc=REVIEWED,
        summary="Five Below beat its comparable-sales guide and raised adjusted earnings guidance. At $222.89 after hours, the shares already reflected much of the improvement.",
        evidence=[
            "Quarterly sales of $1.30 billion rose 25.4%. Comparable sales rose 15.9% against the September guide of 8–10%. Adjusted quarterly EPS rose from $0.68 to $1.55.",
            "FY26 adjusted diluted EPS guidance rose from $9.83–10.31 to $10.57–10.81, a 6.2% midpoint increase. Management guides to 4–6% holiday-quarter comparable growth.",
            "A chart observation at 18:36:28 ET was $222.89, up 7.54% from the $207.26 pre-release close. Its timestamp precedes the 19:01 ET retrieval. The trade carries no executable bid or offer.",
        ],
        valuation="The after-hours observation implies 20.85× updated midpoint adjusted EPS versus 20.58× at the pre-release close on prior guidance. FY26 GAAP guidance of $12.89–13.13 includes tariff refund benefits. The illustrative multiples below measure valuation sensitivity. There is no calibrated event-horizon probability or expected return.",
        scenarios=scenarios,
        missing="A regular-session reaction and execution terms. Durable holiday demand, normalized margin and a validated 1–20-session probability distribution remain unresolved.",
        confirmation="Holiday-quarter comparable sales at or above the 4% guidance floor with adjusted EPS guidance intact.",
        invalidation="A comparable-sales result below 4% or a reduction in adjusted EPS guidance would undermine the operating thesis.",
        trigger="Compare the December 3 regular close with $207.26 and $222.89, then check any holiday sales update against the 4–6% range.",
        watch="Event-horizon research only. Cash and ordinary shares are the baseline alternatives. An options spread requires timestamped terms and executable net pricing.",
        sources=[
            dict(label="Q3 earnings and new guidance", url=RELEASE),
            dict(label="Prior guidance", url=PRIOR),
            dict(label="Timestamped after-hours chart", url=CHART),
        ],
    )
