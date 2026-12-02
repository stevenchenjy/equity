"""Independent synthetic fixture for funded controls, cutoffs, source decisions and markouts."""

import argparse
import csv
from datetime import date, timedelta
import json
from pathlib import Path
import tempfile
from ..engines.fixtures import sample_registry
from . import journal
from .common import (
    ANCHOR,
    BOOKS,
    POLICY,
    ROOT,
    clock,
    close,
    digest,
    next_session,
    previous_session,
)


def history(day):
    days = [day]
    for _ in range(90):
        days.append(previous_session(days[-1]))
    dates = list(reversed(days))
    symbols = POLICY["universe"] + ["EXM"]
    result = {}
    for s in symbols:

        def price(d):
            k = (d - ANCHOR).days
            if s == "EXM":
                return 42.0 + 0.025 * k
            base = {
                "SPY": 100.0,
                "QQQ": 110.0,
                "TQQQ": 45.0,
                "SH": 40.0,
                "GLD": 90.0,
                "IEF": 80.0,
            }[s]
            rate = {
                "SPY": 0.0008,
                "QQQ": 0.0012,
                "TQQQ": 0.0034,
                "SH": -0.0009,
                "GLD": 0.00015,
                "IEF": 0.0001,
            }[s]
            return (
                base
                * (1 + rate * k)
                * (1 + (0.001 * (d.toordinal() % 7 - 3)))
                * (
                    0.85
                    if 8 <= k <= 15 and s in ("SPY", "QQQ")
                    else 0.60
                    if 8 <= k <= 15 and s == "TQQQ"
                    else 1.0
                )
            )

        bars = [dict(date=str(d), close=price(d)) for d in dates]
        result[s] = dict(
            symbol=s,
            bars=bars,
            mark=bars[-1]["close"],
            daily_return=bars[-1]["close"] / bars[-2]["close"] - 1,
            volume=2500000,
            actions=[],
            sha256=digest([s, bars]),
            available_at=clock(day, 18, 1).isoformat(),
            session=str(day),
            mark_asof=close(day).isoformat(),
            source="deterministic synthetic quote",
        )
    return result


def native(day):
    data = json.loads(json.dumps(sample_registry()).replace(str(ANCHOR), str(day)))
    data["head"] = digest(["fixture revision", str(day)])
    return data


def make_packet(day, registry=None, phase="close", timely=True):
    market = history(day if phase == "close" else previous_session(day))
    wall = clock(day, 18, 5) if phase == "close" else clock(day, 13, 0)
    if not timely:
        wall = clock(next_session(day), 10)
    snap = registry or dict(
        status="ok",
        head=digest("empty synthetic source"),
        events=[],
        cutoff=wall.isoformat(),
    )
    pre = {**snap, "cutoff": (close(day) - timedelta(microseconds=1)).isoformat()}
    return dict(
        mode="synthetic",
        day=str(day),
        phase=phase,
        wall=wall.isoformat(),
        timely=timely,
        market=market,
        registry=snap,
        preclose_registry=pre,
        optional_quote_errors={},
    )


def run(out):
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as temp:
        home = Path(temp)
        db, _ = journal.start(
            home, clock(ANCHOR, 12).isoformat(), "synthetic", "04d84957"
        )
        d = ANCHOR
        daily = []
        attrib = []
        sleeves = []
        for i in range(25):
            snap = native(d) if i == 1 else None
            if snap:
                journal.take(db, "intraday/" + str(d), make_packet(d, snap, "intraday"))
            p = make_packet(d, snap)
            journal.take(db, "close/" + str(d), p)
            v = journal.latest(db, "valuation")
            for b in BOOKS:
                daily.append(
                    dict(
                        session=i,
                        date=str(d),
                        book=b,
                        **v["performance"][b],
                        matched_nav=v["benchmarks"]["matched_" + b]["nav"],
                        spy_nav=v["benchmarks"]["SPY"]["nav"],
                        effective_leverage=v["risk"][b]["metrics"][
                            "effective_leverage"
                        ],
                    )
                )
                sleeves.append(
                    dict(session=i, date=str(d), book=b, **v["sleeve_dollars"][b])
                )
                attrib.append(
                    dict(
                        session=i,
                        date=str(d),
                        book=b,
                        **v["attribution"][b]["dollars"],
                        identity_error=v["attribution"][b]["identity_error"],
                    )
                )
            d = next_session(d)
        summary = journal.status(db)
        summary["replay"] = journal.audit_replay(db)
        summary["type"] = "synthetic accounting and timing validation"
        summary["final_nav"] = {
            b: journal.latest(db, "state")["books"][b]["metrics"]["nav"] for b in BOOKS
        }
        summary["checkpoint"] = journal.row(db, "checkpoint", "20")
        (out / "shadow_demo.json").write_text(
            json.dumps(summary, sort_keys=True, indent=2) + "\n"
        )
        for name, data in [
            ("shadow_demo_daily", daily),
            ("shadow_demo_attribution", attrib),
            ("shadow_demo_sleeves", sleeves),
        ]:
            with (out / (name + ".csv")).open("w", newline="") as f:
                writer = csv.DictWriter(
                    f, fieldnames=list(data[0]), lineterminator="\n"
                )
                writer.writeheader()
                writer.writerows(data)
        db.close()


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--out", type=Path, default=ROOT / "results")
    run(p.parse_args().out)
