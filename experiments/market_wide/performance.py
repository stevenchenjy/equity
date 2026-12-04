"""Read-only summaries of sealed research records, and filing handoff to existing review deduplication."""

import json
import sqlite3
from contextlib import closing
from datetime import timedelta
from pathlib import Path
from experiments.investment_intelligence.resolution.cases import lead


def summary(home, at):
    path = Path(home) / "market-wide/research.sqlite3"
    if not path.is_file():
        return {}
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        receipts = db.execute(
            "SELECT payload FROM records ORDER BY slot DESC LIMIT 64"
        ).fetchall()
        counters = {}
        entered = set()
        holds = {}
        material = {}
        for profile, event, body in db.execute(
            "SELECT profile,event,body FROM ledger ORDER BY id"
        ):
            row = json.loads(body)
            if event == "entry":
                d = row["decision"]
                entered.add((profile, d["day"], d["symbol"]))
            elif event == "exit":
                holds.setdefault(profile, []).append(len(row["dates"]))
            elif event == "counterfactual" and row.get("mark_return") is not None:
                for p in ("relative_volume", "adaptive_cash"):
                    if (p, row["day"], row["symbol"]) in entered:
                        continue
                    c = counters.setdefault(
                        p,
                        dict(
                            missed_gains=0,
                            avoided_losses=0,
                            sum_positive_gross_returns=0.0,
                            sum_negative_gross_returns=0.0,
                        ),
                    )
                    r = row["mark_return"]
                    if r > 0:
                        c["missed_gains"] += 1
                        c["sum_positive_gross_returns"] += r
                    if r < 0:
                        c["avoided_losses"] += 1
                        c["sum_negative_gross_returns"] += r
        for (payload,) in receipts:
            for sym, filings in (
                json.loads(payload).get("deep", {}).get("filings", {}).items()
            ):
                for rec in filings:
                    from datetime import datetime

                    accepted = datetime.fromisoformat(rec["accepted"])
                    if not timedelta(0) <= at - accepted <= timedelta(days=7):
                        continue
                    if rec["form"] != "8-K" or not set(
                        rec["items"].replace(" ", "").split(",")
                    ) & {"1.01", "2.01", "2.02", "2.05", "2.06", "4.02"}:
                        continue
                    msg = f"{sym} filed Form 8-K covering items {rec['items']} on {rec['accepted']}. {rec['source']}"
                    obj = lead(
                        "material_filing",
                        sym,
                        rec["accession"],
                        msg,
                        source=rec["source"],
                        evidence=msg,
                    )
                    material[obj["evidence_key"]] = obj
        regular = db.execute(
            "SELECT count(DISTINCT substr(slot,1,10)) FROM records WHERE json_extract(payload,'$.regular_session')=1"
        ).fetchone()[0]
    return dict(
        verified_regular_sessions=regular,
        counterfactuals=counters,
        mean_observed_hold={k: sum(v) / len(v) for k, v in holds.items()},
        material_filings=list(material.values()),
    )
