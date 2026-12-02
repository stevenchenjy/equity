"""Translate reviewed capital instructions while preserving every auxiliary disposition."""

import math
import re
from datetime import datetime, time, timedelta

from .schema import (
    NY,
    SPEC,
    close_at,
    digest,
    number,
    opportunity,
    session,
    source,
    source_hash,
    timestamp,
)

BUY = {"ACTIONABLE_BUY", "ACTIONABLE_ADD"}
SELL = {"REDUCE_REVIEW", "EXIT_REVIEW"}


def native_fields(event):
    f = event.get("fields") or {}
    raw = event.get("raw") or {}
    preferred = f.get("holding_period") or (raw.get("position_purpose") or {}).get(
        "strategy_horizon"
    )
    return dict(
        holding={
            "expected_sessions": None,
            "source_horizon": preferred,
            "checkpoints": SPEC["B"]["checkpoints"],
            "expires_at": None,
        },
        thesis=f.get("thesis") or raw.get("thesis_summary"),
        scenarios=f.get("return_scenarios"),
        downside=f.get("downside"),
        uncertainty=f.get("uncertainty"),
        catalysts=f.get("catalysts"),
        invalidation=f.get("invalidation"),
        portfolio={
            "source_correlation": f.get("portfolio_correlation"),
            "sector": f.get("sector_etf"),
            "known_concentration": None,
            "scope": "requires shadow holdings",
        },
        instruments=f.get("instruments")
        if isinstance(f.get("instruments"), list)
        else [],
        missing=list(f.get("missing_fields") or []),
    )


def auxiliary_status(action):
    s = str(action or "").upper()
    if "REJECT" in s or "DECLIN" in s:
        return "REJECTED"
    if any(
        k in s for k in ["BLOCK", "WAIT", "DEFER", "UNRESOLVED", "MISSING", "PENDING"]
    ):
        return "DEFERRED"
    return "NO_ACTION"


def digest_event(e):
    return source(
        e["origin"],
        e["sha256"],
        e["sealed_at"],
        native_id=e["id"],
        source_id=e["source_id"],
        originated_at=e["source_time"],
    )


def source_rows(registry, cutoff):
    end = timestamp(cutoff)
    inception = (
        timestamp(registry["registered_at"]) if registry.get("registered_at") else None
    )
    if timestamp(registry["cutoff"]) > end:
        raise ValueError("Registry snapshot includes future information")
    rows = []
    for e in registry["events"]:
        actual, seal = timestamp(e["source_time"]), timestamp(e["sealed_at"])
        if not actual <= seal <= end:
            raise ValueError("Invalid opportunity source or capture clock")
        if not source_hash(e["sha256"]) or not source_hash(e["id"]):
            raise ValueError("Invalid registry identifier")
        if inception and (actual <= inception or seal <= inception):
            continue
        rows.append(e)
    return rows


def price_only_trigger(text, side):
    """Only the explicit crossing of an original absolute limit is simulated."""
    text = " ".join(text.strip().lower().split())
    if (
        side == "buy"
        and text
        == "only while quote is at or below the limit and all dated core conditions hold."
    ):
        return True
    pattern = (
        r"(?:buy(?: limit)? (?:at or below|at/below)|sell(?: limit)? (?:at or above|at/above)) "
        r"(?:the (?:original )?limit|\$?[0-9]+(?:\.[0-9]+)?)(?:; verify current quote and available shares before submission)?[.]?"
    )
    return text.startswith(side) and re.fullmatch(pattern, text) is not None


