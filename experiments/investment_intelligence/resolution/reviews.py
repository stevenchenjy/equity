"""One isolated ChatGPT research review per grouped material event, without broker access."""

from datetime import UTC, datetime, timedelta
from pathlib import Path
import json
import re
import subprocess
import sys
from tempfile import TemporaryDirectory

from experiments.phase_vi_hardening.reporting import custody
from experiments.operational_integration.operations.worker import written
from ..journal import key

ROOT = Path(__file__).resolve().parents[3]
FIELDS = ("material_change", "counterevidence", "next_check")
SCHEMA = {
    "type": "object",
    "properties": {k: {"type": "string"} for k in FIELDS},
    "required": list(FIELDS),
    "additionalProperties": False,
}


def initialize(db):
    db.execute("""CREATE TABLE IF NOT EXISTS opportunity_reviews(
        id TEXT PRIMARY KEY, slot TEXT NOT NULL, input TEXT NOT NULL, state TEXT NOT NULL,
        claimed_at TEXT, finished_at TEXT, result TEXT, usage TEXT, error TEXT, rendered_state TEXT)""")

    db.execute("""CREATE TABLE IF NOT EXISTS review_clarifications(
        seq INTEGER PRIMARY KEY, review_id TEXT NOT NULL, field TEXT NOT NULL, before_text TEXT NOT NULL,
        after_text TEXT NOT NULL, source TEXT NOT NULL, observed TEXT NOT NULL, UNIQUE(review_id,field,before_text))""")
    db.execute("""CREATE TRIGGER IF NOT EXISTS keep_clarifications BEFORE DELETE ON review_clarifications
                BEGIN SELECT RAISE(ABORT,'immutable'); END""")
    db.execute("""CREATE TRIGGER IF NOT EXISTS seal_clarifications BEFORE UPDATE ON review_clarifications
                BEGIN SELECT RAISE(ABORT,'immutable'); END""")


def clarify(db, home, ident, field, before, after, source):
    """Append a source-checked correction without overwriting the original provider response."""
    initialize(db)
    result = db.execute(
        "SELECT result FROM opportunity_reviews WHERE id=? AND state='completed'",
        (ident,),
    ).fetchone()
    if (
        field not in FIELDS
        or not result
        or json.loads(result[0])[field].count(before) != 1
        or not after
        or not source.startswith("https://")
    ):
        raise ValueError("clarification lacks an exact source statement")
    with db:
        db.execute(
            "INSERT OR IGNORE INTO review_clarifications(review_id,field,before_text,after_text,source,observed) VALUES(?,?,?,?,?,?)",
            (ident, field, before, after, source, datetime.now(UTC).isoformat()),
        )
    render(db, home, ident)


def enqueue(db, packet):
    registry = packet["resolution_registry"]
    facts = []
    tokens = []
    for event, case, note in zip(
        registry["events"],
        packet["research"]["opportunities"],
        packet["resolution"]["cases"],
        strict=True,
    ):
        if not event["reasons"]:
            continue
        tokens.append(event["event_id"])
        # The external model receives public issuer evidence only. The full packet,
        # brokerage observations, holdings, allocation and local source paths stay private.
        urls = []
        for source in note.get("sources") or []:
            url = source.get("url", "") if isinstance(source, dict) else ""
            if url.startswith("https://") and "?" not in url:
                urls.append(url)
        financials = []
        for metric, fact in (case.get("fundamentals") or {}).items():
            if (
                isinstance(fact, dict)
                and str(fact.get("source", "")).startswith(
                    "https://www.sec.gov/Archives/"
                )
                and isinstance(fact.get("value"), (int, float))
            ):
                financials.append(
                    {
                        k: fact[k]
                        for k in ("label", "value", "period_end", "source")
                        if k in fact
                    }
                )
        filings = [
            str(accession)
            for accession in case.get("material_filing_accessions", [])
            if isinstance(accession, str)
        ]
        facts.append(
            {
                "symbol": case["symbol"],
                "accepted_filing_accessions": filings,
                "dated_public_financial_metrics": financials[:5],
                "horizon": case["horizon"],
                "reasons": event["reasons"],
                "public_evidence": [
                    str(x)[:700] for x in note.get("public_review_evidence", [])[:3]
                ],
                "public_sources": urls[:4],
            }
        )
    new = set(registry["discovery_events"])
    for lead in packet["resolution"]["discovery"].get("leads", []):
        if lead["evidence_key"] in new:
            tokens.append(registry["discovery_event_ids"][lead["evidence_key"]])
            facts.append(
                {
                    "symbol": lead["symbol"],
                    "reason": lead["kind"],
                    "public_evidence": [
                        str(lead.get("public_review_evidence", ""))[:500]
                    ],
                }
            )
    if not tokens:
        return None
    request = key(["codex-material-review", sorted(tokens)])
    db.execute(
        "INSERT OR IGNORE INTO opportunity_reviews(id,slot,input,state) VALUES(?,?,?,'queued')",
        (request, packet["slot"], json.dumps(facts, ensure_ascii=False)),
    )
    return request


