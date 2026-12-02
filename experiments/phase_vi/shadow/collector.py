"""One research-only scheduler with a transactional close path and a pre-close B intake."""

import argparse
from datetime import datetime, date, timedelta
import fcntl
import json
import os
from pathlib import Path
import sys
import sqlite3
from ..engines.daily import read_registry
from .common import (
    ANCHOR,
    BOOKS,
    HOME,
    REGISTRY,
    NY,
    UTC,
    POLICY,
    clock,
    close,
    next_session,
    previous_session,
    last_due,
    timely,
    encode,
    stamp,
    written,
)
from . import journal
from .market import fetch_market
from .outcomes import active_symbols

REGISTER_COMMIT = "04d84957"


def now():
    return datetime.now(UTC)


def source(db, cutoff, start, previous):
    try:
        snap = read_registry(db, cutoff, registered_at=start)
        return dict(
            journal.compact_registry(snap, previous),
            verified_through=cutoff if snap["status"] == "ok" else previous,
        )
    except (sqlite3.Error, OSError, ValueError, KeyError, TypeError) as err:
        return dict(
            status="unavailable",
            cutoff=cutoff,
            registered_at=start,
            head=None,
            events=[],
            verified_through=previous,
            reason=type(err).__name__,
        )


def symbols(state, registry, secondary, index):
    base = set(POLICY["universe"])
    sectors = journal.sectors()
    for book in (state or {}).get("books", {}).values():
        base.update(s for s, n in book["positions"].items() if n)
        for o in book["orders"].values():
            base.update(o["remaining"])
    # Current native actionable names and held exposures receive priority.
    urgent = {
        r["ticker"]
        for r in registry["events"]
        if r.get("ticker")
        and r["origin"] == "capital_opportunity"
        and r["action"]
        in ("ACTIONABLE_BUY", "ACTIONABLE_ADD", "REDUCE_REVIEW", "EXIT_REVIEW")
    }
    base.update(urgent)
    base.update(sectors[s] for s in list(base) if s in sectors)
    other = sorted(set(secondary) - base)
    if other:
        offset = (index * 24) % len(other)
        other = (other[offset:] + other[:offset])[:24]
    return base | set(other)


def capture_locked(home, registry, wall, fetch, wall_fn):
    start = wall.isoformat()
    db, reg = journal.start(home, start, "prospective", REGISTER_COMMIT)
    try:
        journal.head(db, home)
        state = journal.latest(db, "state")
        next_day = (
            next_session(date.fromisoformat(state["last_day"]))
            if state and state["last_day"]
            else ANCHOR
        )
        due = last_due(wall)
        completed = 0
        optional_errors = {}
        # One transaction per session. Bound a recovery invocation without discarding the remaining gap.
        while next_day <= due and completed < 5:
            before = wall_fn()
            prev = journal.latest(db, "input") or {}
            snapshot = source(
                registry,
                before.isoformat(),
                reg["registered_at"],
                (prev.get("registry") or {}).get("verified_through"),
            )
            number = state["sessions"] + 1 if state else 0
            requested = symbols(state, snapshot, active_symbols(db, number), number)
            market, errors = fetch(home, requested, next_day)
            mandatory = set(POLICY["universe"])
            for b in (state or {}).get("books", {}).values():
                mandatory.update(s for s, n in b["positions"].items() if n)
            missing = mandatory - set(market)
            if missing:
                raise ValueError(
                    "missing mandatory marks: " + ", ".join(sorted(missing))
                )
            end = wall_fn()
            preclose = source(
                registry,
                (close(next_day) - timedelta(microseconds=1)).isoformat(),
                reg["registered_at"],
                (prev.get("registry") or {}).get("verified_through"),
            )
            packet = dict(
                mode="prospective",
                day=str(next_day),
                phase="close",
                wall=end.isoformat(),
                timely=timely(next_day, end),
                market=market,
                registry=snapshot,
                preclose_registry=preclose,
                optional_quote_errors=errors,
            )
            journal.take(db, "close/" + str(next_day), packet)
            journal.head(db, home)
            optional_errors.update(errors)
            state = journal.latest(db, "state")
            completed += 1
            next_day = next_session(next_day)
        current = wall_fn()
        day = current.astimezone(NY).date()
        if (
            state
            and next_day == day
            and clock(day, 9, 30) <= current <= close(day) - timedelta(minutes=30)
        ):
            prev = journal.latest(db, "input")
            snapshot = source(
                registry,
                current.isoformat(),
                reg["registered_at"],
                prev["registry"].get("verified_through"),
            )
            # A genuinely changed source prefix can replace a still-pending original B draft.
            if (
                snapshot["status"] == "ok"
                and snapshot["head"] != prev["registry"]["head"]
            ):
                prior = journal.row(db, "input", "close/" + state["last_day"])
                market = dict(prior["market"])
                needed = symbols(state, snapshot, (), state["sessions"]) - set(market)
                if needed:
                    extra, errors = fetch(
                        home, needed, date.fromisoformat(state["last_day"])
                    )
                    market.update(extra)
                    optional_errors.update(errors)
                wall_end = wall_fn()
                if wall_end <= close(day) - timedelta(minutes=30):
                    packet = dict(
                        mode="prospective",
                        day=str(day),
                        wall=wall_end.isoformat(),
                        timely=True,
                        phase="intraday",
                        registry=snapshot,
                        market=market,
                    )
                    journal.take(
                        db, "intraday/" + str(day) + "/" + snapshot["head"], packet
                    )
                    journal.head(db, home)
        last = journal.latest(db, "input")
        source_check = (
            last.get("registry", {})
            if last
            else source(registry, current.isoformat(), reg["registered_at"], None)
        )
        result = journal.status(db)
        result["registry_observation"] = {
            k: source_check.get(k)
            for k in ("status", "reason", "cutoff", "verified_through")
        }
        result.update(
            finished_utc=wall_fn().isoformat(),
            status="ok" if next_day > due else "catching_up",
            next_market_session=str(next_day),
            due_through=str(due),
            outstanding_due=next_day <= due,
            optional_quote_errors=optional_errors,
            completed_this_run=completed,
        )
        return result
    finally:
        db.close()


def run(home=HOME, registry=REGISTRY, *, fetch=fetch_market, wall_fn=now):
    os.umask(0o077)
    home.mkdir(mode=0o700, exist_ok=True, parents=True)
    with (home / "run.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        wall = wall_fn()
        try:
            result = capture_locked(home, registry, wall, fetch, wall_fn)
        except Exception as e:
            written(
                home / "last_attempt.json",
                encode(
                    dict(
                        status="failed",
                        at=wall_fn().isoformat(),
                        error_type=type(e).__name__,
                        error=str(e)[:260],
                        due_through=str(last_due(wall)),
                    )
                ),
            )
            raise
        written(home / "last_ok.json", encode(result))
        written(
            home / "last_attempt.json",
            encode(dict(status=result["status"], at=result["finished_utc"])),
        )
        return result


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
