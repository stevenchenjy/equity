"""Read Equity's published research interfaces. Source files are opened read-only."""

import csv
import gzip
import json
import re
from pathlib import Path
from engine import append, aware, canonical, now, seal, sha

SECTION = (
    "held_positions",
    "eligible_action_review_candidates",
    "eligible_new_position_review_candidates",
    "watch_candidates",
    "pending_stability_candidates",
)


def history_events(path):
    # Production rewrites large indented envelopes atomically; stream just one event at a time.
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt") as f:
        event, found = [], False
        for line in f:
            if not found:
                if line.startswith('  "events": []'):
                    return
                if line.startswith('  "events": ['):
                    found = True
                continue
            if not event and line.startswith("  ]"):
                return
            if line.startswith("    {") or event:
                event.append(line)
                if line.rstrip() in ("    },", "    }"):
                    yield json.loads("".join(event).rstrip().removesuffix(","))
                    event = []
        raise ValueError("unexpected opportunity history layout; cursor retained")


def inventory(runtime, home):
    base = runtime / "04_research/company_research"
    snapshots = base / "recommendation_snapshots.local.jsonl"
    delivery = runtime / "07_automation/email_delivery/daily_delivery_ledger.csv"
    if not snapshots.is_file() or not delivery.is_file():
        raise FileNotFoundError("canonical decision inputs unavailable")
    yield "snapshots", snapshots
    yield "deliveries", delivery
    generations = runtime / "08_reviews/decision_publications.local/generations"
    if not generations.is_dir():
        raise FileNotFoundError("publication generations unavailable")
    for f in sorted(generations.glob("*/manifest.json")):
        yield "capital_generation", f
    current = base / "opportunities.local/store.json"
    if current.is_file():
        yield "journal", current
    for d, pattern, kind in (
        (base / "opportunities.local/assessments", "*.json", "assessment"),
        (base / "opportunities.local/history", "*.json*", "journal"),
        (home / "inbox", "*.json", "submission"),
    ):
        if not d.is_dir():
            raise FileNotFoundError("missing " + kind + " directory")
        for f in sorted(d.glob(pattern)):
            if f.name.endswith((".json", ".json.gz")):
                yield kind, f