def analyze(facts):
    module_path = str(ROOT / "09_scripts/equity_research")
    if module_path not in sys.path:
        sys.path.insert(0, module_path)
    from shadow_llm_provider import (
        CodexCliProvider,
        ShadowProviderError,
        minimal_codex_environment,
    )

    config = json.loads(
        (ROOT / "00_project_control/shadow_llm_config.json").read_bytes()
    )
    settings = config["provider"]
    executable = Path(settings["executable"])
    provider = CodexCliProvider(
        executable,
        expected_sha256=settings["executable_sha256"],
        timeout_seconds=120,
        chatgpt_only=True,
    )
    with TemporaryDirectory() as tmp:
        auth = subprocess.run(
            [str(executable), "login", "status"],
            cwd=tmp,
            env=minimal_codex_environment(Path(tmp)),
            text=True,
            capture_output=True,
            timeout=10,
        )
    if (
        auth.returncode
        or (auth.stdout + auth.stderr).strip() != "Logged in using ChatGPT"
    ):
        raise ShadowProviderError(
            "ChatGPT subscription session unavailable",
            failure_code="provider_auth_error",
        )
    role = config["roles"]["analyst"]
    response = provider.generate(
        role="analyst",
        model=role["model"],
        reasoning_effort=role["reasoning_effort"],
        schema=SCHEMA,
        instructions="Assess the supplied public research changes. Give a short qualitative material implication, counterevidence and a measurable next check. Numerical facts are displayed separately from your interpretation. Do not transcribe amounts, counts, growth rates or prices. Retain exact segment, issuer, metric, comparison period and acquisition scope. Do not use an issuer-wide description for segment evidence. Use English. Cite the issuer name and distinguish measured data from assumptions. Some event records contain only identifiers; explicitly limit conclusions to supplied evidence. No new forecasts, probabilities, orders or account recommendations.",
        input_payload={"material_events": facts},
    )
    if set(response.payload) != set(FIELDS) or not all(
        isinstance(v, str) and 0 < len(v) <= 4000 for v in response.payload.values()
    ):
        raise ValueError("invalid research review response")
    return {
        **response.payload,
        "_format": "source_linked_interpretation",
    }, response.metadata["authoritative_token_usage"]


def status(db, ident):
    if not ident:
        return {"state": "no_material_request", "requests": 0}
    result = db.execute(
        "SELECT state,usage,error FROM opportunity_reviews WHERE id=?", (ident,)
    ).fetchone()
    return {
        "id": ident,
        "state": result[0],
        "requests": 1,
        "reported_usage": json.loads(result[1]) if result[1] else None,
        "error": result[2],
    }


