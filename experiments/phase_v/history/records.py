"""Reconstruct the as-recorded decisions only; prices and results are separate."""

import collections
from datetime import datetime
import json
from pathlib import Path
from zoneinfo import ZoneInfo

from archive import AX, C, D, E, P, PLANS, canonical

NY = ZoneInfo("America/New_York")
CUTOFF = "2026-12-01"


def stamp(s):
    v = datetime.fromisoformat(s.replace("Z", "+00:00"))
    if v.tzinfo is None:
        raise ValueError("Timestamp requires its original offset")
    return v.astimezone(NY)


def fnum(v):
    try:
        n = float(v)
        return n if n > 0 else None
    except (ValueError, TypeError):
        return None


def records(r):
    totals = {}
    rows = {}

    def insert(source, key, ticker, when, action, raw=None, **extra):
        dt = stamp(when)
        if dt.date().isoformat() > CUTOFF or not ticker:
            return
        identity = (source, key, ticker)
        row = dict(
            source=source,
            key=key,
            ticker=ticker,
            at=dt.isoformat(),
            action=action,
            raw_action=raw or action,
            **extra,
        )
        if identity not in rows or row["at"] < rows[identity]["at"]:
            rows[identity] = row

    key = C + "recommendation_snapshots.local.jsonl"
    for line in r.raw(key).splitlines():
        d = json.loads(line)
        keys = ["decision_fingerprint", "market_session", "ticker", "role"]
        if d["schema_version"] == "recommendation_snapshot_v2":
            keys += ["plan_id", "plan_version", "thesis_id", "thesis_version"]
        if canonical({k: d[k] for k in keys}) != d["snapshot_id"]:
            raise ValueError("Invalid snapshot identity")
        insert(
            "recommendation",
            d["snapshot_id"],
            d["ticker"],
            d["created_at"],
            d["classification"],
            d["action_label"],
            role=d["role"],
            confidence=d.get("confidence"),
            has_prospective_scores=bool(d.get("prospective_scores")),
            has_conviction_score=d.get("conviction_score") is not None,
            market_session=d["market_session"],
            ref=fnum(d["reference_price"]),
            target=fnum(d["valuation_base_price"]),
            thesis=d.get("thesis_id"),
            plan=d.get("plan_id"),
            fingerprint=d["decision_fingerprint"],
        )
    receipts = r.csv(E + "daily_delivery_ledger.csv")
    extra = json.loads((r.root / "recovered.json").read_text())
    r.manifest.update(extra)
    confirmed = [
        x
        for x in receipts
        if x["email_sent"] == "yes" and x["timestamp"][:10] <= CUTOFF
    ]
    resolvable = 0

    def capital(d, when, src):
        for x in d.get("decisions", []):
            if x.get("ticker"):
                ts = max(stamp(when), stamp(x["decision_timestamp"])).isoformat()
                insert(
                    "capital_publication",
                    canonical(x),
                    x["ticker"],
                    ts,
                    x["decision"],
                    archive=src,
                )

    for d in confirmed:
        sha = d["decision_sha256"]
        k = E + "sent_decisions.local/" + sha + ".json"
        if not sha or r.manifest.get(k) != sha:
            continue
        a = r.obj(k)
        resolvable += 1
        for section in ["watch_candidates", "held_positions"]:
            for v in a.get(section, []):
                if not v.get("ticker"):
                    continue
                action = v.get("action") or v.get("label") or "unspecified"
                insert(
                    "delivered_instruction",
                    sha + ":" + section,
                    v["ticker"],
                    d["timestamp"],
                    action,
                    archive=sha,
                    role=section,
                    ref=fnum(v.get("current_price")),
                    target=fnum(v.get("valuation_base_price")),
                    market_session=(a.get("market_gate") or {}).get("market_session"),
                )
        capital(a.get("capital_decision") or {}, d["timestamp"], "sent")
    totals["delivery"] = {
        "sent_receipts": len(confirmed),
        "with_archived_decision": resolvable,
        "missing_archived_decision": len(confirmed) - resolvable,
        "recovered_extra_unique_envelopes": len(extra),
    }
    gen = 0
    for k in r.paths(P):
        if not k.endswith("/manifest.json"):
            continue
        meta = r.obj(k)
        cp = k.replace("/manifest.json", "/capital_decision.local.json")
        dig = next(
            (
                v
                for path, v in meta["members"].items()
                if path.endswith("/capital_decision.local.json")
            ),
            None,
        )
        if dig != r.manifest[cp]:
            raise ValueError("Bad publication manifest")
        d = r.obj(cp)
        if not d.get("generated_at"):
            totals["publication_manifests_without_dated_capital_decision"] = (
                totals.get("publication_manifests_without_dated_capital_decision", 0)
                + 1
            )
            continue
        published = (meta.get("provenance") or {}).get(
            "generated_at", d["generated_at"]
        )
        if stamp(published).date().isoformat() <= CUTOFF:
            gen += 1
            capital(
                d,
                max(stamp(published), stamp(d["generated_at"])).isoformat(),
                "generation",
            )
    totals["archived_publication_manifests"] = gen
    plans = r.obj(PLANS)["records"]
    for v in plans:
        if v["record_hash"] != canonical(
            {k: w for k, w in v.items() if k != "record_hash"}
        ):
            raise ValueError("Bad plan")
        # Later review cannot make an instruction available at an earlier effective time.
        insert(
            "versioned_plan",
            v["record_hash"],
            v["ticker"],
            max(stamp(v["effective_at"]), stamp(v["recorded_at"])).isoformat(),
            v["action"],
            state=v["state"],
            plan=v["plan_id"],
            version=v["version"],
        )
    theses = r.obj(C + "thesis_dossiers.local.json")["records"]
    retro = []
    by_thesis = {x["record_sha256"]: x for x in theses}
    for v in theses:
        if v["record_sha256"] != canonical(
            {k: w for k, w in v.items() if k != "record_sha256"}
        ):
            raise ValueError("Bad thesis")
        when = max(
            stamp(v["reviewed_at"]),
            stamp(
                (v.get("research_method") or {}).get("authored_at", v["reviewed_at"])
            ),
        )
        insert(
            "authored_thesis",
            v["record_sha256"],
            v["ticker"],
            when.isoformat(),
            v["review_state"],
        )
        ret = v.get("retrospective") or {}
        if ret and when.date().isoformat() <= CUTOFF:
            old = by_thesis[ret["original_record_sha256"]]
            if old["review_id"] != ret["original_review_id"]:
                raise ValueError("Bad retrospective link")
            retro.append(
                {
                    "original": old["record_sha256"],
                    "assessment": v["record_sha256"],
                    "result": ret["business_outcome"]["status"],
                }
            )
    totals["explicit_business_retrospectives"] = dict(
        collections.Counter(x["result"] for x in retro)
    )
    totals["thesis_versions_with_invalidation"] = sum(
        bool(x["invalidation_conditions"]) for x in theses
    )
    for k in r.paths(D + "company_valuation_observations.local/"):
        d = r.obj(k)
        v = d["projection"]
        if (
            d["observation_sha256"] != Path(k).stem
            or canonical(
                {
                    a: b
                    for a, b in d.items()
                    if a not in {"observation_sha256", "observed_at"}
                }
            )
            != d["observation_sha256"]
        ):
            raise ValueError("Invalid company valuation")
        insert(
            "company_valuation",
            d["observation_sha256"],
            v["ticker"],
            d["observed_at"],
            v["status"],
            ref=fnum(v.get("current_price")),
            target=fnum(v.get("scenario_prices", {}).get("base")),
            market_session=v.get("as_of_market_session"),
        )
    # A later admission cannot be backdated to an author's earlier review. The earliest
    # immutable projection naming the case or its complete store establishes availability.
    projections = [
        r.obj(k) for k in r.paths(D + "company_valuation_observations.local/")
    ]
    by_store = collections.defaultdict(list)
    by_case = collections.defaultdict(list)
    for x in projections:
        by_store[x["admission_store_sha256"]].append(x)
        rec = x.get("admission", {}).get("record_sha256")
        if rec:
            by_case[rec].append(x)
    admitted = {}
    seen_at = collections.defaultdict(list)
    input_rows = 0
    for k in r.paths(D + "company_valuation_admission_history.local/"):
        if Path(k).stem != r.manifest[k]:
            raise ValueError("Admission store digest differs")
        for d in r.obj(k)["records"]:
            input_rows += 1
            key = d["record_sha256"]
            if canonical({a: b for a, b in d.items() if a != "record_sha256"}) != key:
                raise ValueError("Case digest differs")
            admitted[key] = d
            seen_at[key].extend(x["observed_at"] for x in by_store[Path(k).stem])
    eligible = 0
    for key, d in admitted.items():
        clocks = seen_at[key] + [x["observed_at"] for x in by_case[key]]
        if not clocks:
            continue
        when = max(stamp(d["reviewed_at"]), min(stamp(t) for t in clocks))
        matching = [
            x["projection"]
            for x in by_case[key]
            if stamp(x["observed_at"]) == when
            and x["projection"]["status"] == "complete"
        ]
        q = matching[0] if matching else {}
        insert(
            "admitted_valuation_case",
            key,
            d["ticker"],
            when.isoformat(),
            "versioned_scenario",
            ref=fnum(q.get("current_price")),
            target=fnum(d["scenario_prices"].get("base")),
            market_session=q.get("as_of_market_session"),
            original_horizon=d["horizon"],
            case_id=d["case_id"],
        )
        eligible += 1
    totals["valuation_case_inventory"] = {
        "historical_store_record_appearances": input_rows,
        "unique_case_versions": len(admitted),
        "with_unambiguous_observation_clock": eligible,
        "distinct_forecast_horizon_texts": len(
            {x["horizon"] for x in admitted.values()}
        ),
    }
    totals["valuation_input_record_appearances"] = sum(
        len(r.obj(k)["records"]) for k in r.paths(D + "valuation_input_history.local/")
    )
    checks = []
    for k in r.paths(C + "opportunities.local/assessments/"):
        d = r.obj(k)
        if canonical(d) != Path(k).stem:
            raise ValueError("Invalid assessment")
        insert(
            "research_assessment",
            Path(k).stem,
            d["ticker"],
            d["assessed_at"],
            d["conclusion"],
            event=(d.get("earnings_event_review") or {}).get("event_id"),
        )
        if (d.get("earnings_event_review") or {}).get("event_id"):
            checks.append(d)
    events = r.obj(C + "opportunities.local/store.json")["events"]
    latest = ""
    names = {}
    cnt = collections.Counter()
    for ev in events:
        if ev["previous_hash"] != latest or ev["record_hash"] != canonical(
            {k: v for k, v in ev.items() if k != "record_hash"}
        ):
            raise ValueError("Research journal chain differs")
        latest = ev["record_hash"]
        if stamp(ev["recorded_at"]).date().isoformat() > CUTOFF:
            continue
        kind = ev["kind"]
        cnt[kind] += 1
        op = ev["opportunity_id"]
        if kind == "detected":
            names[op] = ev["observation"]["ticker"]
        if kind in ["detected", "transition"]:
            insert(
                "research_workflow",
                latest,
                names[op],
                ev["recorded_at"],
                ev["to_state"],
                opportunity_id=op,
                kind=kind,
            )
    totals["research_journal_events"] = dict(cnt)
    totals["existing_research_hypothetical_outcome_rows"] = len(
        r.obj(C + "opportunities.local/forward_outcomes.json")["outcomes"]
    )
    totals["production_evaluation_rows"] = len(
        r.csv(C + "recommendation_outcomes.local.csv")
    )
    totals["artifacts_in_inventory"] = {
        k: len(v) for k, v in r.obj("artifact_inventory.json").items()
    }
    totals["valuation_input_bundles"] = len(
        r.paths(D + "valuation_input_history.local/")
    )
    totals["company_admission_snapshots"] = len(
        r.paths(D + "company_valuation_admission_history.local/")
    )
    # Fill dates often carry no execution clock. Set a date-only row to the end of that NY day
    # and apply the same next-session-close convention. These are actual fills, with hypothetical subsequent paths.
    for x in r.csv(AX + "confirmed_execution_report.csv"):
        if x["canonical_state_applied"] == "yes" and x["order_status"] == "filled":
            day = x["fill_date"][:10]
            when = datetime.fromisoformat(day + "T23:59:59").replace(tzinfo=NY)
            insert(
                "actual_fill",
                x["execution_id"],
                x["ticker"],
                when.isoformat(),
                x["side"].upper(),
                timing_precision="date",
            )
    return list(rows.values()), totals, checks
