"""Read owner-authorized domestic brokerage evidence and immutable comparison reports."""

from hashlib import sha256
import json
from pathlib import Path
from experiments.phase_vi_hardening.reporting import custody
from experiments.phase_vi.execution.calendar_clock import NY, settlement_date
from .ledger import account, clock, household, number, symbol, transfers

SUPPORT = Path.home() / "Library/Application Support"
RUNTIME = Path.home() / "LocalRuntime/equity"
ROUTES = (
    "ordinary_shares",
    "margin_shares",
    "leveraged_etf",
    "inverse_etf",
    "direct_short",
    "long_options",
    "defined_risk_spread",
    "protective_put",
)


def load(p, private=False):
    b = custody.read(p, private=private)
    return json.loads(b), sha256(b).hexdigest()


def existing(root, patterns):
    for pat in patterns:
        for p in root.glob(pat):
            if (
                p.is_relative_to(root)
                and not p.is_symlink()
                and p.is_file()
                and p.resolve() == p
            ):
                yield p


def last_report(at, support):
    candidates = []
    for root, patterns in [
        (
            support / "EquityIntegrationAccount",
            [
                "*/coverage-integration.json",
                "scheduled/*/*/coverage-integration.json",
                "installed-method-check/scheduled/*/*/coverage-integration.json",
            ],
        ),
        (
            support / "EquityBrokerResearch",
            ["scheduled/nav/*/reports/scheduled/*/*/coverage-integration.json"],
        ),
    ]:
        for p in existing(root, patterns):
            info, _ = load(p, True)
            t = clock(info["observed_at"])
            if t <= at:
                candidates.append((t, p.parent))
    if not candidates:
        return None, None, {}
    # Identical observation clocks use the lexicographic path as a deterministic tie-breaker.
    t, dest = max(candidates)
    manifest, _ = load(dest / "report-manifest.json", True)
    docs = {}
    for name in (
        "coverage-integration.json",
        "observations.json",
        "broker-comparison.json",
        "broker-source.json",
        "broker-derived-marks.json",
    ):
        obj, h = load(dest / name, True)
        if manifest.get(name) != h:
            raise ValueError(
                "private report member differs from its immutable manifest"
            )
        docs[name] = obj
    if (
        docs["broker-derived-marks.json"]["accounts_sha256"]
        != manifest["broker-source.json"]
        or docs["broker-comparison.json"]["source_sha256"]
        != manifest["broker-source.json"]
    ):
        raise ValueError("private account comparison has mismatched inputs")
    return t, manifest, docs


