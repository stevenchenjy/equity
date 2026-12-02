"""Decode supplied WebAPI responses offline; no client, credentials or endpoint calls."""

import json
from datetime import UTC, datetime
from hashlib import sha256

from experiments.phase_vi.execution.calendar_clock import stamp
from experiments.phase_vi.execution.simulator import finite


def quote_payload(http_status, raw):
    if http_status != 200:
        raise ValueError(f"quote gateway HTTP {http_status}")
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise TypeError("expected quote response object")
    codes = [data[k] for k in ("ret_code", "code") if k in data]
    if (
        not codes
        or any(type(code) is not int or code != 0 for code in codes)
        or data.get("error")
        or data.get("skipped")
    ):
        raise ValueError(
            "quote business error, skipped symbol or unrecognized envelope"
        )
    if "data" not in data:
        raise ValueError("no quote data")
    return data["data"]


def top_of_book(http_status, raw, *, symbol, exchange, received_at):
    """One observed top-of-book, retaining venue. Entitlement/NBBO provenance is separate."""
    if not isinstance(raw, bytes):
        raise TypeError("pass original receipt bytes")
    rows = quote_payload(http_status, raw)
    if not isinstance(rows, list) or len(rows) != 1 or rows[0].get("code") != symbol:
        raise ValueError("incomplete or mismatched symbol")
    books = [b for b in rows[0]["books"] if b.get("exchange") == exchange]
    if len(books) != 1:
        raise ValueError("ambiguous or unavailable venue")
    book = books[0]
    event = book.get("exchange_data_time_ms")
    exponent = book.get("order_volume_precision")
    if (
        type(event) is not int
        or event <= 0
        or type(exponent) is not int
        or not 0 <= exponent <= 12
    ):
        raise ValueError("absent market clock or unknown size scale")
    asof = datetime.fromtimestamp(event / 1000, UTC)
    received = stamp(received_at)
    if asof > received:
        raise ValueError("market time after receipt")
    out = {
        "symbol": symbol,
        "venue": exchange,
        "asof": asof.isoformat(),
        "available_at": received.isoformat(),
        "receipt_sha256": sha256(raw).hexdigest(),
    }
    for side in ("bid", "ask"):
        levels = book.get(side + "_list")
        if book.get(side + "_flag") not in (1, True) or not levels:
            raise ValueError("missing " + side)
        first = levels[0]
        px, size = first.get("price"), first.get("volume")
        if not finite(px) or px <= 0 or not finite(size) or size <= 0:
            raise ValueError("nonpositive or invalid quote/size")
        out[side] = px
        out[side + "_size"] = size / 10**exponent
    if out["bid"] > out["ask"]:
        raise ValueError("crossed book")
    return out
