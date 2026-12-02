"""One-off public sector basket capture, separate from the running collector."""

import argparse
import hashlib
import io
import json
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path


FUNDS = "XLB XLC XLE XLF XLI XLK XLP XLRE XLU XLV XLY".split()


def download(fund):
    import openpyxl
    import requests

    url = f"https://www.ssga.com/library-content/products/fund-data/etfs/us/holdings-daily-us-en-{fund.lower()}.xlsx"
    response = requests.get(url, timeout=30)
    response.raise_for_status()
    book = openpyxl.load_workbook(
        io.BytesIO(response.content), read_only=True, data_only=True
    )
    rows = iter(book.active.values)
    meta = [next(rows) for _ in range(5)]
    if meta[1][1] != fund or list(meta[-1][:4]) != [
        "Name",
        "Ticker",
        "Identifier",
        "SEDOL",
    ]:
        raise ValueError("unexpected issuer holdings format")
    asof = datetime.strptime(meta[2][1], "As of %d-%b-%Y").date()
    if asof > datetime.now(timezone.utc).date():
        raise ValueError("future holdings date")
    symbols = []
    for name, ticker, cusip, sedol, weight, _, shares, currency, *_ in rows:
        if (
            not isinstance(ticker, str)
            or not isinstance(weight, (int, float))
            or weight <= 0
            or currency != "USD"
            or not re.fullmatch(r"[A-Z0-9]{9}", str(cusip))
            or not re.fullmatch(r"[A-Z0-9]{7}", str(sedol))
            or not re.fullmatch(r"[A-Z][A-Z0-9.-]{0,11}", ticker.replace("/", "."))
        ):
            continue
        if any(
            part in name.upper()
            for part in (
                "CASH",
                "MONEY MARKET",
                "GOVERNMENT MM",
                "LIQUIDITY FUND",
                "E-MINI",
            )
        ):
            continue
        symbols.append(ticker.replace("/", "."))
    if len(symbols) < 10:
        raise ValueError("incomplete sector basket")
    return (
        fund,
        symbols,
        dict(
            asof=str(asof),
            url=url,
            raw_sha256=hashlib.sha256(response.content).hexdigest(),
            equities=len(symbols),
        ),
    )


def main(folder):
    mapped = {}
    receipt = {}
    with ThreadPoolExecutor(max_workers=4) as pool:
        for fund, symbols, info in pool.map(download, FUNDS):
            receipt[fund] = info
            for symbol in symbols:
                if symbol in mapped:
                    raise ValueError("ambiguous cross-sector ticker " + symbol)
                mapped[symbol] = fund
    folder.mkdir(parents=True, exist_ok=True)
    data = (json.dumps(mapped, indent=2, sort_keys=True) + "\n").encode()
    (folder / "sector_baskets.json").write_bytes(data)
    (folder / "sector_sources.json").write_text(
        json.dumps(
            dict(
                utc=datetime.now(timezone.utc).isoformat(),
                sources=receipt,
                entries=len(mapped),
                crosswalk_sha256=hashlib.sha256(data).hexdigest(),
            ),
            indent=2,
            sort_keys=True,
        )
        + "\n"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("output_directory", type=Path)
    main(parser.parse_args().output_directory)
