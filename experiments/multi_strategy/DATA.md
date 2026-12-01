# Price and cash-rate inputs

The frozen panel covers 5,283 US equity trading sessions from January 3, 2005 through December 31, 2025. Six funds have observations throughout. SH begins June 21, 2006, and TQQQ begins February 11, 2010. These dates are the first market prices in the feed. ProShares gives February 9 as TQQQ's fund inception. Dates before a fund's first quote remain empty. [ProShares TQQQ](https://www.proshares.com/our-etfs/leveraged-and-inverse/tqqq)

| File | Unit and purpose |
| --- | --- |
| `data/prices.csv.gz` | One row per session, one USD adjusted close per ticker. Cross-sectional weights use return ratios, not relative price levels. |
| `data/rates.csv.gz` | One observation date and annual Treasury yield in decimal units, from December 1, 2004 through December 31, 2025. |
| `data/raw/` | Nine compressed original response bodies. The Fed response spans dates outside this experiment. Yahoo metadata describes the retrieval date. The importer restricts the research series to the declared dates and fields. |
| `data/receipts.json` | Public URL, UTC capture time and SHA-256 of each decompressed response. |
| `data/manifest.json` | Normalized CSV hashes, date coverage, distribution checks, split counts and unchanged-price counts. |

## Prices and corporate actions

Prices come from Yahoo Finance's public daily chart response, captured December 1, 2026. `meta.symbol`, currency, instrument type and exchange time zone must match the expected ETF. Daily quote timestamps identify sessions in New York local time. Their intraday clock value does not establish when a closing price became available. The simulator uses the following session's close for orders from end-of-session signals. [Yahoo's adjusted-close methodology](https://help.yahoo.com/kb/SLN28256.html)

The inputs represent units of a total-return series. Changes in the units reflect price movement, splits, reinvested distributions and fund expenses. The simulator can model short exposure using these same ratios because a short owes the distribution. Actual cash and margin flows would depend on dividend pay dates. Research fill prices and units are expressed on the adjusted basis. They cannot reconstruct the historical number of shares or an exchange print. The paper funds' spreads, slippage, financing and borrow are modeled independently.

As a vendor-internal consistency check, the importer compares each adjusted daily gross return with `split_adjusted_close[t] / (split_adjusted_close[t-1] - cash_distribution[t])`. Yahoo's raw close field already incorporates splits on this basis. The check includes both dividend and capital-gain event groups. Across all eight instruments and all adjacent sessions, the largest discrepancy is 0.02041 basis points. A discrepancy over one basis point rejects the input. One IEF distribution from December 31, 2004 arrived just outside the request window and was excluded. The input retained eight TQQQ splits and two SH reverse splits during the study. Their historical fund returns therefore reflect actual daily resets, ongoing fund costs and tracking differences. [Yahoo's adjustment formula](https://help.yahoo.com/kb/SLN28256.html) · [ProShares SH](https://www.proshares.com/our-etfs/leveraged-and-inverse/sh)

Independent spot checks compare final-2024 to final-2025 adjusted closes with the issuer's 2025 market-price total returns. IWD, IWF and IEF match the published rounded values of 15.68%, 18.33% and 8.03%, respectively, to within one basis point. The tests enforce this comparison. The check covers three funds for one year. For the rest of the panel the exchange calendar, positive trading volume and the vendor-internal corporate-action reconciliation provide the main validation. [IWD calendar-year performance](https://www.ishares.com/us/products/239708/ishares-russell-1000-value-etf) · [IWF calendar-year performance](https://www.ishares.com/us/products/239706/ishares-russell-1000-growth-etf-iwf) · [IEF calendar-year performance](https://www.ishares.com/us/products/239456/ishares-710-year-treasury-bond-etf)

## Calendar, gaps and stale data

The SPY index must match the SHA-256 of the independently constructed XNYS session calendar. Each fund's date sequence must match every session from its first available price. Duplicate dates, missing values inside that interval, non-positive prices and non-positive or missing daily volume fail admission. Across the eight funds, there were zero missing expected sessions or zero-volume observations. Unchanged daily closes do occur, most frequently in SH (115). All had reported positive volume. Price-level or volume checks alone cannot identify a vendor repeating a plausible value. The prices are never interpolated or carried forward. [exchange_calendars](https://github.com/gerrymanoim/exchange_calendars)

## Cash and financing

The Federal Reserve Board's H.15 column `RIFLGFCM03_N.B` is the daily three-month Treasury constant-maturity yield quoted on an investment basis (FRED series `DGS3MO`). The importer converts percent to decimal and preserves the original observation date. Missing holidays stay absent. The longest interval between the 5,275 observed dates is four calendar days. The runner selects the latest observed rate at least seven calendar days before the accrual end, rejects an observation more than fifteen days old and uses actual elapsed days over 365. Check `run.known_rates` and `engine.simulate` for these conventions. The resulting benchmark models cash accrual. A brokerage sweep, an individual bill, or a rolling fund can earn a different return. Repo or broker financing spreads are scenario assumptions. [Federal Reserve H.15](https://www.federalreserve.gov/releases/h15/) · [DGS3MO series definition](https://fred.stlouisfed.org/series/DGS3MO)

## Selection and point-in-time limits

These eight surviving ETFs were selected retrospectively to represent broad US equity, the Nasdaq-100, duration, gold, inverse and leveraged exposure, and Russell 1000 value and growth styles. Findings apply to this named basket. They cannot measure failure rates for discontinued funds, stock-selection alpha, historical borrow availability, or the implementation costs of reconstituting the underlying indices. Style returns are realized ETF returns and require no historical constituent reconstruction. Building stock-level factor portfolios would require survivorship-aware membership, delistings and qualifying archival filing timestamps.

Both sources are current historical vintages with possible corrections. A later split or distribution rescales all earlier adjusted closes for a given ETF by the same factor. Percentage returns, within-fund moving-average comparisons and rolling mean-centered log ratio signals cancel this factor. Absolute adjusted-price rules and fixed historical share quantities would need a different input contract. The cash-rate observation lag allows for publication delay. Vintage revisions are still possible. The frozen raw files make this specific experiment repeatable.

The maintained code's `admit_market_history_baseline.py` and `market_backup.py` intentionally preserve as-supplied unadjusted observations. At inspection the production `market_close_history.local.csv` contained 1,987 rows spanning August 28 to November 30, 2026, with only SPY and QQQ in common with this basket. Its price-basis field explicitly requires corporate-action review. That archive supports recent operational evidence. The isolated experiment uses the public series above and reads its own frozen inputs at run time.

## Reproduction

Run from this experiment directory. The offline verifier and tests use the Python standard library. The verifier decompresses the original responses, validates their hashes and source URLs, rebuilds both normalized CSVs in memory, and compares their exact contents and audit manifest to disk.

```sh
python3 market_data.py
python3 -m unittest -v test_market_data
```

`python3 market_data.py --rebuild` regenerates the normalized tables from the saved responses. To fetch a separate new vintage, install `curl_cffi==0.15.0` in a research environment and run `python3 market_data.py --fetch --data /tmp/equity-new-vintage`. Supply a fresh destination for each capture. Vendor updates can change values or metadata, so use the repository snapshot to reproduce the published outcomes.

To independently regenerate the calendar fingerprint, use `exchange_calendars==4.11.3` in a separate environment. This extra package is optional for ordinary offline research runs.

```python
from hashlib import sha256
import exchange_calendars as xc

calendar = xc.get_calendar('XNYS', start='2004-12-01', end='2025-12-31')
dates = calendar.sessions_in_range('2005-01-01', '2025-12-31').strftime('%Y-%m-%d')
print(len(dates), sha256(('\n'.join(dates) + '\n').encode()).hexdigest())
```

Expected output is `5283 c4c221d615bf825a36a375bc8481e42e4429623520e6b3257ffae56f820ffd77`.
