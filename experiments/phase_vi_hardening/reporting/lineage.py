"""Resolve each simulated fill against its own book's sealed order, decision and inventory."""

from collections import defaultdict

from experiments.phase_vi.shadow.common import stamp, digest


def decision_sources(op, packet, book, valuation, position):
    results = []
    for ref in op["sources"]:
        role = ref["role"]
        sha = ref["sha256"]
        ok = False
        if role == "provider_adjusted_closes":
            mark = packet["market"].get(ref["symbol"], {})
            ok = (
                mark.get("sha256") == sha
                and mark.get("windows", {}).get(ref["count"])
                == ref["used_observations_sha256"]
                and stamp(mark["available_at"]) == stamp(ref["available_at"])
            )
        elif role == "portfolio_beta_estimate" and valuation and position:
            beta = valuation["risk"][book]["market_risk"]["beta"]
            ok = digest(
                [book, beta, op["session"], position["positions"]]
            ) == sha and stamp(packet["wall"]) == stamp(ref["available_at"])
        elif ref.get("native_id"):
            source = packet["source_events"].get(ref["native_id"], {})
            ok = (
                source.get("sha256") == sha
                and source.get("origin") == role
                and source.get("source_id") == ref["source_id"]
                and stamp(source["sealed_at"]) == stamp(ref["available_at"])
            )
        results.append(
            dict(
                role=role,
                sha256=sha,
                available_at=ref["available_at"],
                verified=bool(ok),
            )
        )
    return results