def read_source(kind, path, since, row_errors=None):
    if kind == "snapshots":
        with path.open() as f:
            for number, line in enumerate(f, 1):
                try:
                    r = json.loads(line)
                    args = (
                        "snapshot",
                        r["snapshot_id"],
                        r["created_at"],
                        r,
                        r["ticker"],
                        r["action_label"],
                    )
                    aware(args[2])
                except (ValueError, TypeError, KeyError) as e:
                    if row_errors is None:
                        raise
                    row_errors.append(
                        [
                            kind,
                            path.name,
                            type(e).__name__,
                            f"invalid snapshot line {number}",
                        ]
                    )
                    continue
                yield args
    elif kind == "capital_generation":
        m = json.loads(path.read_bytes())
        if m.get("kind") == "account_update_pending":
            return
        manifest_time = m.get("provenance", {}).get("generated_at")
        raw = (path.parent / "capital_decision.local.json").read_bytes()
        digest = m["members"]["08_reviews/current/capital_decision.local.json"]
        if sha(raw) != digest:
            raise ValueError("publication member differs from sealed manifest")
        capital = json.loads(raw)
        stamp = capital.get("generated_at") or manifest_time
        if not stamp:
            raise ValueError("capital decision has no source clock")
        if aware(stamp) < aware(since):
            return
        yield (
            "capital_generation",
            digest,
            stamp,
            dict(
                action=capital["action"],
                generation=path.parent.name,
                manifest_time=manifest_time,
                member_time=capital.get("generated_at"),
            ),
            None,
            capital["action"],
        )
        for i, r in enumerate(capital["decisions"]):
            yield (
                "capital_opportunity",
                f"{digest}/{i}",
                stamp,
                dict(r, generation=path.parent.name, member_sha256=digest),
                r["ticker"],
                r["decision"],
            )
    elif kind == "assessment":
        r = json.loads(path.read_bytes())
        yield (
            "assessment",
            r["opportunity_id"],
            r["assessed_at"],
            r,
            r["ticker"],
            r["conclusion"],
        )
    elif kind == "submission":
        r = json.loads(path.read_bytes())
        if not isinstance(r, dict):
            raise ValueError("submission must be an object")
        if r.get("kind") == "follow_up":
            yield "follow_up", r["decision_id"], r["observed_at"], r, None, r["outcome"]
            return
        if not all(
            isinstance(r.get(k), str) and r[k].strip()
            for k in ("decision_id", "source_time", "disposition")
        ):
            raise ValueError(
                "missing structured submission identity, time or disposition"
            )
        yield (
            "submission",
            r["decision_id"],
            r["source_time"],
            r,
            r.get("ticker"),
            r["disposition"],
        )
    elif kind == "journal":
        symbols = {}
        prior = ""
        for e in history_events(path):
            if not isinstance(e, dict):
                raise ValueError("invalid opportunity journal event")
            if e.get("previous_hash") != prior or e.get("record_hash") != sha(
                canonical({k: v for k, v in e.items() if k != "record_hash"}).encode()
            ):
                raise ValueError("opportunity journal source hash chain mismatch")
            prior = e["record_hash"]
            symbol = (e.get("observation") or {}).get("ticker") or e.get("ticker")
            oid = e["opportunity_id"]
            if symbol:
                symbols[oid] = symbol
            if e["kind"] in (
                "detected",
                "state_transition",
                "transition",
                "state_changed",
            ):
                if aware(e["recorded_at"]) >= aware(since):
                    yield (
                        "journal",
                        e["record_hash"],
                        e["recorded_at"],
                        e,
                        symbols.get(oid),
                        e.get("to_state") or e["kind"],
                    )
    elif kind == "deliveries":
        with path.open() as f:
            for number, row in enumerate(csv.DictReader(f), 2):
                try:
                    yield from publication(row, path, since)
                except (ValueError, TypeError, KeyError, OSError) as e:
                    if row_errors is None:
                        raise
                    row_errors.append(
                        [
                            kind,
                            path.name,
                            type(e).__name__,
                            f"invalid delivery line {number} {str(e)[:90]}",
                        ]
                    )


def publication(row, path, since):
    if aware(row["timestamp"]) < aware(since) or row["email_sent"].lower() not in (
        "yes",
        "true",
    ):
        return
    digest = row["decision_sha256"]
    if not re.fullmatch("[0-9a-f]{64}", digest):
        raise ValueError("invalid publication digest")
    raw = (path.parent / "sent_decisions.local" / (digest + ".json")).read_bytes()
    if sha(raw) != digest:
        raise ValueError("published decision content hash mismatch")
    pub = json.loads(raw)
    if not isinstance(pub, dict):
        raise ValueError("published decision must be an object")
    receipt_time = row["timestamp"]
    generated = pub.get("generated_at")
    if generated and aware(generated) > aware(receipt_time):
        raise ValueError("publication precedes decision generation")
    yield (
        "publication",
        digest,
        receipt_time,
        dict(receipt=row, decision_code=pub["decision_code"], generated_at=generated),
        None,
        pub["decision_code"],
    )
    # A delivery receipt establishes publication. Its timestamp
    # cannot turn a pre-existing recommendation into a new forecast.
    if generated and aware(generated) < aware(since):
        return
    by_symbol = {}
    for section in SECTION:
        for op in pub.get(section) or []:
            if isinstance(op, str) and op.strip():
                data = {"ticker": op.strip()}
            elif isinstance(op, dict) and op.get("ticker"):
                data = op
            else:
                raise ValueError("invalid published opportunity shape")
            by_symbol.setdefault(data["ticker"], {})[section] = data
    for sym, roles in by_symbol.items():
        detail = next((r for r in roles.values() if len(r) > 1), {"ticker": sym})
        disposition = (
            detail.get("action") or detail.get("classification") or next(iter(roles))
        )
        body = dict(
            detail,
            publication_digest=digest,
            published_roles=roles,
            decision_fingerprint=pub.get("decision_fingerprint"),
            generated_at=generated,
            origin_clock="decision_generation" if generated else "publication_only",
        )
        yield (
            "published_opportunity",
            f"{digest}/{sym}",
            generated or receipt_time,
            body,
            sym,
            disposition,
        )


