"""Dates and I/O shared by the market-wide historical study."""

import json
import re
import os
from pathlib import Path

HERE = Path(__file__).resolve().parent
BASE = Path(os.environ.get("EQUITY_RESEARCH_ARCHIVE", HERE.parents[2]))
CACHE = BASE / ".research-data-private/market-wide-20261203"
OUT = BASE / "market-wide-20261203/results"
CUTOFF = "2026-12-04T01:00:00+00:00"
ARCHIVE = "a252795b3c311ad7aeeb55acfaf85ac564b8cb76"
EXCHANGES = ("nasdaq", "nyse", "amex")
NON_COMMON = re.compile(
    r"\b(warrants?|units?|rights?|preferred|preference|notes?|bonds?|debentures?|fund|etf|etn|depositary shares each representing|when issued)\b",
    re.I,
)


def ordinary(symbol, name):
    return bool(
        re.fullmatch(r"[A-Z]{1,5}([./-][AB])?", symbol) and not NON_COMMON.search(name)
    )


def write_json(path, obj):
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_text(json.dumps(obj, indent=2, sort_keys=True, allow_nan=False) + "\n")