def chase_raw(at, runtime, docs, manifest):
    latest = None
    if docs:
        seen = [
            r
            for r in docs["observations.json"]
            if r["account"] == "primary" and clock(r["at"]) <= at
        ]
        if seen:
            r = max(seen, key=lambda x: clock(x["at"]))
            latest = dict(
                as_of=r["at"],
                cash=number(r["cash"]),
                nav=number(r["nav"]),
                complete_positions=r.get("positions") is not None,
                holdings=[
                    dict(
                        symbol=symbol(v["symbol"]),
                        units=number(v["units"]),
                        market_value=number(v["value"]),
                        account="chase",
                        instrument_class="listed_security",
                    )
                    for v in r.get("positions", [])
                ],
                source={
                    "kind": "verified_local_account_report",
                    "sha256": manifest["observations.json"],
                },
                source_clocks={"positions": r["at"]},
            )
    pointer = runtime / "05_risk_and_positions/household_planning.local.json"
    if pointer.is_file():
        ref, _ = load(pointer)
        relative = Path(ref["broker_observation_path"])
        path = runtime / relative
        if relative.is_absolute() or not path.resolve().is_relative_to(
            runtime.resolve()
        ):
            raise ValueError("unexpected local evidence path")
        evidence, h = load(path)
        if h != ref["broker_observation_sha256"]:
            raise ValueError("Chase evidence digest differs from registered source")
        r = evidence["accounts"].get("chase")
        if (
            r
            and clock(ref["observed_at"]) <= at
            and clock(evidence["recorded_at_et"]) <= at
        ):
            source = r["source"]
            when = source["positions_and_balances_reported_asof_et"]
            buying_at = source.get("available_to_trade_capture_et")
            if (
                r.get("currency") == "USD"
                and clock(when) <= at
                and (not latest or clock(when) >= clock(latest["as_of"]))
            ):
                b = r["balances_usd"]
                recon = r["read_only_reconciliation"]
                latest = dict(
                    as_of=when,
                    nav=number(b["account_value"]),
                    cash=number(b["cash_and_sweep_funds"]),
                    buying_power=number(b.get("cash_available_to_trade"))
                    if buying_at and clock(buying_at) <= at
                    else None,
                    complete_positions=recon.get(
                        "reconciles_to_displayed_account_value"
                    )
                    is True,
                    holdings=[
                        dict(
                            symbol=symbol(v["ticker"]),
                            units=number(v["quantity_shares"]),
                            market_value=number(v["market_value_usd"]),
                            account="chase",
                            instrument_class="listed_security",
                        )
                        for v in r["positions"]
                    ],
                    source={
                        "kind": "hash_verified_owner_broker_observation",
                        "sha256": h,
                    },
                    source_clocks={
                        "positions": when,
                        "buying_power": buying_at
                        if buying_at and clock(buying_at) <= at
                        else None,
                        "recorded": evidence["recorded_at_et"],
                    },
                )
                order = recon.get("order_observation") or {}
                if order.get("observed_at_et") and clock(order["observed_at_et"]) <= at:
                    latest["last_observed_order"] = {
                        k: order.get(k)
                        for k in (
                            "ticker",
                            "side",
                            "status",
                            "observed_at_et",
                            "earmarked_for_existing_order",
                        )
                    }
    if latest:
        latest.update(
            valuation_cutoff_verified=True,
            eligibility={
                k: "observed_holding_only"
                if k == "ordinary_shares" and latest["holdings"]
                else "unverified"
                for k in ROUTES
            },
            constraints=[
                "Current open orders, settled funds, withdrawals, recent transfers and product-specific permissions require same-cutoff evidence.",
                "An available-to-trade screen can include funds whose settlement has yet to be confirmed.",
            ],
            settlement_status="unverified",
            open_orders_status="dated_order_observation_only"
            if latest.get("last_observed_order")
            else "unverified",
        )
    return latest


