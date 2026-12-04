"""A bounded deterministic SEC research queue. Bind facts to filing availability."""

import gzip, json, time, threading, os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from urllib.request import Request, urlopen
from experiments.market_wide.common import CACHE, OUT, write_json

UA = "Equity public financial research contact research@public.example.org"


def download(url):
    if os.environ.get("EQUITY_WIDE_OFFLINE") == "1":
        raise FileNotFoundError("public source not in retained vintage")
    with urlopen(Request(url, headers={"User-Agent": UA}), timeout=12) as r:
        return r.read()


def recent(symbols, at):
    table = json.loads(download("https://www.sec.gov/files/company_tickers.json"))
    lookup = {r["ticker"]: r["cik_str"] for r in table.values()}
    out = {}
    for s in symbols:
        if s not in lookup:
            continue
        cik = lookup[s]
        data = json.loads(
            download(f"https://data.sec.gov/submissions/CIK{cik:010d}.json")
        )
        r = data["filings"]["recent"]
        hits = []
        for form, acc, doc, when, items in zip(
            *(
                r[k]
                for k in (
                    "form",
                    "accessionNumber",
                    "primaryDocument",
                    "acceptanceDateTime",
                    "items",
                )
            )
        ):
            if form not in (
                "8-K",
                "6-K",
                "DEFA14A",
                "10-Q",
                "10-K",
                "SC 13D/A",
                "SCHEDULE 13D/A",
            ):
                continue
            date = datetime.fromisoformat(when.replace("Z", "+00:00"))
            if not 0 <= (at - date).total_seconds() / 86400 <= 7:
                continue
            hits.append(
                dict(
                    form=form,
                    accepted=when,
                    items=items,
                    accession=acc,
                    source=f"https://www.sec.gov/Archives/edgar/data/{cik}/{acc.replace('-', '')}/{doc}",
                )
            )
        out[s] = hits[:5]
    return out


def historical():
    import pandas as pd

    short = pd.read_csv(OUT / "shortlists.csv.gz")
    # A bounded expansion chosen exclusively by pre-2024 scanner frequency.
    ranked = (
        short[short.day < "2024-01-01"]
        .symbol.value_counts()
        .rename_axis("symbol")
        .reset_index()
        .sort_values(["count", "symbol"], ascending=[False, True])
    )
    symbols = list(ranked.head(180).symbol)
    folder = CACHE / "sec"
    folder.mkdir(exist_ok=True, parents=True)
    table = folder / "tickers.json"
    if not table.exists():
        table.write_bytes(download("https://www.sec.gov/files/company_tickers.json"))
    lookup = {r["ticker"]: r["cik_str"] for r in json.loads(table.read_text()).values()}
    lock = threading.Lock()
    clock = [0.0]

    def cached(url, name):
        p = folder / (name + ".gz")
        if not p.exists():
            with lock:
                time.sleep(max(0, 0.17 - (time.monotonic() - clock[0])))
                clock[0] = time.monotonic()
            raw = download(url)
            p.write_bytes(gzip.compress(raw, compresslevel=1, mtime=0))
        return json.loads(gzip.decompress(p.read_bytes()))

    def one(s):
        if s not in lookup:
            return []
        cik = lookup[s]
        tag = f"CIK{cik:010d}"
        events = []
        try:
            sub = cached("https://data.sec.gov/submissions/" + tag + ".json", tag)
            if s not in sub.get("tickers", []):
                return []
            rec = sub["filings"]["recent"]
            parts = [rec]
            for part in sub["filings"].get("files", []):
                if part.get("filingTo", "") >= "2021-01-01":
                    parts.append(
                        cached(
                            "https://data.sec.gov/submissions/" + part["name"],
                            part["name"],
                        )
                    )
            for rec in parts:
                for form, items, ts, acc in zip(
                    *(
                        rec[k]
                        for k in (
                            "form",
                            "items",
                            "acceptanceDateTime",
                            "accessionNumber",
                        )
                    )
                ):
                    if (
                        form == "8-K"
                        and "2.02" in str(items).split(",")
                        and "2021-01-01" <= ts[:10] <= "2026-12-03"
                    ):
                        events.append(
                            dict(
                                symbol=s,
                                kind="earnings",
                                accepted=ts,
                                acc=acc,
                                value=1.0,
                            )
                        )
            facts = cached(
                "https://data.sec.gov/api/xbrl/companyfacts/" + tag + ".json",
                tag + "-facts",
            )["facts"].get("us-gaap", {})
            net = facts.get("NetIncomeLoss", {}).get("units", {}).get("USD", [])
            assets = facts.get("Assets", {}).get("units", {}).get("USD", [])
            asof = {
                (v["end"], v["accn"]): v["val"] for v in assets if v.get("val", 0) > 0
            }
            first = {}
            for v in sorted(net, key=lambda t: (t.get("filed", ""), t["end"])):
                if (
                    v.get("form") not in ("10-Q", "10-K")
                    or "start" not in v
                    or v["end"] in first
                ):
                    continue
                if (
                    not 75
                    <= (pd.Timestamp(v["end"]) - pd.Timestamp(v["start"])).days
                    <= 108
                ):
                    continue
                a = asof.get((v["end"], v["accn"]))
                if a:
                    first[v["end"]] = (v["filed"], v["val"] / a, v["accn"])
            for date, (filed, ratio, acc) in first.items():
                prev = [
                    r
                    for d, r in first.items()
                    if 350 <= (pd.Timestamp(date) - pd.Timestamp(d)).days <= 380
                    and r[0] < filed
                ]
                if (
                    prev
                    and prev[-1][1] > ratio
                    and "2021-01-01" <= filed <= "2026-12-03"
                ):
                    events.append(
                        dict(
                            symbol=s,
                            kind="deterioration_short",
                            accepted=filed + "T23:59:59-05:00",
                            acc=acc,
                            value=prev[-1][1] - ratio,
                        )
                    )
        except (OSError, ValueError, KeyError, TypeError):
            pass
        return events

    with ThreadPoolExecutor(4) as pool:
        rows = [r for batch in pool.map(one, symbols) for r in batch]
    pd.DataFrame(rows).drop_duplicates().sort_values(
        ["symbol", "accepted", "kind"]
    ).to_csv(
        OUT / "public_filings.csv.gz",
        index=False,
        compression={"method": "gzip", "mtime": 0},
    )
    write_json(
        OUT / "filing_scope.json",
        dict(
            selected=symbols,
            with_events=sorted({r["symbol"] for r in rows}),
            events=len(rows),
        ),
    )


if __name__ == "__main__":
    historical()
