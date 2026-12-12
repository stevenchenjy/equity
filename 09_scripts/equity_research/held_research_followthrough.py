"""Dated, non-actionable held-company reviews from the existing immutable analyst ledger."""
from decimal import Decimal, InvalidOperation

from workflow_evaluation import aware


def validate_held_review(entry, *, historical=False):
    value = entry.get("held_research")
    if not isinstance(value, dict) or set(value) != {"valuation_input", "falsifier", "recorded_shares"}:
        raise ValueError("held_research_fields_invalid")
    for name in ("valuation_input", "falsifier"):
        text = value[name]
        if not isinstance(text, str) or not text.strip() or len(text) > 1000 or "\n" in text:
            raise ValueError("held_research_text_invalid")
        if not historical:
            from decision_summary import presentation_issue
            if issue := presentation_issue(text):
                raise ValueError("held_research_" + name + "_" + issue)
    try:
        quantity = Decimal(str(value["recorded_shares"]))
    except InvalidOperation:
        raise ValueError("held_research_quantity_invalid") from None
    if not quantity.is_finite() or quantity <= 0:
        raise ValueError("held_research_quantity_invalid")
    return value


def owner_cancellations(root, current):
    from account_feedback_store import ORDERS, FeedbackError, read, sha
    from daily_common import read_json
    import json
    result = []
    for order in read_json(root / ORDERS, {}).get("orders", []):
        proof = order.get("owner_terminal_observation") or {}
        if order.get("status") != "cancelled" or order.get("side") != "sell" or not proof:
            continue
        digest = proof.get("sha256", "")
        if len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
            continue
        try:
            raw = read(root, "06_execution_records/dashboard_feedback.local/owner_facts/" + digest + ".json")
            claim = json.loads(raw)
            identity = {k: order[k] for k in ("ticker", "side", "order_id")}
            if (sha(raw) == digest and claim["schema_version"] == "owner_terminal_order_observation_v1"
                    and claim["account"] == "Chase" and claim["status"] == "cancelled" and identity in claim["orders"]
                    and claim["observed_date"] == proof["observed_date"] <= current.date().isoformat()):
                result.append({"ticker": order["ticker"], "observed_date": proof["observed_date"],
                               "order_id": order["order_id"], "source_sha256": digest})
        except (FeedbackError, ValueError, KeyError, TypeError, OSError):
            continue
    return result


def build(decision, *, root, current):
    from delivery_assessments import STORE_REL, _priority_store
    from earnings_incorporation import STATUS_REL
    from daily_common import read_json
    report = read_json(root / STATUS_REL, {}) or {}
    company_scope = set(report.get("held_company_tickers", []))
    inventory = {r["ticker"]: r.get("recorded_shares") for r in (decision.get("held_position_risk") or {}).get("holdings", [])}
    assets = {r.get("ticker"): r.get("asset_role") for r in decision.get("held_positions", [])}
    latest = {}
    invalid = False
    if (root / STORE_REL).exists():
        try:
            for record in _priority_store(root, current)["records"]:
                for entry in record["entries"]:
                    if "held_research" in entry:
                        validate_held_review(entry, historical=True)
                        latest[entry["ticker"]] = (record, entry)
        except (KeyError, TypeError, ValueError, OSError):
            invalid = True
    rows = []
    for ticker, shares in sorted(inventory.items()):
        if assets.get(ticker) == "core_allocation" or (company_scope and ticker not in company_scope
                and assets.get(ticker) != "active_stock"):
            continue
        row = dict(ticker=ticker, status="unverified" if invalid else "review_missing", recorded_shares=shares,
                   valuation_input="", falsifier="", next_review_at="")
        if ticker in latest and not invalid:
            record, entry = latest[ticker]
            note = entry["held_research"]
            same = shares is not None and Decimal(str(shares)) == Decimal(str(note["recorded_shares"]))
            status = "inventory_changed" if not same else "review_due" if current >= aware(record["next_review_at"]) else "reviewed"
            row.update(status=status, reviewed_at=record["reviewed_at"], next_review_at=record["next_review_at"],
                       valuation_input=note["valuation_input"], falsifier=note["falsifier"], next_step=entry["next_step"],
                       record_sha256=record["record_sha256"], sources=entry["sources"])
        rows.append(row)
    return {"schema_version": "held_research_followthrough_v1", "as_of": current.isoformat(),
            "rows": rows, "owner_cancelled_sell_orders": owner_cancellations(root, current),
            "automatic_action_allowed": False}


def lines(row):
    if row["status"] in {"unverified", "review_missing"}:
        return ["Current held-company valuation review and falsifier require a source-bound analyst update."]
    return [f"Valuation input ({row['status'].replace('_', ' ')}): {row['valuation_input']}",
            "Falsifier: " + row["falsifier"],
            ("Company research review was due " if row["status"] == "review_due" else "Company research checkpoint ")
            + row["next_review_at"] + ". " + row["next_step"]]
