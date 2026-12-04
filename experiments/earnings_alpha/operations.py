"""Read-only publication audit and instrument comparison from timestamped broker receipts."""

import csv
import hashlib
import json
import os
from pathlib import Path
import plistlib
import sqlite3
import subprocess
from contextlib import closing
from datetime import UTC, datetime
from experiments.event_aware.instruments import routes
from experiments.operational_integration.operations.deploy import (
    HOME,
    LABEL,
    AGENTS,
    verify,
)


def write(path, body):
    path.write_text(json.dumps(body, allow_nan=False, indent=2, sort_keys=True) + "\n")


def audit(out):
    spec = plistlib.loads((AGENTS / (LABEL + ".plist")).read_bytes())
    rel = Path(spec["WorkingDirectory"])
    manifest = verify(rel)
    service = subprocess.check_output(
        ["launchctl", "print", "gui/" + str(os.getuid()) + "/" + LABEL], text=True
    )
    files = {"human": HOME / "current.md", "machine": HOME / "current.json"}
    publication = json.loads(files["machine"].read_bytes())
    wide = publication["market_wide"]
    observed = {}
    for directory, column in [
        ("market-wide", "payload"),
        ("event-aware", "body"),
        ("earnings-alpha", "body"),
    ]:
        with closing(
            sqlite3.connect(
                (HOME / directory / "research.sqlite3").as_uri() + "?mode=ro", uri=True
            )
        ) as db:
            slots = [
                (s, json.loads(v))
                for s, v in db.execute(
                    f"SELECT slot,{column} FROM records ORDER BY slot"
                )
            ]
            observed[directory] = dict(
                slots=[v[0] for v in slots],
                latest_status=slots[-1][1]["status"],
                ledger_counts=dict(
                    db.execute("SELECT event,count(*) FROM ledger GROUP BY event")
                ),
                registrations=db.execute("SELECT * FROM registrations").fetchall(),
            )
            if directory == "event-aware":
                evaluated = {name for _, v in slots for name in v.get("events", {})}
            if directory == "earnings-alpha":
                record = slots[-1][1]
    equal = record == wide.get("earnings_competition")
    if (
        not equal
        or "Five-session earnings comparator" not in files["human"].read_text()
    ):
        raise ValueError("report and research ledger disagree")
    clk = [60 * v["Hour"] + v["Minute"] for v in spec["StartCalendarInterval"]]
    state = dict(
        inspection=datetime.now(UTC).isoformat(),
        label=LABEL,
        rev=manifest["source_commit"],
        release=rel.name,
        loaded=str(rel) in service,
        schedule=sorted(clk),
        broad_grid=all(t in clk for t in range(570, 960, 30)),
        shortlist_grid=all(t in clk for t in range(570, 960, 10)),
        interval=spec["StartInterval"],
        run_at_load=spec["RunAtLoad"],
        launchd=[
            s.strip()
            for s in service.splitlines()
            if s.lstrip().startswith(("runs =", "state =", "last exit code ="))
        ],
        current_asof=publication["as_of"],
        publication_hash={
            k: hashlib.sha256(p.read_bytes()).hexdigest() for k, p in files.items()
        },
        verified_publication=equal,
        receipts=observed,
        delivered_slots=publication.get("delivered_slots"),
        standings=record["standings"],
        pending=record.get("pending"),
        cadence=record["cadence"],
        scope=dict(eligible=wide.get("eligible"), same_day=wide.get("same_day")),
        frozen_nasdaq={
            k: publication["nasdaq"].get(k)
            for k in ("sessions", "simulated_primary_fills", "last_session")
        },
        separate_shadow={
            k: publication.get(k)
            for k in (
                "shadow_sessions",
                "shadow_simulated_fills",
                "shadow_last_session",
            )
        },
        pilot={
            k: publication["live_pilot"].get(k)
            for k in ("eligible", "fills", "orders", "emergency_stop")
        },
    )
    write(out / "runtime_verification.json", state)
    rows = []
    for strategy, stats in record["standings"].items():
        rows.append(
            dict(
                strategy=strategy,
                evidence="prospective",
                observed=state["current_asof"],
                shortlist_names_reviewed=len(evaluated),
                starting_capital=290,
                ending_capital=stats["nav"],
                net_dollars=stats["pnl"],
                completed_trades=stats["exits"],
                annualized_return=None,
                calibration_brier=stats["brier"],
                feasibility="paper comparator; checked at eligible quote",
                **{
                    k: stats[k]
                    for k in (
                        "compounded",
                        "win_rate",
                        "profit_factor",
                        "drawdown",
                        "average_hold",
                        "costs",
                        "capital_utilization",
                        "regular_sessions",
                        "expectancy",
                    )
                },
            )
        )
    with (out / "prospective_leaderboard.csv").open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def instruments(out):
    old = json.loads(
        (
            out.parent / "event-aware-20261203/results/opportunity_routes.json"
        ).read_bytes()
    )
    current = json.loads((out / "broker_observation.json").read_bytes())
    d = current["depth"]
    caps = current["capacities"]
    exams = {}
    for key, r in old.items():
        s = r["symbol"]
        q = current["quotes"].get(s)
        if q:
            q = r["source_quote"] | q
            scenarios = routes(
                q,
                r["event"],
                r["forecast"],
                r["hold"],
                d,
                caps.get(s, {}),
                instrument_caps=caps,
            )
        else:
            q = r["source_quote"]
            scenarios = dict(r["scenarios"])
        scenarios["cash"] = {"net_pnl_if_held_at_zero_interest": 0, "capital": 290}
        exams[key] = dict(
            symbol=s,
            hold=r["hold"],
            quote=q["asof"],
            received=q["received_at"],
            bid=q["bid"],
            ask=q["ask"],
            regular_execution=False,
            scenarios=scenarios,
        )
    s = "BIIB"
    q = current["quotes"][s]
    exams["BIIB/clinical_watch"] = dict(
        quote=q["asof"],
        received=q["received_at"],
        regular_execution=False,
        scenarios=routes(
            q,
            {"category": "clinical_results"},
            None,
            5,
            d,
            caps[s],
            instrument_caps=caps,
        )
        | {"cash": {"capital": 290, "net_pnl_if_held_at_zero_interest": 0}},
    )
    write(out / "opportunity_routes.json", exams)


if __name__ == "__main__":
    from .paths import OUT

    instruments(OUT.parent)
    audit(OUT.parent)
