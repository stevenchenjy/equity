"""Bound public filing reads and preserve accepted-time provenance."""

from urllib.parse import urljoin, urlparse
import re
from experiments.market_wide.catalysts import recent, download
from .classifier import facts_from_filing, moment


def documents(f):
    url = f["source"]
    p = urlparse(url)
    if (
        p.scheme != "https"
        or p.hostname != "www.sec.gov"
        or not p.path.startswith("/Archives/edgar/data/")
    ):
        return
    raw = download(url)
    yield f, raw
    # Exhibit names need not contain 99.1. Read only same-accession exhibit links.
    for cell in re.findall(rb"<tr\b[^>]*>(.*?)</tr>", raw, flags=re.I | re.S):
        clean = re.sub(rb"<[^>]+>", b" ", cell)
        if not re.search(rb"\b99\.1\b", clean):
            continue
        links = re.findall(rb'href=["\']([^"\']+)["\']', cell, re.I)
        for link in links:
            exhibit = urljoin(url, link.decode("ascii", "ignore")).split("#")[0]
            if exhibit == url or exhibit.rsplit("/", 1)[0] != url.rsplit("/", 1)[0]:
                continue
            yield dict(f, source=exhibit), download(exhibit)
            return


def refresh(symbols, at, filings, cache, facts):
    errors = {}
    absent = [s for s in symbols if s not in filings]
    if absent:
        try:
            filings = {**filings, **recent(absent, at)}
        except (OSError, ValueError, KeyError) as exc:
            errors["submissions"] = type(exc).__name__
    for s in symbols:
        for f in filings.get(s, []):
            if f["form"] not in {"8-K", "6-K", "DEFA14A"} or moment(f["accepted"]) > at:
                continue
            key = s + "/" + f["accession"]
            if key in cache:
                continue
            try:
                additions = []
                for doc, b in documents(f):
                    additions.extend(facts_from_filing(doc, b))
                for fact in additions:
                    fact["accession"] = f["accession"]
                    if fact not in facts.setdefault(s, []):
                        facts[s].append(fact)
                cache[key] = f["accepted"]
            except (OSError, ValueError, KeyError) as exc:
                errors[key] = type(exc).__name__
    return errors
