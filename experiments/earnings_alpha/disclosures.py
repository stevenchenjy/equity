"""Bounded source-pinned issuer disclosures and pre-release exchange EPS estimates."""

import gzip, hashlib, json, re, threading, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urljoin
import pandas as pd
import requests
from bs4 import BeautifulSoup
from paths import CACHE, OUT, csv, sha, dump

PROD = Path("/Users/messssi/LocalRuntime/equity")


def numeric(x):
    s = str(x).strip().replace("$", "").replace(",", "")
    try:
        return -float(s[1:-1]) if s.startswith("(") else float(s)
    except ValueError:
        return None


def estimates():
    path = PROD / "03_source_data/equity_research/earnings_events.local"
    allrows = []
    for scan in sorted((path / "scans").glob("*.json")):
        if sha(scan) != scan.stem:
            continue
        for d in json.loads(scan.read_text()).get("dates", []):
            src = d.get("source", {})
            raw = PROD / src.get("path", "missing")
            if not raw.is_file() or sha(raw) != src.get("sha256"):
                continue
            for row in json.loads(raw.read_text()).get("data", {}).get("rows") or []:
                eps = numeric(row.get("epsForecast"))
                if eps is not None and d.get("observed_at"):
                    allrows.append(
                        dict(
                            symbol=row["symbol"],
                            day=d["date"],
                            at=d["observed_at"],
                            estimate=eps,
                            analysts=numeric(row.get("noOfEsts")),
                            fiscal=row.get("fiscalQuarterEnding"),
                            source=src["sha256"],
                        )
                    )
    f = pd.DataFrame(allrows).drop_duplicates()
    csv(CACHE / "estimates.csv.gz", f)
    return f


UA = {"User-Agent": "Equity public financial research research@public.example.org"}
lock = threading.Lock()
last = [0.0]


def get(url):
    with lock:
        time.sleep(max(0, 0.21 - (time.monotonic() - last[0])))
        last[0] = time.monotonic()
    r = requests.get(url, headers=UA, timeout=9)
    r.raise_for_status()
    return r.content


def parse(raw):
    soup = BeautifulSoup(raw, "html.parser")
    text = " ".join(soup.stripped_strings)
    text = " ".join(text.replace("’", "'").replace("−", "-").replace("–", "-").split())
    # Use a statement of issuer action, suppress forward-looking boilerplate.
    v = re.split(
        r"(?:cautionary (?:note|statement) (?:on|regarding|concerning) forward-looking|forward-looking statements\s+(?:this|certain))",
        text,
        flags=re.I,
    )[0]
    up = r"(?:rais(?:es|ed|ing)|increas(?:es|ed|ing))"
    down = r"(?:lower(?:s|ed|ing)|reduc(?:es|ed|ing)|withdraw(?:s|ing))"
    noun = r"(?:guidance|outlook|forecast)"

    def action(verb):
        return bool(
            re.search(
                verb
                + r"\s+(?:(?:its|our|the|full.year|fiscal|quarterly|annual|fourth|quarter|and|earnings|sales|EPS|revenue|\d{4})\s+){0,10}"
                + noun,
                v,
                re.I,
            )
        )

    upv = action(up)
    dn = action(down)
    organic = re.search(
        r"\borganic (?:net )?(?:revenue|sales)(?: growth)?\s+(increased|grew|growth of|declined|decreased|fell|was|of)\s+(?:by\s+)?(-?[0-9]+(?:\.[0-9]+)?)\s*(?:%|percent)",
        v,
        re.I,
    )
    return dict(
        guidance=1 if upv and not dn else -1 if dn and not upv else None,
        organic_growth=(
            float(organic[2])
            / 100
            * (-1 if organic[1].lower() in ("declined", "decreased", "fell") else 1)
        )
        if organic
        else None,
    )


def run():
    f = pd.read_csv(CACHE / "panel.csv.gz")
    expect = estimates()
    idx = pd.read_csv(CACHE / "filings.csv.gz").set_index("accession")
    # Stratified by year and sector using a deterministic hash independent of outcomes.
    f["year"] = f.price_day.str[:4]
    f["order"] = f.accession.map(lambda x: hashlib.sha256(x.encode()).hexdigest())
    sel = f.sort_values("order").groupby(["year", "sector"]).head(6)
    local = PROD / "02_filings/issuer_filings"
    sels = set(sel.accession)
    locals_ = {}
    for p in local.glob("*/*/exhibits/*/normalized_text.txt"):
        acc = p.parents[2].name
        name = p.parent.name.lower()
        if re.search(r"99.?1|exhibit99|earnings|result", name):
            locals_.setdefault(acc, p)
    sels.update(set(f.accession) & set(locals_))
    folder = CACHE / "disclosures"
    folder.mkdir(exist_ok=True)

    def fetch(a):
        v = idx.loc[a]
        base = f"https://www.sec.gov/Archives/edgar/data/{v.cik}/{a.replace('-', '')}/"
        store = folder / (a + ".gz")
        src = folder / (a + ".source")
        try:
            if not store.exists():
                if a in locals_:
                    raw = locals_[a].read_bytes()
                    url = base + locals_[a].parent.name
                else:
                    raw = get(base + v.doc)
                    soup = BeautifulSoup(raw, "html.parser")
                    url = None
                    for tr in soup.find_all("tr"):
                        if not re.search(r"\b99\.0?1\b", " ".join(tr.stripped_strings)):
                            continue
                        links = [
                            urljoin(base, x.get("href", ""))
                            for x in tr.select("a[href]")
                        ]
                        links = [
                            l
                            for l in links
                            if l.startswith(base)
                            and l.rsplit("/", 1)[0] + "/" == base
                            and l != base + v.doc
                            and "#" not in l
                        ]
                        if links:
                            url = links[0]
                            break
                    if not url:
                        return None
                    raw = get(url)
                store.write_bytes(gzip.compress(raw, mtime=0))
                src.write_text(url)
            raw = gzip.decompress(store.read_bytes())
            return dict(
                accession=a,
                source=src.read_text(),
                sha256=hashlib.sha256(raw).hexdigest(),
                **parse(raw),
            )
        except (OSError, ValueError, requests.RequestException):
            return None

    with ThreadPoolExecutor(max_workers=6) as pool:
        found = [r for r in pool.map(fetch, sorted(sels)) if r]
    csv(CACHE / "disclosures.csv.gz", pd.DataFrame(found))
    dump(
        OUT / "text_coverage.json",
        dict(
            requested=len(sels),
            recovered=len(found),
            archived_eps_estimates=len(expect),
            pre_release_source="Nasdaq exchange calendar snapshots pinned by original collector",
        ),
    )
    print(len(found), len(sels), len(expect))


if __name__ == "__main__":
    run()
