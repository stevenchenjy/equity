"""Extract all reported Item 2.02 filings, directly on acceptance, without a future 10-Q join."""

import argparse
import json
import time
import requests
import pandas as pd
from market import END, NAMES, OLD, CACHE, HERE, digest


def extract(fetch=False):
    events = []
    sources = []
    for s in NAMES:
        cik = int(json.loads((OLD / f"sec_{s}.json").read_bytes())["cik"])
        root = OLD / f"submissions_CIK{cik:010d}.json"
        j = json.loads(root.read_bytes())["filings"]
        parts = [(root, j["recent"])]
        for rec in j["files"]:
            if rec["filingTo"] < "2020-12-01" or rec["filingFrom"] > END:
                continue
            name = "submissions_" + rec["name"]
            file = OLD / name if (OLD / name).exists() else CACHE / name
            if not file.exists():
                if not fetch:
                    raise FileNotFoundError(file)
                time.sleep(0.20)
                r = requests.get(
                    "https://data.sec.gov/submissions/" + rec["name"],
                    headers={
                        "User-Agent": "Equity academic financial research research@public.example.org"
                    },
                    timeout=30,
                )
                r.raise_for_status()
                r.json()
                file.write_bytes(r.content)
            parts.append((file, json.loads(file.read_bytes())))
        for f, rows in parts:
            sources.append(dict(symbol=s, file=f.name, sha256=digest(f)))
            for form, item, acc, when in zip(
                rows["form"],
                rows["items"],
                rows["accessionNumber"],
                rows["acceptanceDateTime"],
                strict=True,
            ):
                if (
                    form == "8-K"
                    and "2.02" in str(item).replace(" ", "").split(",")
                    and "2020-12-01" <= when[:10] <= END
                ):
                    events.append((s, acc, when))
    receipt = HERE / "sec_sources.json"
    if receipt.exists():
        if sources != json.loads(receipt.read_text()):
            raise ValueError("SEC archive vintage changed")
    elif fetch:
        receipt.write_text(json.dumps(sources, indent=2) + "\n")
    df = (
        pd.DataFrame(events, columns=["symbol", "accession", "accepted_8k"])
        .drop_duplicates()
        .sort_values(["symbol", "accepted_8k"])
    )
    if df.accession.duplicated().any():
        raise ValueError("Ambiguous SEC receipt")
    return df


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--fetch", action="store_true")
    print(len(extract(p.parse_args().fetch)), "filings")
