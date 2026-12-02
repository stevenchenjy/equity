"""Decision markouts independent of execution; prepared from immutable session observations."""

import json
import math
from .common import digest
from .journal import record


def schema(db):
    db.executescript("""
    CREATE TABLE IF NOT EXISTS watches(id TEXT PRIMARY KEY, version TEXT NOT NULL, symbol TEXT NOT NULL, origin INTEGER NOT NULL, horizons TEXT NOT NULL, sector TEXT);
    CREATE INDEX IF NOT EXISTS watches_origin ON watches(origin);
    CREATE TABLE IF NOT EXISTS marks(session INTEGER NOT NULL,symbol TEXT NOT NULL,mark REAL NOT NULL,ret REAL NOT NULL,receipt TEXT NOT NULL,PRIMARY KEY(session,symbol));
    """)


def watches(db, events, state, packet, sectors):
    # The first eligible close is one session after the most recently valued state.
    offset = 1
    for (kind, _), op in events.items():
        if kind != "opportunity" or not op.get("underlying"):
            continue
        sym = op["underlying"]
        origin = state["sessions"] + offset
        study = (op.get("holding_period") or {}).get("checkpoints", [])
        if not study:
            continue
        source = (op.get("source_link") or {}).get("registry_decision_id")
        key = digest([op["engine"], source or op["version_id"], op["status"]])
        db.execute(
            "INSERT OR IGNORE INTO watches VALUES(?,?,?,?,?,?)",
            (key, op["version_id"], sym, origin, json.dumps(study), sectors.get(sym)),
        )


def active_symbols(db, index):
    return {
        s
        for r in db.execute(
            "SELECT symbol,sector,origin,horizons FROM watches WHERE origin<=?",
            (index,),
        )
        if r[2] + max(json.loads(r[3])) >= index
        for s in r[:2]
        if s
    }


def update(db, state, packet, events):
    from .journal import sectors

    watches(db, events, state, packet, sectors())
    if packet["phase"] != "close":
        return
    n = state["sessions"]
    wall = packet["wall"]
    for s, b in packet["market"].items():
        db.execute(
            "INSERT INTO marks VALUES(?,?,?,?,?)",
            (n, s, b["mark"], b["daily_return"], b["sha256"]),
        )
    for key, ver, s, origin, hs, sector in db.execute(
        "SELECT * FROM watches WHERE origin<? AND origin>=? ORDER BY id", (n, n - 756)
    ):
        horizon = n - origin
        if horizon not in json.loads(hs):
            continue

        def path(sym):
            rows = list(
                db.execute(
                    "SELECT session,ret FROM marks WHERE symbol=? AND session BETWEEN ? AND ? ORDER BY session",
                    (sym, origin, n),
                )
            )
            if len(rows) != horizon + 1:
                return None
            v = 1.0
            out = [0.0]
            for _, r in rows[1:]:
                v *= 1 + r
                out.append(v - 1)
            return out

        p, m, q = path(s), path("SPY"), path(sector) if sector else None
        body = dict(
            watch_id=key,
            version=ver,
            symbol=s,
            origin_session=origin,
            end_session=n,
            horizon=horizon,
            status="observed" if p and m else "coverage_gap",
            return_absolute=p[-1] if p else None,
            excess_spy=p[-1] - m[-1] if p and m else None,
            excess_sector=p[-1] - q[-1] if p and q else None,
            mfe_close=max(p) if p else None,
            mae_close=min(p) if p else None,
            execution_independent=True,
        )
        record(db, "opportunity_outcome", digest([key, horizon]), body, wall)
