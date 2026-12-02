# Phase II data and validation

The price panel contains 13 exchange-traded funds on 5,512 US equity sessions from January 3, 2005 through November 30, 2026. SH starts June 21, 2006. TQQQ and SQQQ start February 11, 2010, the first available trading quotes. All other funds cover every session. The previous study ended December 31, 2025. Phase II adds 229 market sessions through the last completed calendar month. The data audit checks quotes, adjustments and dates. Strategy selection and testing use the separate study protocol. [Phase I data audit](../multi_strategy/DATA.md) · [Phase II design](DESIGN.md)

| Input | Meaning |
| --- | --- |
| `data/prices.csv.gz` | Wide table of USD adjusted closes for SPY, QQQ, IEF, GLD, TQQQ, SQQQ, SH, IWD, IWF, TLT, IWM, EFA and EEM. Pre-listing cells are empty. |
| `data/rates.csv.gz` | Date and decimal annualized three-month US Treasury constant-maturity yield. There are 5,503 published observations from December 1, 2004 through November 30, 2026. |
| `data/source/` | Date-bounded extracts from Yahoo Finance, Nasdaq, the Federal Reserve Board and ProShares. No live quote metadata enters the files. The long preserved price history contains the vendor's close, adjusted close, volume, distributions and splits. |
| `data/receipts.json` | Source URL, retrieval time, full response hash and retained extract hash. Full responses may contain extraneous instruments, dates or metadata. Only relevant fields up to the cutoff are archived here. |
| `data/manifest.json` | Normalized CSV hashes, calendar identity, coverage, corporate actions, volume exceptions and numerical cross-checks. |

## Price units, distributions and trading history

Yahoo's split-adjusted close incorporates the change in share denomination. Its adjusted close also accounts for payouts. For every adjacent session the importer reconciles the adjusted gross return against the current split-adjusted close divided by the previous close minus the ex-date distribution. Across all instruments the largest discrepancy was 0.01819 basis points. The simulation uses fractional total-return units. Exchange share counts, the timing of dividend cash availability, taxes, closing auction depth and actual fills require different data. [Yahoo adjusted-close methodology](https://help.yahoo.com/kb/SLN28256.html)

All eight TQQQ splits, two SH reverse splits and eight SQQQ reverse splits agree by date and ratio with the issuer's complete split table. The November 20, 2025 SQQQ reverse split was one-for-five. The corresponding sponsor record lists the old and new CUSIPs and the same ticker. IWF's April 29, 2026 four-for-one split agrees with its issuer tax filing. The QQQ series continues through its December 2025 conversion from a unit investment trust to an open-end ETF. Invesco reports its benchmark objective and trading mechanics continued. The importer uses the observed history for each named ETF and verifies the returned symbol. [ProShares split history](https://www.proshares.com/resources/data-downloads) · [SQQQ split announcement](https://www.proshares.com/press-releases/proshares-announces-etf-share-splits5) · [IWF Form 8937](https://www.ishares.com/us/literature/tax-information/form-8937-ishares-russell-1000-growth-etf-4-28-26.pdf) · [QQQ fund conversion](https://www.invesco.com/qqq-etf/en/market-outlook/whats-new-about-qqq.html)

SQQQ has 29 observations with positive closes and zero reported split-adjusted volume, all between February 11 and April 12, 2010. Its eight reverse splits rescale historical share units. The archived source cannot distinguish rounding from a lack of turnover on those dates. Those prices can describe the series, while simulated executions requiring liquidity should begin after April 12, 2010. Every other eligible quote has positive volume. Gaps after listing and unexpected zero-volume quotes fail validation. The inverse and leveraged ETFs have their own observed daily compounded paths, fund expenses and tracking differences. [SQQQ objective and inception](https://www.proshares.com/our-etfs/leveraged-and-inverse/sqqq)

## Independent checks and previous results

- Each ETF's session dates must match the XNYS calendar after its first quote. The calendar fingerprint for `exchange_calendars==4.11.3` is `78632e6b47a17aafe3e2075d4ca2f734c6a0f486454e6ff93d0ff243d7600107`. The verification script hashes newline-delimited ISO dates including a trailing newline. This detects missing sessions shared across all providers as well as ticker-specific gaps. [Exchange calendar implementation](https://github.com/gerrymanoim/exchange_calendars)
- Nasdaq independently supplies November 2025 split-adjusted closes for all 13 ETFs. The importer compares all 247 instrument-dates, including the SQQQ and TQQQ split date. The largest price-level discrepancy was 0.00054 basis points. This check covers that month. Other dates rely on the calendar, vendor action checks, overlapping prior history, and the issuer split table where applicable. [Nasdaq ETF historical quotes](https://www.nasdaq.com/market-activity/etf/spy/historical)
- As-of vintage differences have a measurable upper bound over the Phase I overlap. For the eight shared ETFs, all session dates match, and the largest absolute difference across daily gross returns is 0.03285 basis points in IEF. All 5,275 overlapping Treasury observations match exactly. No return is spliced into the new snapshot.
- This universe samples existing ETFs retained after the fact. The foreign markets underlying EFA and EEM can close before the US fund, and the USD market price includes currency and premium/discount effects. These are investable basket returns, with limited inference about failed funds, constituent-level stock selection, borrow fees or historic point-in-time membership. Inputs from 2026 were publicly available when the study was designed. The data cutoff alone does not establish prospective blindness.

## Treasury carry

The importer extracts the Board's H.15 investment-basis three-month yield (`RIFLGFCM03_N.B`, FRED `DGS3MO`), converts percent to decimal, discards unpublished entries and preserves each observation date. The longest interval between published values is four calendar days. Apply the Phase I rule in the study engine, using the most recent observation available at least seven calendar days before the accrual end. The rate is a historical proxy for cash and base financing, subject to publication and data vintage limits. Account-specific interest and margin spreads depend on brokerage terms. [Federal Reserve H.15](https://www.federalreserve.gov/releases/h15/) · [Series definition](https://fred.stlouisfed.org/series/DGS3MO)

## Reproduction

From the isolated research checkout, normal verification uses the standard library and the immutable Phase I input files alongside this directory.

```sh
cd experiments/phase_ii
python3 data_io.py
python3 -m unittest -v test_data_ii
```

`data_io.py` hashes the frozen extracts, rebuilds both CSVs in memory, reconciles corporate actions, compares the previous study, and verifies the saved manifest and the exact decompressed CSV bytes. `python3 data_io.py --fetch --data /tmp/equity-phase-ii-new-vintage` captures a separate vintage in a new directory using `curl_cffi==0.15.0`. Vendors can revise history. Published research uses the frozen inputs above.
