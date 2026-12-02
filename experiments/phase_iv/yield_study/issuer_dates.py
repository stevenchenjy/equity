"""Issuer declaration corroboration for Verizon and Chevron, including the actual 2024 settlement change."""

import hashlib
import json
import re
import sys
from pathlib import Path

import pandas as pd
from common import CACHE, DATA, P3, read_manifest, restore_or_verify, save, sha
from japan import get

URL = {
    "CVX": "https://chevroncorp.gcs-web.com/stock-information/dividend-history",
    "VZ": "https://www.verizon.com/about/investors/dividend-history",
}


def pin():
    from bs4 import BeautifulSoup

    rowlist = []
    sources = {}
    events = pd.read_csv(P3 / "data/corporate_actions.csv.gz", parse_dates=["date"])
    for s, u in URL.items():
        b = get(u)
        sources[s] = {"url": u, "sha256": sha(b)}
        soup = BeautifulSoup(b, "html.parser")
        for tr in soup.select("tr"):
            values = [
                td.get_text(" ", strip=True)
                for td in tr.find_all(["td", "th"], recursive=False)
            ]
            if len(values) != 5 or not re.match(
                r"^\d{1,2}/\d{1,2}/\d{2,4}$", values[0]
            ):
                continue
            if s == "CVX":
                declared, record, paid, amount, kind = values
                if kind != "Cash":
                    continue
                record = pd.to_datetime(record, format="mixed", errors="coerce")
                if pd.isna(record) or not pd.Timestamp(
                    "2020-08-27"
                ) <= record <= pd.Timestamp("2026-12-31"):
                    continue
                declared = pd.to_datetime(declared, format="mixed")
                paid = pd.to_datetime(paid, format="mixed")
                cash = float(re.search(r"\d+(?:\.\d+)?", amount).group())
                within = events[
                    (events.symbol == s)
                    & (events.kind == "dividends")
                    & (abs(events.amount - cash) < 1e-7)
                    & (events.date <= record)
                    & (events.date >= record - pd.Timedelta(days=4))
                ]
                if len(within) != 1:
                    continue
                ex = within.date.iloc[0]
            else:
                declared, ex, record, paid, amount = values
                cash = float(re.search(r"\d+(?:\.\d+)?", amount).group())
                declared = pd.to_datetime(declared)
                ex = pd.to_datetime(ex)
                paid = pd.to_datetime(paid)
            if pd.Timestamp("2020-08-27") <= ex <= pd.Timestamp("2026-11-30"):
                rowlist.append([s, ex, cash, declared, "Cash", paid])
    df = (
        pd.DataFrame(
            rowlist, columns=["symbol", "ex", "cash", "declared", "type", "paid"]
        )
        .drop_duplicates()
        .sort_values(["symbol", "ex"])
    )
    if df.duplicated(["symbol", "ex"]).any() or df.symbol.nunique() != 2:
        raise ValueError("issuer ambiguity")
    file = "issuer_declared.csv.gz"
    save(df, CACHE / file)
    (DATA / "issuer_dates_manifest.json").write_text(
        json.dumps(
            {"sources": sources, "files": {file: sha((CACHE / file).read_bytes())}},
            indent=2,
        )
        + "\n"
    )


if __name__ == "__main__":
    restore_or_verify("issuer_dates_manifest.json", pin, globals())
