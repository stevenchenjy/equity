"""Extract dated Item 2.02 releases, retaining former corporate names and issuers."""

import json, zipfile
import pandas as pd
from paths import CACHE, dump, csv, sha


def run():
    events = []
    issuers = {}
    end = "2026-12-03"
    with (
        zipfile.ZipFile(CACHE / "companyfacts.zip") as facts,
        zipfile.ZipFile(CACHE / "submissions.zip") as subs,
    ):
        known = set(subs.namelist())
        for root in sorted(facts.namelist()):
            if root not in known:
                continue
            j = json.loads(subs.read(root))
            cik = int(j["cik"])
            fl = j.get("filings", {})
            events0 = []
            parts = [fl.get("recent", {})]
            for part in fl.get("files", []):
                if (
                    part.get("filingTo", "") >= "2020-12-01"
                    and part.get("filingFrom", "") <= end
                    and part["name"] in known
                ):
                    parts.append(json.loads(subs.read(part["name"])))
            for part in parts:
                for typ, items, acc, when, doc in zip(
                    *(
                        part.get(k, [])
                        for k in (
                            "form",
                            "items",
                            "accessionNumber",
                            "acceptanceDateTime",
                            "primaryDocument",
                        )
                    )
                ):
                    if (
                        typ == "8-K"
                        and "2.02" in str(items).replace(" ", "").split(",")
                        and "2020-12-01" <= when[:10] <= end
                    ):
                        events0.append((cik, acc, when, doc))
            if events0:
                issuers[cik] = dict(
                    name=j.get("name"),
                    tickers=j.get("tickers", []),
                    former=j.get("formerNames", []),
                    sic=j.get("sic"),
                    exchanges=j.get("exchanges", []),
                )
                events.extend(events0)
    f = (
        pd.DataFrame(events, columns=["cik", "accession", "accepted", "doc"])
        .drop_duplicates("accession")
        .sort_values(["accepted", "cik"])
    )
    csv(CACHE / "filings.csv.gz", f)
    dump(CACHE / "issuers.json", issuers)
    dump(
        CACHE / "sec_sources.json",
        {
            n: {
                "sha256": sha(CACHE / (n + ".zip")),
                "bytes": (CACHE / (n + ".zip")).stat().st_size,
            }
            for n in ("submissions", "companyfacts")
        },
    )
    print(len(f), len(issuers))


if __name__ == "__main__":
    run()