def collect(db, runtime, home):
    (home / "inbox").mkdir(exist_ok=True, mode=0o700)
    db.execute("BEGIN IMMEDIATE")
    inception = db.execute(
        "SELECT sealed FROM ledger WHERE kind='inception'"
    ).fetchone()
    paths = list(inventory(runtime, home))
    stamps = {
        str(f): f"{s.st_ino}/{s.st_size}/{s.st_mtime_ns}"
        for _, f in paths
        for s in [f.stat()]
    }
    if not inception:
        installed = now()
        append(
            db,
            "inception",
            "phase_v",
            dict(
                source_count=len(paths),
                baseline_digest=sha(canonical(stamps).encode()),
                protocol_sha256=sha(
                    Path(__file__).with_name("protocol.json").read_bytes()
                ),
            ),
            installed,
        )
        db.executemany("INSERT INTO files VALUES(?,?)", stamps.items())
        db.commit()
        return []
    installed = inception[0]
    db.commit()
    crosswalk = Path(__file__).with_name("sectors.json")
    sector_map = json.loads(crosswalk.read_bytes())
    basket = crosswalk.with_name("sector_baskets.json").read_bytes()
    receipt = json.loads(crosswalk.with_name("sector_sources.json").read_bytes())
    if sha(basket) != receipt["crosswalk_sha256"]:
        raise ValueError("sector map differs from source receipt")
    sector_map.update(json.loads(basket))
    sector_digest = sha(canonical(sector_map).encode())
    errors = []
    for kind, path in paths:
        db.execute("BEGIN IMMEDIATE")
        try:
            prev = db.execute(
                "SELECT stamp FROM files WHERE path=?", (str(path),)
            ).fetchone()
            if not prev or prev[0] != stamps[str(path)]:
                row_errors = []
                for args in read_source(kind, path, installed, row_errors):
                    if args[0] == "follow_up":
                        _, decision_id, stamp, raw, _, outcome = args
                        sealed = now()
                        source = db.execute(
                            "SELECT sealed FROM ledger WHERE kind='decision' AND id=?",
                            (decision_id,),
                        ).fetchone()
                        if (
                            not source
                            or not aware(source[0]) <= aware(stamp) <= aware(sealed)
                            or outcome
                            not in (
                                "realized",
                                "missed",
                                "unknown",
                                "invalidated",
                                "executed",
                                "deferred",
                                "declined",
                            )
                            or not raw.get("source_reference")
                        ):
                            raise ValueError("unverified or mistimed follow-up")
                        append(
                            db, "follow_up", sha(canonical(raw).encode()), raw, sealed
                        )
                    else:
                        try:
                            seal(db, *args, installed, now(), sector_map, sector_digest)
                        except (ValueError, TypeError, KeyError) as e:
                            if kind not in ("snapshots", "deliveries"):
                                raise
                            row_errors.append(
                                [kind, path.name, type(e).__name__, str(e)[:120]]
                            )
                errors.extend(row_errors)
                if not row_errors:
                    db.execute(
                        "INSERT OR REPLACE INTO files VALUES(?,?)",
                        (str(path), stamps[str(path)]),
                    )
            db.commit()
        except (ValueError, KeyError, OSError, TypeError) as e:
            db.rollback()
            errors.append([kind, path.name, type(e).__name__, str(e)[:160]])
    return errors
