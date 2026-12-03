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
from ..journal import key, stamp
from . import allowance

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

    db.execute("""CREATE TABLE IF NOT EXISTS review_subjects(
        subject TEXT PRIMARY KEY, evidence TEXT NOT NULL, request TEXT NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS review_deferrals(
        request TEXT NOT NULL, observed TEXT NOT NULL, retry_at TEXT NOT NULL,
        reason TEXT NOT NULL, PRIMARY KEY(request,observed))""")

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


def case_fact(case, note, leads=()):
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
            and str(fact.get("source", "")).startswith("https://www.sec.gov/Archives/")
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
    # An actionable native buy also depends on current issuer and macro discoveries.
    # These public inputs can arrive before the ordinary case receives a new filing key.
    catalysts = []
    if (
        case.get("eligible_for_simulated_entry")
        and (case.get("native_terms") or {}).get("side") == "buy"
    ):
        for lead in leads:
            kind = lead["kind"]
            if kind == "macro_catalyst" or (
                lead["symbol"] == case["symbol"]
                and kind in {"material_filing", "issuer_catalyst"}
            ):
                catalysts.append(
                    {
                        "kind": kind,
                        "evidence_key": lead["evidence_key"],
                        "public_evidence": str(
                            lead.get("public_review_evidence") or ""
                        )[:500],
                    }
                )
        catalysts.sort(key=lambda item: item["evidence_key"])
    return {
        "symbol": case["symbol"],
        "horizon": case["horizon"],
        "accepted_filing_accessions": sorted(filings),
        "current_entry_catalysts": catalysts,
        "dated_public_financial_metrics": financials[:5],
        "public_evidence": [
            str(x)[:700] for x in note.get("public_review_evidence", [])[:3]
        ],
        "public_sources": urls[:4],
    }


def public_key(fact):
    # Event labels and their timestamps cannot make the same issuer evidence new.
    return key({k: v for k, v in fact.items() if k not in ("reasons", "case_family")})


def enqueue(db, packet):
    registry = packet["resolution_registry"]
    facts, tokens, changed = [], [], []
    requirements = []
    packet["entry_research"] = requirements
    for event, case, note in zip(
        registry["events"],
        packet["research"]["opportunities"],
        packet["resolution"]["cases"],
        strict=True,
    ):
        terms = case.get("native_terms") or {}
        entry = case.get("eligible_for_simulated_entry") and terms.get("side") == "buy"
        if not event["reasons"] and not entry:
            continue
        subject = event["opportunity_id"]
        prior = db.execute(
            "SELECT evidence,request FROM review_subjects WHERE subject=?", (subject,)
        ).fetchone()
        fact = case_fact(case, note, packet["resolution"]["discovery"].get("leads", []))
        family = case.get("case_family")
        evidence = public_key(fact)
        # Adopted thesis changes and an actionable entry merit review. Ordinary
        # mark-to-market, indicative spreads and household blocking states do not.
        adopted = {
            k: (v.get("assumptions"), v.get("target_price"), v.get("horizon"))
            for k, v in (case.get("scenarios") or {}).items()
            if isinstance(v, dict) and v.get("capital_comparison_eligible") is True
        }
        signature = key(
            [
                evidence,
                case.get("thesis"),
                case.get("invalidation"),
                adopted,
                bool(entry),
            ]
        )
        needed = None
        if entry:
            needed = dict(
                symbol=case["symbol"],
                family=family,
                horizon=case["horizon"],
                decision_id=terms["instruction_id"],
                evidence=evidence,
                request=None,
            )
            requirements.append(needed)
        if prior and prior[0] == signature:
            if needed is not None:
                needed["request"] = prior[1]
            continue
        if not entry and (
            family in {"strategic_beta", "market_swing", "portfolio_hedge"}
            or not prior
            and event["reasons"] == ["instrument_economics"]
        ):
            continue
        if not any(
            fact[k]
            for k in (
                "public_evidence",
                "dated_public_financial_metrics",
                "accepted_filing_accessions",
                "current_entry_catalysts",
            )
        ):
            continue
        tokens.append(event["event_id"])
        facts.append(
            dict(
                fact,
                case_family=family,
                reasons=event["reasons"] or ["entry_requires_review"],
            )
        )
        changed.append((subject, signature, needed))
    new = set(registry["discovery_events"])
    for lead in packet["resolution"]["discovery"].get("leads", []):
        if lead["evidence_key"] in new and lead["kind"] not in {
            "ranked_stock",
            "ranked_etf",
            "sector_comparison",
        }:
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
    for subject, signature, needed in changed:
        db.execute(
            "INSERT INTO review_subjects VALUES(?,?,?) ON CONFLICT(subject) DO UPDATE SET "
            "evidence=excluded.evidence,request=excluded.request",
            (subject, signature, request),
        )
        if needed is not None:
            needed["request"] = request
    return request