def render(db, home, ident, *, verify=False):
    state, result, error, usage, raw_input = db.execute(
        "SELECT state,result,error,usage,input FROM opportunity_reviews WHERE id=?",
        (ident,),
    ).fetchone()
    dest = custody.private_directory(
        home, Path(home) / "research-reviews", create=not verify
    )
    lines = [
        "# Material-change research review",
        "",
        f"Review status is {state.replace('_', ' ')}.",
    ]
    if result:
        note = json.loads(result)
        clarifications = list(
            db.execute(
                "SELECT field,before_text,after_text,source,observed FROM review_clarifications WHERE review_id=? ORDER BY seq",
                (ident,),
            )
        )
        if clarifications:
            lines.extend(
                [
                    "",
                    "This assessment includes subsequent source checks. The original model response is retained in the review journal.",
                ]
            )
        facts = json.loads(raw_input)
        source_claims = [
            claim
            for fact in facts
            for claim in fact.get("public_evidence", [])
            if claim
        ]
        for k in FIELDS:
            interpretation = note[k]
            if note.get("_format") == "source_linked_interpretation":
                sentences = re.split(r"(?<=[.!?])\s+", interpretation)
                accepted = [
                    text
                    for text in sentences
                    if not re.search(
                        r"[$€£]\s*\d|\d[\d.,]*\s*(?:%|×|bps|basis points|million|billion)",
                        text,
                        re.I,
                    )
                    or any(text in claim for claim in source_claims)
                ]
                interpretation = (
                    " ".join(accepted)
                    or "Use the dated source evidence below for the numerical assessment."
                )
            sources = []
            for field, before, after, url, checked in clarifications:
                if field == k:
                    interpretation = interpretation.replace(before, after, 1)
                    sources.append(f"[Source check, {checked[:10]}]({url})")
            lines.extend(
                ["", "## " + k.replace("_", " ").capitalize(), "", interpretation]
            )
            if sources:
                lines.extend(["", " · ".join(dict.fromkeys(sources))])
        if note.get("_format") == "source_linked_interpretation":
            lines.extend(["", "## Dated public evidence", ""])
            used = set()
            for fact in facts:
                symbol = fact.get("symbol")
                evidence = fact.get("public_evidence") or []
                if symbol in used or not evidence or not evidence[0]:
                    continue
                used.add(symbol)
                urls = fact.get("public_sources") or []
                link = f" [Public source]({urls[0]})" if urls else ""
                lines.append(f"- **{symbol}.** {evidence[0]}{link}")
                if len(used) == 3:
                    break
    if error:
        lines.extend(
            [
                "",
                f"The recorded diagnostic is `{error}`. The source research and decision are available in the original report.",
            ]
        )
    if usage:
        u = json.loads(usage)
        lines.extend(
            [
                "",
                f"Codex reported {u['input_tokens']:,} input tokens and {u['output_tokens']:,} output tokens.",
            ]
        )
    raw = ("\n".join(lines) + "\n").encode()
    target = Path(home) / "research-reviews" / (ident + ".md")
    existing = custody.read(target, private=True, missing=True) if dest else None
    if verify:
        if existing != raw:
            raise ValueError(
                "research review rendering differs from its recorded state"
            )
        return
    if existing != raw:
        written(target, raw)
    with db:
        db.execute(
            "UPDATE opportunity_reviews SET rendered_state=? WHERE id=? AND state=? AND rendered_state IS NOT ?",
            (state, ident, state, state),
        )


def dispatch(db, home, call=analyze):
    initialize(db)
    now = datetime.now(UTC)
    with db:
        # Interrupted runs have unknown provider disposition. Preserve the reservation.
        stale = db.execute(
            "SELECT id FROM opportunity_reviews WHERE state='running' AND claimed_at<?",
            ((now - timedelta(minutes=10)).isoformat(),),
        ).fetchall()
        for (ident,) in stale:
            db.execute(
                "UPDATE opportunity_reviews SET state='interrupted',error='completion_unverified' WHERE id=? AND state='running'",
                (ident,),
            )
    for (ident,) in stale:
        render(db, home, ident)
    with db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            "SELECT id,input FROM opportunity_reviews WHERE state='queued' ORDER BY rowid LIMIT 1"
        ).fetchone()
        if row:
            db.execute(
                "UPDATE opportunity_reviews SET state='running',claimed_at=? WHERE id=?",
                (now.isoformat(), row[0]),
            )
    if row:
        ident, raw = row
        render(db, home, ident)
        try:
            result, usage = call(json.loads(raw))
            status, err = "completed", None
        except Exception as exc:
            result, usage = None, None
            status, err = (
                "unavailable",
                getattr(exc, "failure_code", type(exc).__name__),
            )
        with db:
            db.execute(
                "UPDATE opportunity_reviews SET state=?,finished_at=?,result=?,usage=?,error=? WHERE id=?",
                (
                    status,
                    datetime.now(UTC).isoformat(),
                    json.dumps(result) if result else None,
                    json.dumps(usage) if usage else None,
                    err,
                    ident,
                ),
            )
        render(db, home, ident)
    # A crash can leave a previous rendering in place after the database commit.
    # Repair any interrupted transition and check a bounded recent set for loss.
    waiting = db.execute(
        "SELECT id FROM opportunity_reviews WHERE rendered_state IS NOT state"
    ).fetchall()
    recent = db.execute(
        "SELECT id FROM opportunity_reviews ORDER BY rowid DESC LIMIT 5"
    ).fetchall()
    for (ident,) in dict.fromkeys(waiting + recent):
        render(db, home, ident)


def audit(db, home):
    counts = {}
    for ident, state in db.execute("SELECT id,state FROM opportunity_reviews"):
        render(db, home, ident, verify=True)
        counts[state] = counts.get(state, 0) + 1
    return counts
