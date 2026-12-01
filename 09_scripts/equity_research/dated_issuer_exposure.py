"""Private, dated issuer overlap for the reconciled Chase statement and retained SPY issuer table."""
from datetime import datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import json
from pathlib import Path
import re
from zoneinfo import ZoneInfo

from account_feedback_store import ACCOUNT, MANUAL, POSITIONS, SYMBOL, read, sha
from chase_statement import STATEMENT_INDEX, checked_source
from update_manual_account import current_manual_snapshot_matches

REVIEW_PATTERN = "08_reviews/analyst_followthrough.local/*/SPY/dated-core-and-common-exposure.local.json"
ISSUER_URL = "https://www.ssga.com/us/en/intermediary/etfs/state-street-spdr-sp-500-etf-trust-spy"
# These are the two issuer mappings in the retained, reviewed SPY overlap record.
NAMES = {"NVDA": "NVIDIA CORP", "AVGO": "BROADCOM INC"}
BAD_INPUT = (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError, InvalidOperation)


def require(ok):
    if not ok:
        raise ValueError("dated evidence does not reconcile")


def stamp(value):
    t = datetime.fromisoformat(value)
    require(t.utcoffset() is not None)
    return t.astimezone(ZoneInfo("America/New_York"))


def amount(value):
    v = Decimal(str(value))
    require(v.is_finite() and v >= 0 and v.adjusted() <= 18)
    return v


def cents(value):
    return float(value.quantize(Decimal(".01"), rounding=ROUND_HALF_UP))


def account_snapshot(root, now):
    manual_raw = read(root, MANUAL)
    manual = json.loads(manual_raw)
    statement = manual["chase_statement"]
    index_raw = read(root, STATEMENT_INDEX)
    index = json.loads(index_raw)
    require(index["schema"] == "chase_activity_windows_v1" and
            max(index["windows"], key=lambda w: stamp(w["account_as_of"])) == statement)
    at = stamp(statement["account_as_of"])
    require(manual["owner_snapshot"] is True and manual["schema_version"] == "phase5r_owner_snapshot_v1" and
            stamp(manual["observed_at"]) == at and at <= stamp(manual["recorded_at"]) <= now)
    owner_ref = manual["source"]
    rel = Path(owner_ref["path"])
    require(rel.parent == Path("06_execution_records/dashboard_feedback.local/observations"))
    owner_raw = read(root, rel)
    require(sha(owner_raw) == owner_ref["sha256"])
    feedback = json.loads(owner_raw)["feedback"]
    raw, ref = checked_source(root, feedback["chase_observation_sha256"], ".json")
    require(feedback["inventory_complete"] is True and feedback["account_observed"] is True and ref == statement["observation"])
    broker = json.loads(raw)["accounts"]["chase"]
    require(broker["currency"] == "USD" and broker["account"] == statement["account"] and
            stamp(broker["source"]["positions_and_balances_reported_asof_et"]) == at)
    positions = {p["ticker"]: amount(p["market_value_usd"]) for p in broker["positions"]}
    require(all(SYMBOL.fullmatch(k) for k in positions) and len(positions) == len(broker["positions"]) and
            positions == {k: amount(v) for k, v in statement["current_position_values"].items()})
    b = broker["balances_usd"]
    nav = amount(b["account_value"])
    securities = sum(positions.values(), Decimal(0))
    require(nav > 0 and nav == amount(statement["account_value"]) and
            securities == amount(b["positions_market_value_excluding_cash_and_sweep"]) and
            securities + amount(b["cash_and_sweep_funds"]) == nav)
    try:
        matches = current_manual_snapshot_matches(sha(read(root, POSITIONS)), sha(read(root, ACCOUNT)), root=root)
    except BAD_INPUT:
        matches = False
    return at, nav, positions, matches, {"account_observation": ref["sha256"], "reviewed_owner_observation": sha(owner_raw),
                                        "account_receipt": sha(manual_raw), "statement_register": sha(index_raw)}