def active_records(day, cutoff, created, phase, registry):
    def make(status, reason, **args):
        return opportunity(
            "B",
            day,
            cutoff,
            created,
            phase,
            status,
            args.pop("underlying", None),
            reason,
            **args,
        )

    if not registry or registry.get("status") != "ok":
        return [
            make(
                "DEFERRED",
                (registry or {}).get("reason", "registry_unavailable"),
                missing=["verified Phase V registry"],
            )
        ]
    events = source_rows(registry, cutoff)
    gens = [e for e in events if e["origin"] == "capital_generation"]
    latest = None
    if gens:
        # Same sealed economic generation can be repackaged in several manifests.
        latest_time = max(timestamp(g["source_time"]) for g in gens)
        at = [g for g in gens if timestamp(g["source_time"]) == latest_time]
        if len({g["source_id"] for g in at}) == 1:
            latest = max(at, key=lambda g: timestamp(g["sealed_at"]))
    selected = set()
    results = []
    if latest:
        selected = {
            e["id"]
            for e in events
            if e["origin"] == "capital_opportunity"
            and e["raw"].get("member_sha256") == latest["source_id"]
            and e["source_id"].startswith(latest["source_id"] + "/")
        }
    if not selected:
        results.append(
            make(
                "DEFERRED",
                "missing_or_ambiguous_canonical_generation"
                if gens
                else "no_new_canonical_generation",
                missing=["complete canonical generation and row"],
                sources=[digest_event(latest)] if latest else [],
            )
        )
    for e in events:
        raw = e["raw"]
        action = e["action"]
        origin = e["origin"]
        if origin == "capital_generation":
            continue
        data = native_fields(e)
        sources = [digest_event(e)]
        info = dict(
            origin=origin,
            registry_decision_id=e["id"],
            native_source_id=e["source_id"],
            capture_cohort=e["capture_cohort"],
            canonical_current=e["id"] in selected,
            auxiliary_only=e["id"] not in selected,
        )
        observed = {
            "raw_action": action,
            "reasons": raw.get("reasons"),
            "blockers": raw.get("blockers"),
            "strategy_source": {
                k: v
                for k, v in (raw.get("strategy_source") or {}).items()
                if k in {"strategy_id", "version", "adapter"}
            },
        }
        common = dict(
            key=["phase_v", e["id"]],
            underlying=e.get("ticker"),
            source_action=action,
            source_link=info,
            observed=observed,
            sources=sources,
            **data,
        )
        if e["id"] not in selected:
            results.append(
                make(
                    auxiliary_status(action),
                    "superseded_capital_row"
                    if origin == "capital_opportunity"
                    else "auxiliary_source_only",
                    **common,
                )
            )
            continue
        sources.append(digest_event(latest))
        if action not in BUY | SELL:
            results.append(
                make(
                    auxiliary_status(action), "preserve_canonical_disposition", **common
                )
            )
            continue
        if (
            latest["capture_cohort"] != "timely"
            or e["capture_cohort"] != "timely"
            or timestamp(cutoff) - timestamp(e["source_time"])
            > timedelta(hours=SPEC["B"]["max_age_hours"])
        ):
            results.append(make("DEFERRED", "stale_or_late_capital_decision", **common))
            continue
        draft = raw.get("order_draft")
        if (
            not isinstance(draft, dict)
            or raw.get("blockers")
            or not raw.get("thesis_summary")
            or not raw.get("key_evidence")
            or not observed["strategy_source"].get("strategy_id")
            or not number(observed["strategy_source"].get("version"))
            or observed["strategy_source"]["version"] <= 0
        ):
            results.append(
                make("DEFERRED", "missing_original_draft_evidence_or_blocker", **common)
            )
            continue
        if (
            not e.get("ticker")
            or raw.get("ticker") != e["ticker"]
            or raw.get("decision") != action
        ):
            results.append(
                make("DEFERRED", "mismatched_original_security_or_action", **common)
            )
            continue
        side = "buy" if action in BUY else "sell"
        side_valid = side == str(draft.get("side", "")).lower()
        kind = draft.get("entry_order_type")
        price = draft.get("entry_limit" if side == "buy" else "exit_price")
        qty = raw.get("shares")
        try:
            price = float(price)
            window = draft["entry_window"]
            begin = timestamp(window["starts_at"])
            end = timestamp(window["ends_at"])
        except (ValueError, TypeError, KeyError):
            results.append(
                make("DEFERRED", "missing_original_price_or_time_window", **common)
            )
            continue
        window_day = begin.astimezone(NY).date()
        if (
            not session(window_day)
            or begin < datetime.combine(window_day, time(9, 30), NY)
            or end > close_at(window_day)
            or not side_valid
            or kind not in {"LIMIT", "MARKETABLE_LIMIT"}
            or draft.get("time_in_force") != "DAY"
            or not number(qty)
            or qty <= 0
            or qty != int(qty)
            or not math.isfinite(price)
            or price <= 0
            or not begin < end
            or begin.astimezone(NY).date() != end.astimezone(NY).date()
            or (
                window.get("session")
                and window["session"] != begin.astimezone(NY).date().isoformat()
            )
        ):
            results.append(
                make(
                    "DEFERRED",
                    "unsupported_conditional_order_or_invalid_original_terms",
                    **common,
                )
            )
            continue
        if timestamp(created) >= end:
            results.append(make("NO_ACTION", "original_day_draft_expired", **common))
            continue
        if not draft.get("invalidation_rule") or not draft.get("trigger_rule"):
            results.append(
                make("DEFERRED", "missing_native_trigger_or_invalidation", **common)
            )
            continue
        if not isinstance(draft["trigger_rule"], str) or not price_only_trigger(
            draft["trigger_rule"], side
        ):
            results.append(
                make("DEFERRED", "unmodeled_native_instruction_condition", **common)
            )
            continue
        if not draft.get("cancel_conditions"):
            results.append(
                make("DEFERRED", "missing_native_cancellation_conditions", **common)
            )
            continue
        # Original policy may add a binding household condition beyond a price crossing.
        if (
            draft.get("household_marginal_call")
            or draft.get("household_capital_call")
            or draft.get("household_condition")
        ):
            results.append(
                make(
                    "DEFERRED",
                    "household_condition_requires_independent_verification",
                    **common,
                )
            )
            continue
        impl = dict(
            symbol=e["ticker"],
            side=side,
            target_weight=None,
            max_quantity=int(qty),
            limit_price=price,
            order_type="limit",
            original_order_type=kind,
            time_in_force="DAY",
            starts_at=window["starts_at"],
            expires_at=window["ends_at"],
            instruction_id=digest(
                [
                    e["ticker"],
                    action,
                    int(qty),
                    kind,
                    price,
                    window["starts_at"],
                    window["ends_at"],
                    draft.get("trigger_rule"),
                    draft.get("invalidation_rule"),
                ]
            ),
            trigger_rule=draft["trigger_rule"],
            cancel_conditions=draft["cancel_conditions"],
            sizing_basis="original_units_cap_and_independent_shadow_cash_or_owned_units",
        )
        common.update(
            direction="bullish" if side == "buy" else "reduce_long",
            implementation=impl,
            holding={
                "expected_sessions": None,
                "source_horizon": (raw.get("position_purpose") or {}).get(
                    "strategy_horizon"
                )
                or (e.get("fields") or {}).get("holding_period"),
                "time_exit_session": (raw.get("position_purpose") or {}).get(
                    "time_exit_session"
                ),
                "checkpoints": SPEC["B"]["checkpoints"],
                "expires_at": window["ends_at"],
            },
            invalidation=draft["invalidation_rule"],
            liquidity=[
                "Original limit, native trigger and cancellations remain binding.",
                "Skip changed facts, unverified constraints, missing fresh execution marks or insufficient shadow cash/shares.",
                "Actual source-specific human, real-time and broker checks remain outside this shadow approximation.",
            ],
            instruments=["ordinary_share_or_unlevered_etf", "no_trade"],
        )
        results.append(
            make(
                "PROPOSED", "conditional_existing_equity_shadow_approximation", **common
            )
        )
    return results
