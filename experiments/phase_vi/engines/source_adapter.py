"""Take a read-only, verified prefix of the Phase V decision registry."""

import json
import sqlite3
from pathlib import Path

from .schema import digest, stamp, timestamp


def read_registry(db_path, cutoff, *, registered_at=None):
    end = timestamp(cutoff)
    start = timestamp(registered_at) if registered_at else None
    if start and start > end:
        raise ValueError("Registration occurs after cutoff")
    snapshot = dict(
        status="unavailable",
        cutoff=stamp(end),
        registered_at=stamp(start) if start else None,
        head=None,
        events=[],
    )
    path = Path(db_path)
    if not path.is_file():
        return dict(snapshot, reason="registry_database_missing")
    db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=8)
    try:
        db.execute("PRAGMA query_only = ON")
        db.execute("BEGIN")
        previous = "0" * 64
        seen = 0
        for seq, kind, identity, sealed, body, prev, event_hash in db.execute(
            "SELECT seq,kind,id,sealed,body,prev,hash FROM ledger ORDER BY seq"
        ):
            capture = timestamp(sealed)
            if capture > end:
                break
            if (
                seq != seen + 1
                or prev != previous
                or digest([prev, kind, identity, sealed, body]) != event_hash
            ):
                raise ValueError("Phase V source chain failed verification")
            previous = event_hash
            seen = seq
            snapshot["head"] = event_hash
            if kind != "decision" or (start and capture <= start):
                continue
            data = json.loads(body)
            origin = timestamp(data["source_time"])
            if origin > capture:
                raise ValueError("Phase V decision source time follows its seal")
            if start and origin <= start:
                continue
            snapshot["events"].append(
                dict(
                    id=identity,
                    sha256=event_hash,
                    sealed_at=sealed,
                    source_time=data["source_time"],
                    origin=data["origin"],
                    source_id=data["source_id"],
                    ticker=data.get("ticker"),
                    action=data["action"],
                    capture_cohort=data["capture_cohort"],
                    fields=data.get("fields") or {},
                    raw=data["raw"],
                )
            )
        if snapshot["head"] is None:
            return dict(snapshot, reason="no_sealed_source_by_cutoff")
        return dict(snapshot, status="ok")
    finally:
        db.close()
