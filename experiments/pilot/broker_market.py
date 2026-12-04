"""Evidence for instrument class and conservative, ordinary US share-order expenses."""

from datetime import datetime, timedelta
import csv
from decimal import Decimal as D, ROUND_CEILING
from functools import lru_cache
from hashlib import sha256
from html.parser import HTMLParser
import json
import re
from urllib.request import urlopen
from experiments.phase_vi.shadow.common import NY
from .broker_auth import Unavailable


class Tables(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tables = []
        self.inside = False

    def handle_starttag(self, tag, attrs):
        if tag == "table":
            self.inside = True
            self.tables.append([])

    def handle_endtag(self, tag):
        if tag == "table":
            self.inside = False

    def handle_data(self, data):
        if self.inside:
            self.tables[-1].extend(data.split())


def table_digest(page, indices):
    parser = Tables()
    parser.feed(page)
    rows = [" ".join(parser.tables[i]) for i in indices]
    return sha256(json.dumps(rows, ensure_ascii=False).encode()).hexdigest()


def public(url):
    with urlopen(url, timeout=7) as response:
        raw = response.read(4_000_001)
    if len(raw) > 4_000_000:
        raise Unavailable("oversized_public_security_evidence")
    return raw.decode("utf-8-sig")


TABLES = {
    "66": (
        (0, 1, 2, 4),
        "01c99ebad1aae7f6c98e388e97300310b765a222309ce8bcad80cc7c1153f6bd",
    ),
    "65": (
        (0, 1, 2),
        "919bfa191f432a789f719612697fac58e55d430efdace9e969f000e94f80821c",
    ),
    "79": ((0,), "0d6d17b0e7730e721eaf8e4daa7c5dbfff294f58cbd3c1baee0dad74841d9cbf"),
}


@lru_cache(maxsize=1)
def verify_fee_schedules(day):
    for schedule, (indices, expected) in TABLES.items():
        page = public("https://www.moomoo.com/us/support/topic4_" + schedule)
        if table_digest(page, indices) != expected:
            raise Unavailable("broker_fee_schedule_requires_review")
    return True


def fee_reserve(bid, day, order_limit=100, held=0):
    # Bound both US-resident and nonresident individual schedules and non-retail
    # commission. One chargeable fill per whole share maximizes rounded regulatory fees.
    verify_fee_schedules(day)
    shares = max(
        D(1),
        D(str(held)),
        (D(order_limit) / D(str(bid))).to_integral_value(rounding=ROUND_CEILING),
    )
    commission = max(D("0.99"), shares * D("0.0049"))
    platform = max(D("1"), shares * D("0.01"))
    return (commission + platform + shares * D("0.05") + D("0.03")).quantize(
        D(".01"), rounding=ROUND_CEILING
    )


@lru_cache(maxsize=1)
def exchange_list(day):
    rows = public(
        "https://www.nasdaqtrader.com/dynamic/SymDir/nasdaqtraded.txt"
    ).splitlines()
    date_match = re.match(r"File Creation Time:\s*(\d{8})", rows[-1])
    if not date_match:
        raise Unavailable("exchange_directory_date_missing")
    published = datetime.strptime(date_match[1], "%m%d%Y").date()
    if not day - timedelta(days=4) <= published <= day:
        raise Unavailable("exchange_directory_stale")
    return {r["Symbol"]: r for r in csv.DictReader(rows[:-1], delimiter="|")}


# Mandates independently identified in the State Street and Invesco prospectuses.
# No leveraged, inverse or alternative-structure ETF receives a class from its name.
RESET_ETFS = {
    "TQQQ": (3, False),
    "SQQQ": (3, True),
    "SH": (1, True),
    "NVDL": (2, False),
    "CONL": (2, False),
}

PASSIVE_ETFS = {
    "SCHB": "https://www.schwabassetmanagement.com/products/schb",
    "SPY": "https://www.ssga.com/us/en/intermediary/etfs/spdr-sp-500-etf-trust-spy",
    "QQQ": "https://www.invesco.com/qqq-etf/en/home.html",
}


def eligibility(symbol, basic, at):
    if (
        basic["code"] != "US." + symbol
        or basic["state"] != "NORMAL"
        or basic["suspension"] is not False
    ):
        raise Unavailable("security_state_or_identity_unverified")
    listing = exchange_list(at.astimezone(NY).date()).get(symbol)
    if not listing or listing["Test Issue"] != "N" or listing["Nasdaq Traded"] != "Y":
        raise Unavailable("exchange_listing_unverified")
    name = listing["Security Name"].lower()
    if (
        listing["ETF"] == "N"
        and basic["stock_type"] == "STOCK"
        and re.search(r"\b(common (stock|shares)|ordinary shares)\b", name)
        and not re.search(r"\b(warrants?|units?|depositary|preferred|rights?)\b", name)
    ):
        return "ordinary_stock"
    if (
        listing["ETF"] == "Y"
        and basic["stock_type"] == "ETF"
        and symbol in PASSIVE_ETFS
    ):
        return "unleveraged_etf"
    if listing["ETF"] == "Y" and basic["stock_type"] == "ETF" and symbol in RESET_ETFS:
        return "inverse_etf" if RESET_ETFS[symbol][1] else "leveraged_etf"
    raise Unavailable("eligible_exchange_traded_product_unverified")