def moomoo_sources(at, support, docs, manifest):
    candidates = []

    def consider(x, h, kind):
        if (
            x.get("source") != "authenticated_mcp"
            or x.get("history_market") != "US"
            or x.get("schema_version") != 1
            or len(x.get("accounts", [])) != 1
        ):
            return
        a = x["accounts"][0]
        if "rows" not in a.get("funds", {}) or "rows" not in a.get("positions", {}):
            return
        times = [
            clock(x["recorded_at"]),
            clock(a["funds"]["received_at"]),
            clock(a["positions"]["received_at"]),
        ]
        latest = max(times)
        # History/action records may be retrieved later than the funds/positions calls.
        if latest > at:
            return
        if any(
            clock(t) > at
            for sect in a.get("history", {}).values()
            for pg in sect
            for t in (
                [pg["received_at"]]
                if isinstance(pg.get("received_at"), str)
                else pg.get("received_at", [])
            )
        ):
            return
        candidates.append((latest, kind, h, x))

    if docs:
        consider(
            docs["broker-source.json"],
            manifest["broker-source.json"],
            "verified_reconciliation",
        )
    root = support / "EquityBrokerResearch"
    for p in existing(
        root,
        [
            "accounts.json",
            "scheduled/captures/*/*/accounts.json",
            "scheduled/nav/*/attempts/*/accounts.json",
            "scheduled/anchors/*/*.json",
        ],
    ):
        x, h = load(p, True)
        consider(x, h, "authenticated_private_extract")
    if not candidates:
        return None, [], None
    _, kind, h, src = max(candidates, key=lambda t: t[:3])
    a = src["accounts"][0]
    f = a["funds"]["rows"]
    if f.get("currency") != "USD":
        return None, [], None
    holdings = []
    for p in a["positions"]["rows"]:
        sign = {"LONG": 1, "SHORT": -1}.get(p.get("position_side"))
        if sign is None or p.get("currency") != "USD":
            raise ValueError("unsupported Moomoo position currency or side")
        holdings.append(
            dict(
                symbol=symbol(p["code"]),
                units=sign * abs(float(p["qty"])),
                market_value=sign * abs(float(p["market_val"])),
                account="moomoo",
                instrument_class=p.get("security_type"),
                sellable_units=number(p.get("can_sell_qty")),
            )
        )
    dates = {
        "funds": a["funds"]["received_at"],
        "positions": a["positions"]["received_at"],
        "history_requested": src["recorded_at"],
    }
    when = max((a["funds"]["received_at"], a["positions"]["received_at"]), key=clock)
    legs = []
    for pg in a.get("history", {}).get("account_cash_logs", []):
        for row in pg.get("rows", []):
            if "Transfer" in str(row.get("transaction_name", "")):
                legs.append(
                    dict(
                        broker="moomoo",
                        known_at=when,
                        posted_at=None,
                        kind="bank_funding_or_withdrawal",
                        counterparty_scope="unknown",
                        displayed_date=row.get("created_time"),
                    )
                )
    projected = []
    sec_types = {
        p["code"]: str(p.get("security_type", "")) for p in a["positions"]["rows"]
    }
    orders = {
        r.get("order_id"): r
        for pg in a["history"].get("account_orders_history", [])
        for r in pg.get("rows", [])
    }
    for page in a["history"].get("account_fills_history", []):
        for fill in page.get("rows", []):
            trade = clock(fill["event_at_utc"])
            typ = str(
                orders.get(fill["order_id"], {}).get("security_type")
                or sec_types.get(fill["code"], "")
            ).upper()
            if trade > at or typ not in {
                "STOCK",
                "ETF",
                "EQUITY",
                "SECURITY_TYPE_STOCK",
                "SECURITY_TYPE_ETF",
            }:
                continue
            scheduled = settlement_date(trade.astimezone(NY).date())
            if scheduled >= str(at.astimezone(NY).date()):
                projected.append(
                    {
                        "symbol": symbol(fill["code"]),
                        "side": fill["trd_side"],
                        "trade_at": fill["event_at_utc"],
                        "modeled_settlement_date": scheduled,
                        "broker_settlement_confirmed": False,
                    }
                )
    out = dict(
        as_of=when,
        nav=number(f.get("total_assets")),
        cash=number(f.get("cash")),
        holdings=holdings,
        complete_positions=True,
        buying_power=number(f.get("power")),
        available_funds=number(f.get("available_funds")),
        settled_cash=number(f.get("settled_cash")),
        withdrawable_us_cash=number(f.get("us_avl_withdrawal_cash")),
        frozen_cash=number(f.get("frozen_cash")),
        dated_settlement_estimates=projected,
        market_permission_codes=a["account"].get("enable_market"),
        account_type_reported=a["account"].get("acc_type"),
        pending_assets=number(f.get("pending_asset")),
        valuation_cutoff_verified=False,
        source={
            "kind": kind,
            "sha256": h,
            "scope": "One authorized USD account, US order and fill history.",
        },
        source_clocks=dates,
        eligibility={
            k: "historical_ownership_or_fill_only"
            if k == "ordinary_shares" and holdings
            else "unverified"
            for k in ROUTES
        },
        settlement_status="verified"
        if f.get("settled_cash") is not None
        else "broker_did_not_identify_settled_cash",
        open_orders_status="order_history_only",
        constraints=[
            "The read-only connection supplies current funds separately from signed positions.",
            "Order history, account buying power and market-data entitlement do not establish product permission, short borrow, executable depth or unencumbered settled cash.",
        ],
    )
    return out, legs, src


def transfer_evidence(support, at):
    root = support / "EquityInvestmentIntelligence"
    docs = []
    for f in existing(root, ["transfer-evidence/*.json"]):
        data, h = load(f, True)
        if (
            data.get("schema") != "owner_verified_bilateral_transfer_register_v1"
            or clock(data["known_at"]) > at
        ):
            continue
        if f.stem != h:
            raise ValueError(
                "bilateral transfer register filename requires its SHA-256"
            )
        receipt = data.get("evidence_sha256", [])
        if (
            not isinstance(receipt, list)
            or len({d for d in receipt if isinstance(d, str)}) < 2
            or not all(
                isinstance(d, str)
                and len(d) == 64
                and all(c in "0123456789abcdef" for c in d)
                for d in receipt
            )
        ):
            raise ValueError("bilateral transfer source receipts required")
        if clock(data["through"]) > clock(data["known_at"]):
            raise ValueError("transfer inventory coverage ends after its receipt")
        custody.private_directory(root, root / "transfer-evidence" / "sources")
        for d in receipt:
            e = custody.read(root / "transfer-evidence" / "sources" / d, private=True)
            if sha256(e).hexdigest() != d:
                raise ValueError("transfer register source receipt mismatch")
        docs.append((clock(data["known_at"]), h, data))
    return max(docs, key=lambda x: x[:2])[2] if docs else {}


