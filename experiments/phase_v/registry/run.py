"""Research service entry point. Operates only on the configured private registry."""

import argparse
from collections import Counter
from datetime import datetime, timedelta
import fcntl
import json
import os
from pathlib import Path
from capture import collect
from engine import HOME, RUNTIME, NY, UTC, canonical, inspect_db, now, open_db, verify
from evaluate import Quotes, atomic, evaluate


def status(db):
    counts = Counter()
    cohorts = Counter()
    actions = Counter()
    groups = set()
    mapped = unmapped = 0
    for r in db.execute("SELECT kind,body FROM ledger"):
        counts[r["kind"]] += 1
        if r["kind"] == "decision":
            data = json.loads(r["body"])
            cohorts[data["capture_cohort"]] += 1
            actions[data["origin"]] += 1
            if data.get("ticker"):
                groups.add(data.get("decision_group") or data["source_id"])
                if data["fields"].get("sector_etf"):
                    mapped += 1
                else:
                    unmapped += 1
    head = db.execute("SELECT hash FROM ledger ORDER BY seq DESC LIMIT 1").fetchone()
    start = db.execute("SELECT sealed FROM ledger WHERE kind='inception'").fetchone()
    return dict(
        inception_utc=start[0] if start else None,
        decisions=counts["decision"],
        checkpoint_outcomes=counts["outcome"],
        source_cohorts=dict(actions),
        ticker_records=mapped + unmapped,
        ticker_record_groups=len(groups),
        ticker_records_with_sector=mapped,
        ticker_records_without_sector=unmapped,
        publication_receipts=actions["publication"],
        follow_ups=counts["follow_up"],
        frozen_market_marks=counts["market_mark"],
        capture_cohorts=dict(cohorts),
        chain_head=head[0] if head else None,
    )


def _cycle(home, runtime):
    receipts = [home / "inception_receipt.json", home / "last_run.json"]
    if any(f.is_file() for f in receipts) and not (home / "ledger.sqlite3").is_file():
        raise ValueError(
            "existing registry database unavailable; restore the original ledger"
        )
    db = open_db(home)
    try:
        verify(db)
        for receipt in receipts:
            if receipt.is_file():
                prior = json.loads(receipt.read_bytes())
                old = db.execute(
                    "SELECT 1 FROM ledger WHERE hash=?", (prior["chain_head"],)
                ).fetchone()
                if not old:
                    raise ValueError(
                        "saved registry head absent; recover the original ledger"
                    )
        errors = collect(db, runtime, home)
        start = db.execute(
            "SELECT sealed,hash FROM ledger WHERE kind='inception'"
        ).fetchone()
        atomic(
            receipts[0],
            canonical(dict(inception_utc=start[0], chain_head=start[1])).encode(),
        )
        wall = datetime.now(UTC)
        loc = wall.astimezone(NY)
        day = loc.date() if loc.hour >= 18 else loc.date() - timedelta(days=1)
        market = Quotes(home, day)
        seen = {}

        def fetch(symbol):
            # Retry transient provider failures on the next cycle, once per symbol per cycle.
            if symbol not in seen:
                try:
                    seen[symbol] = market.get(symbol)
                except Exception as e:
                    seen[symbol] = e
            result = seen[symbol]
            if isinstance(result, Exception):
                raise result
            return result

        errors += evaluate(db, wall, fetch)
        result = dict(
            **status(db), finished_utc=now(), input_and_price_errors=len(errors)
        )
        tmp = home / "last_run.tmp"
        tmp.write_text(json.dumps({**result, "errors": errors}, indent=2))
        tmp.replace(home / "last_run.json")
        return result
    finally:
        db.close()


def cycle(home, runtime):
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.umask(0o077)
    with (home / "cycle.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            result = _cycle(home, runtime)
        except Exception as error:
            if home.is_dir():
                temp = home / "last_attempt.tmp"
                temp.write_text(
                    canonical(
                        dict(
                            finished_utc=now(),
                            status="failed",
                            error_type=type(error).__name__,
                            error=str(error)[:240],
                        )
                    )
                )
                temp.replace(home / "last_attempt.json")
            raise
        temp = home / "last_attempt.tmp"
        temp.write_text(
            canonical(
                dict(
                    finished_utc=result["finished_utc"],
                    status="partial" if result["input_and_price_errors"] else "ok",
                    input_and_price_errors=result["input_and_price_errors"],
                )
            )
        )
        temp.replace(home / "last_attempt.json")
        return result


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=("collect", "status", "verify"))
    ap.add_argument("--home", type=Path, default=HOME)
    ap.add_argument("--runtime", type=Path, default=RUNTIME)
    a = ap.parse_args()
    if a.command == "collect":
        result = cycle(a.home, a.runtime)
    else:
        db = inspect_db(a.home)
        try:
            result = status(db)
            if (a.home / "last_attempt.json").is_file():
                result["latest_attempt"] = json.loads(
                    (a.home / "last_attempt.json").read_bytes()
                )
            if a.command == "verify":
                count, head = verify(db)
                result.update(verified_rows=count, verified_head=head)
        finally:
            db.close()
    print(json.dumps(result, indent=2))
    if result.get("input_and_price_errors"):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