def entry_states(db, packet, asof):
    """Check only current native purchases; unfinished research cannot disable monitoring or exits."""
    outcomes = {}
    expected = {}
    notes = {
        (n["symbol"], n["case_family"], n["horizon"]): n
        for n in packet.get("resolution", {}).get("cases", [])
    }
    for case in packet["research"]["opportunities"]:
        terms = case.get("native_terms") or {}
        if case.get("eligible_for_simulated_entry") and terms.get("side") == "buy":
            identity = (
                terms["instruction_id"],
                case["symbol"],
                case["case_family"],
                case["horizon"],
            )
            note = notes.get(identity[1:])
            expected[identity] = (
                public_key(
                    case_fact(
                        case, note, packet["resolution"]["discovery"].get("leads", [])
                    )
                )
                if note
                else None
            )
    for requirement in packet.get("entry_research", []):
        ident = requirement["decision_id"]
        identity = (
            ident,
            requirement["symbol"],
            requirement["family"],
            requirement["horizon"],
        )
        if (
            expected.pop(identity, None) != requirement["evidence"]
            or not requirement["evidence"]
        ):
            outcomes[ident] = "unverified_review"
            continue
        reference = requirement["request"]
        row = db.execute(
            "SELECT state,input,result,finished_at FROM opportunity_reviews WHERE id=?",
            (reference,),
        ).fetchone()
        state = row[0] if row else "missing_review"
        if state == "completed":
            result = json.loads(row[2])
            matches = [
                f
                for f in json.loads(row[1])
                if (f.get("symbol"), f.get("case_family"), f.get("horizon"))
                == (
                    requirement["symbol"],
                    requirement["family"],
                    requirement["horizon"],
                )
                and public_key(f) == requirement["evidence"]
            ]
            if (
                len(matches) != 1
                or stamp(row[3]) > asof
                or not all(
                    isinstance(result.get(k), str) and result[k].strip() for k in FIELDS
                )
            ):
                state = "unverified_review"
        # Multiple cases supporting one order must all have completed.
        if outcomes.get(ident, "completed") == "completed":
            outcomes[ident] = state
    for ident, *_ in expected:
        outcomes[ident] = "missing_review"
    return outcomes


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
    with TemporaryDirectory() as tmp:
        allowance.check(executable, Path(tmp), minimal_codex_environment(Path(tmp)))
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


def usage_summary(db):
    rows = list(db.execute("SELECT state,usage FROM opportunity_reviews"))
    metered = [json.loads(u) for _, u in rows if u]
    retry = db.execute("SELECT MAX(retry_at) FROM review_deferrals").fetchone()[0]
    return dict(
        requests=len(rows),
        metered_completions=len(metered),
        input_tokens=sum(u["input_tokens"] for u in metered),
        output_tokens=sum(u["output_tokens"] for u in metered),
        waiting=sum(state == "waiting_for_allowance" for state, _ in rows),
        retry_at=retry if retry and stamp(retry) > datetime.now(UTC) else None,
    )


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
    deferred = db.execute(
        "SELECT observed,retry_at,reason FROM review_deferrals WHERE request=? ORDER BY observed DESC LIMIT 1",
        (ident,),
    ).fetchone()
    if deferred:
        lines.extend(
            [
                "",
                f"The provider check at {deferred[0]} recorded {deferred[2]}. Its earliest retry was scheduled for {deferred[1]}.",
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


def dispatch(db, home, call=analyze, *, clock=lambda: datetime.now(UTC)):
    initialize(db)
    now = clock()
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
            """SELECT id,input FROM opportunity_reviews WHERE state IN ('queued','waiting_for_allowance')
               AND NOT EXISTS (SELECT 1 FROM review_deferrals WHERE retry_at>?)
               AND NOT EXISTS (SELECT 1 FROM opportunity_reviews WHERE state='running')
               ORDER BY rowid LIMIT 1""",
            (now.isoformat(),),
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
            retry_at = getattr(exc, "retry_at", None) or (
                clock() + timedelta(minutes=30)
            )
            status, err = (
                "unavailable",
                getattr(exc, "failure_code", type(exc).__name__),
            )
        with db:
            if err in ("provider_rate_limit", "allowance_unverified"):
                status = "waiting_for_allowance"
                db.execute(
                    "INSERT INTO review_deferrals VALUES(?,?,?,?)",
                    (ident, now.isoformat(), retry_at.isoformat(), err),
                )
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
