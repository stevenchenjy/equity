"""As-of event evidence and observable characteristics of shortlisted stocks."""

import hashlib
import html
import math
import re
from datetime import datetime, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent


def moment(s):
    t = datetime.fromisoformat(s.replace("Z", "+00:00"))
    if t.utcoffset() is None:
        raise ValueError("event timestamps must include a zone")
    return t


def number(row, name):
    try:
        x = float(row.get(name))
        return x if math.isfinite(x) else 0.0
    except (TypeError, ValueError):
        return 0.0


def facts_from_filing(filing, raw):
    doc = " ".join(
        html.unescape(re.sub("<[^>]*>", " ", raw.decode("utf8", "replace"))).split()
    )
    body = re.split(
        r"forward.looking statements|safe harbor statement", doc, flags=re.I
    )[0]
    rules = {
        "clinical_results": r"(?:announces?|reported|reports?) .{0,80}(?:phase [123i]+|clinical trial) .{0,45}(?:results|data)",
        "regulatory": r"(?:FDA|Food and Drug Administration) (?:has )?(?:approved|granted approval|issued a complete response letter|cleared)",
        "guidance_revision": r"(?:raises|increases|lowers|reduces|withdraws) (?:its |full.year |annual |fiscal |\d{4} ){1,5}(?:guidance|outlook)",
        "earnings_surprise": r"(?:earnings|EPS) (?:beat|exceeded|missed) (?:the )?(?:analyst |consensus )+(?:estimates|expectations)",
        "product": r"(?:today (?:launched|unveiled|introduced)|announces the launch of) (?:its |the |a new )",
        "analyst_revision": r"(?:analyst|analysts) at [A-Z][\w &.]{1,40} (?:upgraded|downgraded|raised the price target|lowered the price target)",
    }
    results = []

    def add(kind, **kw):
        results.append(
            dict(
                kind=kind,
                accepted=filing["accepted"],
                source=filing["source"],
                digest=hashlib.sha256(raw).hexdigest(),
                **kw,
            )
        )

    if "2.02" in str(filing.get("items", "")).split(","):
        add("earnings_release")
    for name, pattern in rules.items():
        if re.search(pattern, body, re.I):
            add(name)
    if re.search(
        r"(?:merger agreement (?:has been|was) terminated|terminated (?:the |its )?merger agreement|completed (?:its |the )?acquisition)",
        body,
        re.I,
    ):
        add("deal_status_changed")
    elif re.search(
        r"(?:entered into|signed) (?:a |an )?(?:definitive |agreement and plan of )*(?:agreement|merger)",
        body,
        re.I,
    ) and re.search(
        r"(?:to be acquired|merger agreement|agreement and plan of merger)", body, re.I
    ):
        price = re.search(
            r"(?:shareholders|stockholders|holders of .{2,65} common stock) (?:will|would) receive \$([0-9,.]+) (?:in cash per share|per share in cash)",
            body,
            re.I,
        )
        details = (
            {"cash_terms": float(price[1].replace(",", ""))}
            if price and not re.search(r"(?:and|plus) .{0,20}shares of", body, re.I)
            else {}
        )
        add("acquisition", **details)
    return results


def classify(q, facts, at):
    records = sorted(
        (f for f in facts if f.get("source") and moment(f["accepted"]) <= at),
        key=lambda f: moment(f["accepted"]),
        reverse=True,
    )
    # A subsequent amended or unresolved deal blocks use of earlier terms.
    deal = next(
        (f for f in records if f["kind"] in {"acquisition", "deal_status_changed"}),
        None,
    )
    confirmed = [f for f in records if at - moment(f["accepted"]) <= timedelta(days=5)]
    if deal and deal["kind"] == "acquisition" and deal not in confirmed:
        confirmed.insert(0, deal)
    labels = []
    if abs(number(q, "gap")) >= 0.02:
        labels.append("price_gap")
    if number(q, "rvol") >= 2:
        labels.append("abnormal_volume")
    if number(q, "acceleration") >= 0.02:
        labels.append("momentum_acceleration")
    if number(q, "vol") > 0 and abs(number(q, "move")) >= 2 * number(q, "vol"):
        labels.append("volatility_expansion")
    if (
        abs(number(q, "sector_move")) >= 0.02
        and number(q, "sector_move") * number(q, "move") > 0
    ):
        labels.append("sector_movement")
    if (
        number(q, "short_float") >= 0.2
        and number(q, "move") >= 0.1
        and number(q, "rvol") >= 3
    ):
        labels.append("possible_short_squeeze")
    priority = [
        "deal_status_changed",
        "acquisition",
        "regulatory",
        "clinical_results",
        "guidance_revision",
        "earnings_surprise",
        "earnings_release",
        "product",
        "analyst_revision",
    ]
    category = next(
        (k for k in priority if any(f["kind"] == k for f in confirmed)), None
    )
    return dict(
        category=category or next(iter(labels), "unexplained"),
        confirmed=confirmed,
        inferred=labels,
        cash_terms=deal.get("cash_terms")
        if deal and deal["kind"] == "acquisition"
        else None,
    )


def cell_key(rule, hold, category):
    return f"{rule}/{hold}/{category}"


def scores(cells, rule, hold, category):
    if category in {"acquisition", "deal_status_changed"}:
        return None
    key = cell_key(rule, hold, category)
    if key not in cells:
        key = cell_key(rule, hold, "*")
    cell = cells.get(key)
    if not cell:
        return None
    return dict(
        **cell,
        training_cell=key,
        ordinary_score=cell["shrunk"] / hold,
        cautious_score=(cell["shrunk"] - cell["se"]) / hold,
    )
