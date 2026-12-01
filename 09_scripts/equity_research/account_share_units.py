"""Verify existing primary account inventory units after a share change, without updating a record."""
from __future__ import annotations

import csv
from contextlib import closing
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
import json
from pathlib import Path
import sqlite3

from account_feedback_store import CONFIRMED, JOURNAL, LEDGER, POSITIONS, RECONCILED, read, rows, sha
from execution_common import validate_execution_row


def _position(raw: bytes, ticker: str):
    matched = [r for r in rows(raw) if r["ticker"] == ticker]
    if not matched:
        return None
    if len(matched) != 1:
        raise ValueError("ambiguous_position")
    row = matched[0]
    return (date.fromisoformat(row["entry_date"]), Decimal(row["shares_optional"]), Decimal(row["entry_price"]))


def post_action_opening(root: Path, ticker: str, action: str, quantity, current: datetime) -> dict | None:
    """Prove an opening buy and all subsequent journaled inventory transitions to today's bytes.

    This is evidence for this one account's recorded shares and average basis.
    A plan's historical price references and order quantities have separate authority.
    """
    try:
        raw_current = read(root, POSITIONS)
        position = _position(raw_current, ticker)
        if not position or not date.fromisoformat(action) < position[0] <= current.date():
            return None
        opened, shares, basis = position
        if shares != Decimal(str(quantity)) or not shares > 0 or not basis > 0:
            return None
        confirmed = [r for r in rows(read(root, CONFIRMED)) if r["ticker"] == ticker
                     and r["fill_date"] >= str(opened)]
        if len(confirmed) != 1:
            return None
        fill = confirmed[0]
        validate_execution_row(fill)
        eid = fill["execution_id"]
        if (fill["source"] != "owner_dashboard" or fill["side"] != "buy" or fill["order_status"] != "filled"
                or fill["validation_status"] != "confirmed_fill" or fill["reconciliation_eligible"] != "yes"
                or fill["canonical_state_applied"] != "yes" or fill["fill_date"] != str(opened)
                or Decimal(fill["shares_before"]) != 0 or Decimal(fill["shares_after"]) != shares
                or Decimal(fill["shares"]) != shares or Decimal(fill["fill_price"]) != basis):
            return None
        manual = [r for r in rows(read(root,LEDGER)) if r["execution_id"] == eid]
        reconciled = [r for r in rows(read(root,RECONCILED)) if r["execution_id"] == eid]
        if len(manual) != 1 or any(fill[k] != v for k,v in manual[0].items()) or len(reconciled) != 1:
            return None
        rec = reconciled[0]
        if (rec["ticker"] != ticker or rec["reconciliation_status"] != "applied" or rec["execution_status"] != "filled"
                or rec["canonical_state_applied"] != "yes" or Decimal(rec["shares_before"]) != 0
                or Decimal(rec["actual_shares_filled"]) != shares or Decimal(rec["shares_after"]) != shares
                or Decimal(rec["fill_price"]) != basis or rec["positions_sha256_before"] != fill["positions_sha256_at_intake"]):
            return None
        path = root / JOURNAL
        if path.resolve() != root.resolve() / JOURNAL or not path.is_file():
            return None
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=1)) as db:
            db.execute("BEGIN")
            journal = db.execute("""
                SELECT w.rowid, q.state, r.body, w.before, w.after FROM writes w
                JOIN requests q ON q.id=w.request_id JOIN records r ON r.id=q.record_id
                WHERE w.path=? AND json_extract(r.body,'$.execution_id')=?
            """,(POSITIONS,eid)).fetchall()
            if len(journal) != 1:
                return None
            sequence, state, raw_record, before, after = journal[0]
            record = json.loads(raw_record)
            feedback, changes = record["feedback"], record["changes"]
            if (state != "complete" or record["stage"] != "applied" or record["production_effect"] is not True
                    or datetime.fromisoformat(record["recorded_at"]) > current
                    or feedback["ticker"] != ticker or feedback["date"] != str(opened) or feedback["side"] != "buy"
                    or feedback["status"] != "filled" or Decimal(str(changes["fill_price"])) != basis
                    or Decimal(str(changes["shares_before"])) != 0 or Decimal(str(changes["shares_after"])) != shares
                    or sha(before) != rec["positions_sha256_before"] or sha(after) != rec["positions_sha256_after"]
                    or _position(before,ticker) is not None or _position(after,ticker) != position):
                return None
            current_hash = sha(after)
            verified_writes = 1
            for state, previous, updated in db.execute("""
                SELECT q.state,w.before,w.after FROM writes w LEFT JOIN requests q ON q.id=w.request_id
                WHERE w.path=? AND w.rowid>? ORDER BY w.rowid
            """,(POSITIONS,sequence)):
                if state != "complete" or sha(previous) != current_hash or _position(updated,ticker) != position:
                    return None
                current_hash = sha(updated)
                verified_writes += 1
        if current_hash != sha(raw_current) or read(root,POSITIONS) != raw_current:
            return None
        return {"execution_id":eid,"share_change_session":action,"position_opened":str(opened),
                "positions_sha256":current_hash,"confirmed_position_transitions":verified_writes}
    except (OSError, ValueError, TypeError, KeyError, sqlite3.Error, InvalidOperation, csv.Error):
        return None