def resolve(trail, selected):
    def keyed(kind, field):
        return {(r["body"]["book"], r["body"][field]): r for r in trail[kind]}

    packets = {stamp(r["sealed_at"]): r for r in trail["input"]}
    vals = {r["day"]: r["body"] for r in trail["valuation"]}
    inventory = {(r["body"]["book"], r["day"]): r["body"] for r in trail["position"]}
    orders = {
        (r["body"]["book"], r["body"]["request"]["id"]): r for r in trail["order"]
    }
    assessments = keyed("assessment", "decision_id")
    risk = keyed("risk_decision", "decision_id")
    ops = {r["body"]["version_id"]: r for r in trail["opportunity"]}
    allocations = {r["key"]: r for r in trail["allocation"]}
    comparisons = {r["key"]: r for r in trail["comparison"]}
    positions = {
        (r["body"]["book"], fid, r["body"]["session"]): r["key"]
        for r in trail["position"]
        for fid in r["body"]["simulated_fills"]
    }
    outcomes = defaultdict(list)
    for rec in trail["order_outcome"]:
        body = rec["body"]
        outcomes[(body["book"], body["request"]["id"], rec["day"])].append(
            body["status"]
        )
    out = []
    for event in selected:
        f = event["body"]
        book, oid, did = f["book"], f["order_id"], f["decision_id"]
        key = (book, oid)
        order = orders.get(key)
        req = order["body"]["request"] if order else {}
        problems = []

        def need(cond, tag):
            if not cond:
                problems.append(tag)

        forced = oid.startswith("@risk/")
        need(order is not None, "order_missing")
        need(
            req.get("decision_id") == did
            and req.get("opportunity_id") == f["opportunity_id"],
            "order_decision_mismatch",
        )
        need(
            any(
                leg["symbol"] == f["symbol"] and leg["quantity"] * f["quantity"] > 0
                for leg in req.get("legs", [])
            ),
            "order_leg_mismatch",
        )
        if order:
            need(
                stamp(order["sealed_at"]) <= stamp(event["sealed_at"]),
                "order_seal_after_fill_seal",
            )
            need(
                stamp(req["eligible_at"]) <= stamp(f["at"]) <= stamp(req["expires_at"]),
                "fill_outside_order_window",
            )
        pos = positions.get((book, f["id"], event["day"]))
        need(pos is not None, "owning_position_missing")
        packet = packets.get(stamp(event["sealed_at"]), {}).get("body") or {}
        sym = f["symbol"]
        under = {"TQQQ": "QQQ", "SQQQ": "QQQ", "SH": "SPY"}.get(sym, sym)
        source_quotes = packet.get("market", {})
        ids = {
            s: source_quotes[s]["sha256"] for s in (sym, under) if s in source_quotes
        }
        composite = ids.get(sym) if sym == under else digest(ids)
        quote_ok = (
            packet.get("phase") == "close"
            and set(ids) == {sym, under}
            and composite == f["source"]
            and all(
                stamp(source_quotes[s]["available_at"]) <= stamp(event["sealed_at"])
                for s in ids
            )
            and source_quotes[sym]["mark"] == f["mark"]
            and stamp(source_quotes[sym]["mark_asof"]) == stamp(f["quote_asof"])
        )
        need(quote_ok, "fill_quote_source_mismatch")
        refs = []
        decision_packet = None
        assessment = op = alloc = comparison = None
        if forced:
            origin = risk.get((book, did))
            need(origin is not None, "risk_decision_missing")
            if origin:
                rb = origin["body"]
                need(
                    rb["opportunity_id"] == f["opportunity_id"]
                    and f["symbol"] in rb["symbols"],
                    "risk_scope_mismatch",
                )
                need(
                    stamp(rb["at"]) < stamp(f["at"])
                    and stamp(origin["sealed_at"]) <= stamp(event["sealed_at"]),
                    "risk_clock_mismatch",
                )
            engine = "system_risk"
        else:
            assessment = assessments.get((book, did))
            origin = assessment
            version = req.get("version_id")
            op = ops.get(version)
            alloc = allocations.get(req.get("allocation_id"))
            comparison = (
                comparisons.get(alloc["body"]["comparison_id"]) if alloc else None
            )
            need(
                assessment
                and assessment["key"] == did
                and assessment["body"]["version"] == version
                and assessment["body"]["opportunity_id"] == f["opportunity_id"],
                "assessment_missing_or_mismatch",
            )
            need(
                op
                and op["body"]["opportunity_id"] == f["opportunity_id"]
                and op["body"]["engine"] == req.get("engine"),
                "opportunity_missing_or_mismatch",
            )
            for name, record in (("allocation", alloc), ("comparison", comparison)):
                need(
                    record
                    and (
                        record["body"]["book"],
                        record["body"]["decision_id"],
                        record["body"]["version"],
                        record["body"]["opportunity_id"],
                    )
                    == (book, did, version, f["opportunity_id"]),
                    name + "_missing_or_mismatch",
                )
            for record in (assessment, op, alloc, comparison):
                if record and order:
                    need(
                        stamp(record["sealed_at"]) <= stamp(order["sealed_at"]),
                        "decision_seal_after_order",
                    )
            if op:
                decision_packet = packets.get(stamp(op["sealed_at"]))
                if decision_packet:
                    ref = op["body"]
                    refs = decision_sources(
                        ref,
                        decision_packet["body"],
                        book,
                        vals.get(ref["session"]),
                        inventory.get((book, ref["session"])),
                    )
                    source_id = (ref.get("source_link") or {}).get(
                        "registry_decision_id"
                    )
                    if source_id:
                        need(
                            source_id in decision_packet["body"]["source_events"],
                            "native_registry_decision_missing",
                        )
                need(
                    refs and all(ref["verified"] for ref in refs),
                    "decision_sources_missing_or_mismatch",
                )
            engine = req.get("engine")
        out.append(
            dict(
                day=event["day"],
                book=book,
                fill_id=f["id"],
                fill_event=event["key"],
                order_id=oid,
                order_event=order["key"] if order else None,
                fill_quote_receipts=ids,
                fill_quote_verified=quote_ok,
                decision_packet=decision_packet["key"] if decision_packet else None,
                decision_sources=refs,
                decision_id=did,
                decision_event=origin["key"] if origin else None,
                decision_sealed_at=origin["sealed_at"] if origin else None,
                version_id=req.get("version_id"),
                opportunity_event=op["key"] if op else None,
                opportunity_id=f["opportunity_id"],
                allocation_event=alloc["key"] if alloc else None,
                comparison_event=comparison["key"] if comparison else None,
                position_event=pos,
                source_instruction_id=req.get("instruction_id"),
                source_registry_decision_id=(
                    (op["body"].get("source_link") or {}).get("registry_decision_id")
                    if op
                    else None
                ),
                method="forced_reduction"
                if forced
                else (alloc["body"]["method"] if alloc else None),
                engine=engine,
                symbol=f["symbol"],
                quantity=f["quantity"],
                price=f["price"],
                signed_notional=f["notional"] if f["quantity"] > 0 else -f["notional"],
                fee=f["fee"],
                spread=f["spread_cost"],
                slippage=f["slippage"],
                settlement_date=f["settlement_date"],
                quote_asof=f["quote_asof"],
                marked_at=f["at"],
                fill_sealed_at=event["sealed_at"],
                observed_late=f["late_source"],
                order_outcomes=outcomes[(book, oid, event["day"])],
                resolved=not problems,
                issues=sorted(set(problems)),
            )
        )
    return out
