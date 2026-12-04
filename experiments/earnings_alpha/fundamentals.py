"""As-filed seasonal innovations. Accept only original, timestamped SEC observations."""

import json, zipfile
from datetime import date
import pandas as pd
from paths import CACHE, csv

TAGS = {
    "eps": ["EarningsPerShareDiluted", "EarningsPerShareBasic"],
    "sales": [
        "RevenueFromContractWithCustomerExcludingAssessedTax",
        "Revenues",
        "SalesRevenueNet",
    ],
    "cash": ["NetCashProvidedByUsedInOperatingActivities"],
    "income": ["NetIncomeLoss", "ProfitLoss"],
}


def run():
    p = pd.read_csv(CACHE / "panel.csv.gz")
    out = []
    with (
        zipfile.ZipFile(CACHE / "companyfacts.zip") as z,
        zipfile.ZipFile(CACHE / "submissions.zip") as sub,
    ):
        for cik, g in p.groupby("cik"):
            name = f"CIK{cik:010d}.json"
            j = json.loads(z.read(name))["facts"].get("us-gaap", {})
            meta = json.loads(sub.read(name))["filings"]
            clocks = {}
            for part in [
                meta["recent"],
                *(
                    json.loads(sub.read(el["name"]))
                    for el in meta["files"]
                    if el["filingTo"] >= "2018-01-01"
                ),
            ]:
                clocks.update(zip(part["accessionNumber"], part["acceptanceDateTime"]))
            tagged = {}
            g = g.sort_values("available")
            for field, tags in TAGS.items():
                first = {}
                for idx, tag in enumerate(tags):
                    rows = (
                        j.get(tag, {})
                        .get("units", {})
                        .get("USD/shares" if field == "eps" else "USD", [])
                    )
                    for v in rows:
                        if (
                            v.get("form") not in ("10-Q", "10-K")
                            or v.get("end", "") < "2017"
                            or not v.get("start")
                        ):
                            continue
                        start = date.fromisoformat(v["start"])
                        end = date.fromisoformat(v["end"])
                        length = (end - start).days
                        if not (
                            60 <= length <= 110
                            or field == "cash"
                            and 150 <= length <= 385
                            or field == "income"
                            and 330 <= length <= 385
                        ):
                            continue
                        at = clocks.get(v["accn"])
                        key = (start, end)
                        if not at:
                            continue
                        # The time is compared as UTC. An older original figure takes precedence over recast comparatives.
                        old = first.get(key)
                        item = (at, idx, float(v["val"]), end, length, v["accn"])
                        if old is None or item[:2] < old[:2]:
                            first[key] = item
                tagged[field] = sorted(first.values())
            for r in g.itertuples():
                at = (
                    pd.Timestamp(r.available)
                    .tz_convert("UTC")
                    .strftime("%Y-%m-%dT%H:%M:%S")
                )
                acc = r.accepted[:19]
                row = {"accession": r.accession, "symbol": r.symbol}
                rd = date.fromisoformat(r.price_day)
                for field, rows in tagged.items():
                    eligible = [v for v in rows if v[0][:19] <= at and v[3] <= rd]
                    if not eligible:
                        continue
                    if field == "income":
                        eligible = [
                            v
                            for v in eligible
                            if v[4] >= 330 and (rd - v[3]).days <= 470
                        ]
                        if eligible and r.marketcap > 0:
                            row["earnings_yield"] = (
                                max(eligible, key=lambda v: v[3])[2] / r.marketcap
                            )
                        continue
                    elig = [v for v in eligible if (rd - v[3]).days <= 170]
                    if not elig:
                        continue
                    cur = max(elig, key=lambda v: (v[3], -v[4]))
                    prev = [
                        v
                        for v in eligible
                        if 347 <= (cur[3] - v[3]).days <= 382
                        and abs(cur[4] - v[4]) <= 14
                        and v[1] == cur[1]
                    ]
                    if not prev:
                        continue
                    old = min(prev, key=lambda v: abs((cur[3] - v[3]).days - 365))
                    den = r.price if field == "eps" else abs(old[2])
                    if den <= 0:
                        continue
                    x = (cur[2] - old[2]) / den
                    row[field + "_seasonal"] = x
                    if 0 <= (rd - date.fromisoformat(cur[0][:10])).days <= 3:
                        row[field + "_release_innovation"] = x
                out.append(row)
    csv(CACHE / "financials.csv.gz", pd.DataFrame(out))


if __name__ == "__main__":
    run()