CHASE_GAPS = [
    "A current Chase positions, cash, available-to-trade, settled/withdrawable cash and open-orders snapshot with the broker clock.",
    "Complete Chase activity and closing balances for September 24–October 19 and after November 23, including fees, unsettled transactions and corporate actions.",
    "For each brokerage transfer, the originating debit and receiving credit, with dates, amounts, stable references and any outstanding status. Supply Chase and Moomoo statements on the same cutoff for statement-level household returns.",
]


def build(as_of, *, support=SUPPORT, runtime=RUNTIME):
    at = clock(as_of)
    errors = {}
    try:
        t, manifest, docs = last_report(at, support)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        t, manifest, docs = None, None, {}
        errors["verified_historical_report"] = type(exc).__name__
    try:
        a = account("chase", chase_raw(at, runtime, docs, manifest), at)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        a = account("chase", None, at)
        errors["chase_capture"] = type(exc).__name__
    try:
        moo, legs, _ = moomoo_sources(at, support, docs, manifest)
        b = account("moomoo", moo, at)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        b = account("moomoo", None, at)
        legs = []
        errors["moomoo_capture"] = type(exc).__name__
    funding = docs.get("broker-comparison.json", {}).get("cash_postings", [])
    if not legs:
        legs = [
            dict(
                broker="moomoo",
                kind="unpaired_bank_funding",
                counterparty_scope="unknown",
                posted_at=None,
                known_at=t.isoformat(),
            )
            for p in funding
            if p["kind"] == "funding"
        ]
    try:
        proof = transfer_evidence(support, at)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        proof = {}
        errors["transfer_register"] = type(exc).__name__
    tx = transfers(legs + proof.get("legs", []), at)
    coverage = bool(
        proof.get("complete") is True
        and set(proof.get("brokers", [])) == {"chase", "moomoo"}
        and (
            not tx["unmatched_source_events"]
            or proof.get("unlinked_bank_postings_reconciled") is True
        )
        and a["as_of"]
        and b["as_of"]
        and clock(proof["through"]) >= max(clock(a["as_of"]), clock(b["as_of"]))
    )
    tx["coverage"] = "verified_to_observed_cutoffs" if coverage else "partial"
    accts = {"chase": a, "moomoo": b}
    if (not coverage and tx["unmatched_source_events"]) or any(
        r["status"] != "matched_internal" for r in tx["records"]
    ):
        for acc in accts.values():
            acc["deployable_cash"] = None
            acc["constraints"].append(
                "Ambiguous cross-broker postings prevent a verified deployable cash budget."
            )
    combined = household(accts, tx, coverage)
    comp = docs.get("broker-comparison.json", {})
    daily = [
        r
        for r in comp.get("household_daily", [])
        if r.get("clock_supported") and clock(r["close"]) <= at
    ]
    last = daily[-1] if daily else {}
    periods = comp.get("household_periods", [])
    historical_mark = {
        k: last.get(k)
        for k in (
            "close",
            "cash_basis_nav",
            "gross_accrual_nav",
            "gross_exposure",
            "net_exposure",
        )
    }
    historical_mark["gross_marked_positions_usd"] = (
        last["gross_exposure"] * last["gross_accrual_nav"]
        if last.get("gross_exposure") is not None
        and last.get("gross_accrual_nav") is not None
        else None
    )
    return dict(
        as_of=at.isoformat(),
        accounts=accts,
        household=combined,
        transfers=tx,
        last_common_mark=historical_mark,
        performance={
            "as_of": t.isoformat() if t else None,
            "status": "reconstructed_flow_free_windows" if periods else "unavailable",
            "household_windows": periods,
            "moomoo_windows": comp.get("moomoo_periods", []),
            "source_sha256": (manifest or {}).get("broker-comparison.json"),
            "coverage": "Mixed-basis aligned closes under source cash/transfer uncertainty. Reported windows end when coverage breaks. No daily statement series is implied.",
        },
        source_errors=errors,
        missing_chase_records=[
            g
            for g, missing in zip(
                CHASE_GAPS,
                [
                    a.get("deployable_cash") is None or a["status"] != "fresh",
                    bool(
                        docs.get("coverage-integration.json", {})
                        .get("local_measurement", {})
                        .get("unverified_flow_intervals", 1)
                    ),
                    not coverage or combined["status"] != "reconciled",
                ],
                strict=True,
            )
            if missing
        ],
        private=True,
    )
