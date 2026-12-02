"""Recover additional delivered envelopes only by equality to an actual sent receipt."""

import gzip
import json
import os
from pathlib import Path
from archive import DEFAULT, E, RUNTIME, Reader, digest, safe


def recover(r, roots):
    receipts = r.csv(E + "daily_delivery_ledger.csv")
    missing = {
        x["decision_sha256"]
        for x in receipts
        if x["email_sent"] == "yes"
        and x["decision_sha256"]
        and E + "sent_decisions.local/" + x["decision_sha256"] + ".json"
        not in r.manifest
    }
    found = {}
    for base in roots:
        for parent, dirs, files in os.walk(base):
            dirs[:] = [
                d
                for d in dirs
                if not d.startswith((".", "phase-", "multistrategy-research"))
                and d
                not in {
                    "node_modules",
                    "input_history",
                    "companyfacts_snapshots.local",
                    "opportunities.local",
                    "market_discovery.local",
                    "02_filings",
                    "09_scripts",
                    "sources",
                    "experiments",
                }
            ]
            for name in files:
                if name.endswith(".json") and (
                    "decision" in name.lower() or name[:-5] in missing
                ):
                    p = Path(parent) / name
                    if p.stat().st_size < 22000000:
                        raw = p.read_bytes()
                        h = digest(raw)
                        if h in missing:
                            found[h] = str(p)
    return found


def pin(r, found):
    manifest = {}
    for h, path in found.items():
        raw = Path(path).read_bytes()
        if digest(raw) != h:
            raise ValueError("Recovered file changed")
        (r.root / "sources" / (h + ".gz")).write_bytes(gzip.compress(raw, mtime=0))
        manifest[E + "sent_decisions.local/" + h + ".json"] = h
    (r.root / "recovered.json").write_text(
        json.dumps(manifest, sort_keys=True, indent=2) + "\n"
    )


if __name__ == "__main__":
    import argparse

    p = argparse.ArgumentParser()
    p.add_argument("--state", type=Path, default=DEFAULT)
    args = p.parse_args()
    r = Reader(safe(args.state))
    home = Path.home()
    if (r.root / "recovered.json").exists():
        raise ValueError("Vintage already exists")
    pin(
        r,
        recover(
            r,
            [
                RUNTIME / "08_reviews",
                home / "Desktop/equity",
                home / "Documents/equity",
            ],
        ),
    )
