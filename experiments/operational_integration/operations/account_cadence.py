"""Keep source snapshots private and append exact account-history row versions across overlapping reads."""

from datetime import date, timedelta
import hashlib
import json
from pathlib import Path
from experiments.phase_vi.shadow.common import NY
from experiments.phase_vi_hardening.reporting import custody

BROKER = Path.home() / "Library/Application Support/EquityBrokerResearch"


def fingerprint(value):
    return hashlib.sha256(
        json.dumps(
            value, sort_keys=True, separators=(",", ":"), ensure_ascii=False
        ).encode()
    ).hexdigest()


def index_rows(db, data, source, role):
    rawhash = hashlib.sha256(custody.read(source, private=True)).hexdigest()
    if db.execute(
        "SELECT 1 FROM account_vintages WHERE digest=?", (rawhash,)
    ).fetchone():
        return
    counts = {"new": 0, "repeated": 0, "new_version": 0}
    with db:
        for account in data["accounts"]:
            entity = account["account"]["acc_id"]
            for category, pages in account["history"].items():
                for page in pages:
                    for row in page.get("rows", []):
                        version = fingerprint(row)
                        field = {
                            "account_orders_history": "order_id",
                            "account_fills_history": "deal_id",
                            "account_cash_logs": "cashflow_id",
                        }.get(category)
                        # Absent stable IDs can only support exact-row deduplication.
                        identity = fingerprint(
                            [
                                entity,
                                category,
                                row.get(field)
                                if field and row.get(field) is not None
                                else version,
                            ]
                        )
                        exact = db.execute(
                            "SELECT 1 FROM account_facts WHERE id=? AND version=?",
                            (identity, version),
                        ).fetchone()
                        prior = db.execute(
                            "SELECT 1 FROM account_facts WHERE id=? LIMIT 1",
                            (identity,),
                        ).fetchone()
                        counts[
                            "repeated" if exact else "new_version" if prior else "new"
                        ] += 1
                        db.execute(
                            "INSERT OR IGNORE INTO account_facts VALUES(?,?,?)",
                            (identity, version, category),
                        )
        db.execute(
            "INSERT INTO account_vintages VALUES(?,?,?,?,?,?,?,?)",
            (
                rawhash,
                role,
                data["range_start_et"],
                data["range_end_et"],
                int(data["complete_history"]),
                counts["new"],
                counts["repeated"],
                counts["new_version"],
            ),
        )


def capture_accounts(db, now, call, root=BROKER):
    base = custody.private_directory(root, root / "scheduled", create=True)
    day = now.astimezone(NY).date()
    year_start = day.replace(month=1, day=1)
    # Copy original full-year extract before any rolling read. Never modify its source name.
    live = root / "accounts.json"
    initial = custody.read(live, private=True, missing=True)
    if initial:
        data = json.loads(initial)
        if data.get("range_start_et") == str(year_start) and data.get(
            "complete_history"
        ):
            folder = custody.private_directory(
                root, base / "anchors" / str(day.year), create=True
            )
            name = hashlib.sha256(initial).hexdigest() + ".json"
            dest = folder / name
            custody.publish(dest, initial, private=True)
            index_rows(db, data, dest, "year_anchor")
    anchor = db.execute(
        "SELECT 1 FROM account_vintages WHERE role='year_anchor' AND start=? AND complete=1",
        (str(year_start),),
    ).fetchone()
    prev = db.execute(
        "SELECT MAX(end) FROM account_vintages WHERE complete=1"
    ).fetchone()[0]
    start = (
        max(
            year_start,
            min(day, date.fromisoformat(prev) if prev else day) - timedelta(days=6),
        )
        if anchor
        else year_start
    )
    slot = f"accounts/{day}"
    if db.execute(
        "SELECT 1 FROM broker_runs WHERE slot=? AND result='completed'", (slot,)
    ).fetchone():
        return "completed"
    # An interrupted job revalidates a completed extract already present in this hour's folder.
    folder = custody.private_directory(
        root, base / "captures" / str(day) / now.strftime("%H"), create=True
    )
    dest = folder / "accounts.json"
    raw = custody.read(dest, private=True, missing=True)
    if raw is None:
        if db.execute(
            "SELECT 1 FROM broker_runs WHERE slot=?", (slot + "/" + now.strftime("%H"),)
        ).fetchone():
            return "retry_next_hour"
        result = call(
            [
                "accounts",
                "--private-dir",
                str(folder),
                "--start",
                str(start),
                "--as-of",
                str(day),
            ]
        )
        with db:
            db.execute(
                "INSERT OR REPLACE INTO broker_runs VALUES(?,?,?)",
                (slot + "/" + now.strftime("%H"), now.isoformat(), result),
            )
        raw = custody.read(dest, private=True, missing=True)
        if raw is None:
            return "account_extract_unavailable"
    data = json.loads(raw)
    if data.get("range_end_et") != str(day) or data.get("range_start_et") != str(start):
        raise ValueError("private account extract does not cover requested dates")
    role = "rolling" if anchor else "year_anchor"
    index_rows(db, data, dest, role)
    if not data["complete_history"]:
        return "partial_account_history"
    with db:
        db.execute(
            "INSERT OR REPLACE INTO broker_runs VALUES(?,?,?)",
            (slot, now.isoformat(), "completed"),
        )
    return "completed"