def retained_fund(root, at):
    reviews = []
    for path in root.glob(REVIEW_PATTERN):
        raw = read(root, path.relative_to(root))
        review = json.loads(raw)
        seen = stamp(review["observed_at"])
        if seen <= at:
            reviews.append((seen, path, raw, review))
    if not reviews:
        return None
    seen, path, raw, review = max(reviews, key=lambda r: r[0])
    require(sum(r[0] == seen for r in reviews) == 1)
    original = path.with_name("state-street-holdings.original.html").relative_to(root)
    refs = [r for r in review["sources"] if r.get("path") == str(original)]
    require(len(refs) == 1 and refs[0].get("source_url") == ISSUER_URL and stamp(refs[0]["available_at"]) <= seen)
    html = read(root, original)
    require(sha(html) == refs[0]["sha256"])
    html = html.decode()
    require('<meta name="ISIN" content="US78462F1030"/>' in html)
    # Match the dated fund table alone. The adjacent index table has similar columns.
    tables = re.findall(r'<h3>\s*Fund Top Holdings\s*<span class="date">as of ([^<]+)</span>\s*</h3>'
                        r'\s*<div\b[^>]*>\s*<table\b[^>]*>(.*?)</table>', html, re.S)
    require(len(tables) == 1)
    day = datetime.strptime(tables[0][0].strip(), "%b %d %Y").date()
    require(day.isoformat() == review["session"] and day <= stamp(refs[0]["available_at"]).date())
    weights = {}
    for row in re.findall(r'<tr\b[^>]*>(.*?)</tr>', tables[0][1], re.S):
        name = re.findall(r'<td\b[^>]*\bdata-label="Name:"[^>]*>\s*([^<]+?)\s*</td>', row)
        value = re.findall(r'<td\b[^>]*\bdata-label="Weight:"[^>]*>\s*([\d.]+)%\s*</td>', row)
        for ticker, label in NAMES.items():
            if name == [label]:
                require(ticker not in weights and len(value) == 1)
                weight = amount(value[0])
                require(0 < weight <= 100 and weight == amount(review["state_street_fund_weights_pct"][ticker]))
                weights[ticker] = weight
    require(set(weights) == set(NAMES) and sum(weights.values()) <= 100)
    return day, seen, weights, {"issuer_original": refs[0]["sha256"], "issuer_review": sha(raw)}


def issuer_exposure(root, now):
    report = {"account_scope": "Chase only", "automatic_action_allowed": False, "all_accounts_exposure_usd": None,
              "issuers": [], "source_sha256": {}}
    try:
        at, nav, positions, current, hashes = account_snapshot(root, now)
        report.update(account_as_of=at.isoformat(), current_account_files_match_observation=current, source_sha256=hashes)
    except BAD_INPUT:
        return dict(report, status="account_evidence_unverified")
    try:
        evidence = retained_fund(root, at)
        if evidence is None:
            return dict(report, status="fund_evidence_unavailable_at_account_date")
        day, seen, weights, hashes = evidence
    except BAD_INPUT:
        return dict(report, status="fund_evidence_unverified")
    report["source_sha256"].update(hashes)
    report.update(status="dated_partial_coverage", fund_holdings_date=day.isoformat(),
                  fund_observed_at=seen.isoformat(), fund_to_account_days=(at.date()-day).days)
    for ticker in sorted((set(positions) - {"SPY"}) | (set(weights) if positions.get("SPY") else set())):
        direct = positions.get(ticker, Decimal(0))
        weight = weights.get(ticker)
        spy = positions.get("SPY", Decimal(0))
        inside = spy * weight / 100 if weight is not None else (Decimal(0) if not spy else None)
        covered = direct + (inside or 0)
        report["issuers"].append({"issuer": ticker, "direct_usd": cents(direct),
                                  "coverage": "mapped_issuer" if weight is not None else "direct_security_only",
                                  "spy_issuer_weight_pct": float(weight) if weight is not None else None,
                                  "via_spy_usd": cents(inside) if inside is not None else None,
                                  "covered_usd": cents(covered), "covered_pct_of_account_nav": cents(100 * covered / nav),
                                  "covered_loss_usd_per_1pct_issuer_decline": cents(covered / 100)})
    return report


def render_exposure(report):
    lines = ["", "## Dated issuer exposure", "", f"Scope: {report['account_scope']}. Status: {report['status']}."]
    if report["status"] != "dated_partial_coverage":
        return lines + ["A reconciled statement and dated, verified issuer weights are required to quantify the overlap."]
    lines += [f"Account observation {report['account_as_of']}. SPY issuer holdings {report['fund_holdings_date']} "
              f"({report['fund_to_account_days']} days before the account observation).",
              f"Current account files match the dated statement: {report['current_account_files_match_observation']}.",
              "Covered exposure adds the direct security and the measured part of SPY. Other fund holdings and other accounts remain unknown.",
              "Dollar sensitivity assumes a 1% fall in the specified security and unchanged prices elsewhere, with SPY moving by its dated constituent weight.",
              "", "| Security | Direct USD | Via SPY USD | Covered USD | % of scoped NAV | Covered loss per 1% fall, USD |",
              "|---|---:|---:|---:|---:|---:|"]
    for row in report["issuers"]:
        inside = row["via_spy_usd"]
        inside_text = f"{inside:.2f}" if inside is not None else "unknown"
        lines.append(f"| {row['issuer']} | {row['direct_usd']:.2f} | {inside_text} | "
                     f"{row['covered_usd']:.2f} | {row['covered_pct_of_account_nav']:.2f} | "
                     f"{row['covered_loss_usd_per_1pct_issuer_decline']:.2f} |")
    return lines
