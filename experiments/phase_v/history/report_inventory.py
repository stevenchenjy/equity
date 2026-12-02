"""Inspect source-only report candidates and their clocks without inferring trade instructions."""

import argparse
from collections import Counter
import gzip
import json
from pathlib import Path
import re
from archive import DEFAULT, C, E, P, RUNTIME, Reader, canonical, digest, safe
from records import stamp

NAME = re.compile(
    r"analysis|assessment|decision|research|review|recommend|thesis|action.plan|valuation",
    re.I,
)
FIXTURES = re.compile(
    r"rehearsal|fixture|/tests?/|/test[-_]|/mock[-_]|/synthetic[-_]|/scratch[-_]", re.I
)
STAMPS = (
    "recorded_at",
    "reviewed_at",
    "assessed_at",
    "generated_at",
    "analyzed_at",
    "prepared_at",
    "completed_at",
    "created_at",
    "as_of",
)
ACTION = (
    "decision",
    "recommendation",
    "action",
    "conclusion",
    "thesis",
    "investment_thesis",
    "target_price",
    "valuation",
)
TICKERS = ("ticker", "symbol")
LABEL = re.compile(r"\b(?:HOLD|ADD|REDUCE|EXIT|BUY|SELL|REJECT|DEFER)\b", re.I)


def scan(r, runtime):
    corpus = []
    dirs = [
        runtime / "08_reviews/analyst_followthrough.local",
        runtime / "08_reviews/owner_requested.local",
    ]
    for folder in dirs:
        for p in sorted(folder.rglob("*")):
            rel = str(p.relative_to(runtime))
            if (
                p.suffix.lower() not in {".json", ".md", ".txt"}
                or not NAME.search(p.name)
                or not p.is_file()
            ):
                continue
            if FIXTURES.search(rel) or p.stat().st_size > 12_000_000:
                continue
            b = p.read_bytes()
            rec = {
                "source": str(folder.relative_to(runtime)),
                "path": rel,
                "bytes": len(b),
                "sha256": digest(b),
                "type": p.suffix.lower(),
            }
            if p.suffix.lower() == ".json":
                try:
                    d = json.loads(b)
                except (ValueError, UnicodeDecodeError):
                    rec["structure"] = "unreadable_json"
                    corpus.append(rec)
                    continue
                if not isinstance(d, dict):
                    rec["structure"] = "array_or_scalar"
                    corpus.append(rec)
                    continue
                eligible = []
                for k in STAMPS:
                    if isinstance(d.get(k), str):
                        try:
                            eligible.append(stamp(d[k]).isoformat())
                        except ValueError:
                            pass
                rec.update(
                    structure="json_object",
                    schema=d.get("schema_version")
                    if isinstance(d.get("schema_version"), str)
                    else None,
                    own_aware_clock=max(eligible, default=None),
                    own_symbol=any(
                        isinstance(d.get(k), str) and bool(d[k]) for k in TICKERS
                    ),
                    action_or_thesis_field=any(k in d and bool(d[k]) for k in ACTION),
                )
            else:
                content = b.decode("utf-8-sig", errors="replace")
                rec.update(
                    structure="standalone_text",
                    action_vocabulary=bool(LABEL.search(content)),
                    date_literal=bool(re.search(r"20\d\d-\d\d-\d\d", content)),
                )
            corpus.append(rec)
    encoded = json.dumps(corpus, sort_keys=True).encode()
    (r.root / "narrative_inventory.json.gz").write_bytes(
        gzip.compress(encoded, mtime=0)
    )
    (r.root / "narrative_inventory.sha256").write_text(digest(encoded) + "\n")


def link_report_content(r, runtime):
    raw = gzip.decompress((r.root / "narrative_inventory.json.gz").read_bytes())
    rows = json.loads(raw)
    details = {}
    for x in rows:
        if not (
            x.get("own_aware_clock")
            and x.get("own_symbol")
            and x.get("action_or_thesis_field")
        ):
            continue
        body = (runtime / x["path"]).read_bytes()
        if digest(body) != x["sha256"]:
            raise ValueError("Report changed after inventory")
        details[x["sha256"]] = json.loads(body)
    encoded = json.dumps(details, sort_keys=True, ensure_ascii=False).encode()
    (r.root / "report_details.json.gz").write_bytes(gzip.compress(encoded, mtime=0))
    (r.root / "report_details.sha256").write_text(digest(encoded) + "\n")


def admissions(r):
    raw = gzip.decompress((r.root / "report_details.json.gz").read_bytes())
    if digest(raw) != (r.root / "report_details.sha256").read_text().strip():
        raise ValueError("Detailed report vintage differs")
    details = json.loads(raw)
    theses = r.obj(C + "thesis_dossiers.local.json")["records"]
    assess = {Path(k).stem for k in r.paths(C + "opportunities.local/assessments/")}
    thesis_hash = {x["record_sha256"] for x in theses}
    by_id = {(x["review_id"], x["version"]) for x in theses}
    c = Counter()
    for d in details.values():
        if canonical(d) in assess:
            c["identical_canonical_research_assessment"] += 1
        elif (
            canonical({k: v for k, v in d.items() if k != "record_sha256"})
            in thesis_hash
        ):
            c["identical_canonical_thesis_payload"] += 1
        elif (d.get("review_id"), d.get("version")) in by_id:
            c["matching_review_version_but_different_content"] += 1
        else:
            c["unmatched_dated_research_or_draft"] += 1
    return dict(c)


def summarize(r):
    raw = gzip.decompress((r.root / "narrative_inventory.json.gz").read_bytes())
    if digest(raw) != (r.root / "narrative_inventory.sha256").read_text().strip():
        raise ValueError("Report inventory digest differs")
    rows = json.loads(raw)
    unique = {x["sha256"]: x for x in rows}
    sent = r.csv(E + "daily_delivery_ledger.csv")
    bindings = {
        x[k]
        for x in sent
        if x["email_sent"] == "yes"
        for k in ["decision_sha256", "brief_text_sha256", "brief_html_sha256"]
        if x[k]
    }
    for k in r.paths(P):
        if k.endswith("/manifest.json"):
            bindings.update(r.obj(k)["members"].values())
    count = Counter()
    for h, x in unique.items():
        count["unique_" + x["structure"]] += 1
        if h in bindings:
            count["published_digest_matches"] += 1
        if (
            x.get("own_aware_clock")
            and x.get("own_symbol")
            and x.get("action_or_thesis_field")
        ):
            count["dated_symbol_and_action_or_thesis_field"] += 1
            if h not in bindings:
                count["dated_symbol_action_without_publication_digest"] += 1
        if x.get("action_vocabulary") and x.get("date_literal"):
            count["text_with_date_and_action_vocabulary"] += 1
    return {"inspected_candidates": len(rows), "unique_bytes": len(unique), **count}


if __name__ == "__main__":
    a = argparse.ArgumentParser()
    a.add_argument("--state", type=Path, default=DEFAULT)
    a.add_argument("--runtime", type=Path, default=RUNTIME)
    args = a.parse_args()
    r = Reader(safe(args.state))
    if (r.root / "narrative_inventory.json.gz").exists():
        raise ValueError("Vintage already exists")
    scan(r, args.runtime)
    link_report_content(r, args.runtime)
