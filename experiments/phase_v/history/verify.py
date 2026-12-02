"""Repeat both dated analyses with networking disabled and compare the public artifacts."""

import argparse
from datetime import date, timedelta
import hashlib
import json
from pathlib import Path
import socket
import sys
import tempfile
from unittest.mock import patch

from archive import DEFAULT, HERE, Reader
from study import run


def verify(state):
    repo = HERE.parents[2]
    sys.path.insert(0, str(repo / "09_scripts/equity_research"))
    from daily_common import is_us_market_session_date

    coverage = json.loads((HERE / "results/coverage.json").read_text())
    Reader(state)
    import gzip

    quote = gzip.decompress((state / "quotes_july/SPY.json.gz").read_bytes())
    if (
        hashlib.sha256(quote).hexdigest()
        != json.loads((state / "quotes_july.json").read_text())["SPY"]["sha256"]
    ):
        raise ValueError("Changed calendar data")
    from datetime import datetime
    from records import NY

    actual = {
        datetime.fromtimestamp(t, NY).date()
        for t in json.loads(quote)["chart"]["result"][0]["timestamp"]
    }
    start = date.fromisoformat(coverage["market_calendar_first"])
    end = date.fromisoformat(coverage["market_calendar_last"])
    expected = {
        day
        for n in range((end - start).days + 1)
        if is_us_market_session_date(day := start + timedelta(days=n))
    }
    if expected != actual:
        raise ValueError("Independent calendar differs")
    sys.path.insert(0, str(HERE.parent / "account"))
    from audit import run as account_run

    with (
        tempfile.TemporaryDirectory(dir=state) as temp,
        patch.object(
            socket.socket,
            "connect",
            side_effect=AssertionError("Network unavailable in historical replay"),
        ),
    ):
        dest = Path(temp) / "history"
        run(state, dest)
        if {p.name for p in dest.iterdir()} != {
            p.name for p in (HERE / "results").iterdir()
        }:
            raise ValueError("Missing replay outputs")
        fingerprints = {}
        for p in sorted(dest.iterdir()):
            if p.read_bytes() != (HERE / "results" / p.name).read_bytes():
                raise ValueError("Changed " + p.name)
            fingerprints[p.name] = hashlib.sha256(p.read_bytes()).hexdigest()
        public = json.loads((HERE.parent / "account/coverage.json").read_text())
        if account_run(state / "account", state) != public:
            raise ValueError("Account coverage differs")
    return {
        "offline_replay": True,
        "market_sessions_checked": len(expected),
        "aggregate_artifacts_sha256": fingerprints,
        "account_coverage_identical": True,
    }


if __name__ == "__main__":
    a = argparse.ArgumentParser()
    a.add_argument("--state", type=Path, default=DEFAULT)
    a.add_argument("--receipt", type=Path)
    args = a.parse_args()
    result = verify(args.state)
    text = json.dumps(result, sort_keys=True, indent=2) + "\n"
    if args.receipt:
        args.receipt.write_text(text)
    else:
        print(text, end="")
