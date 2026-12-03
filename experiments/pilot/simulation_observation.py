"""On-demand simulation inputs. Broker data are read only; retained numerical prices come from independent public marks."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from hashlib import sha256
import json
from urllib.request import Request, urlopen
from urllib.error import URLError

from experiments.investment_intelligence.instruments import market, market_hours
from experiments.operational_integration.broker.transport import BrokerError, CodexMCP
from experiments.operational_integration.operations import deploy
from experiments.phase_vi.shadow.common import NY, stamp
from . import broker_auth, execution, operations
from .broker import Broker, data
from .simulation import SYMBOLS, num

OPTION_SYMBOLS = ("BRBR", "QQQ")


def public_symbol(term):
    expiry = term["expiry"].replace("-", "")[2:]
    strike = num(term["strike"]) * 1000
    if (
        strike <= 0
        or strike != strike.to_integral_value()
        or term["kind"] not in ("put", "call")
    ):
        raise ValueError("invalid contract identity")
    return f"{term['underlying']}{expiry}{term['kind'][0].upper()}{int(strike):08d}"


def public_price(query):
    symbol, kind = query
    url = (
        "https://query1.finance.yahoo.com/v8/finance/chart/"
        + symbol
        + "?range=5d&interval=5m&includePrePost=false"
    )
    with urlopen(Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=6) as r:
        raw = r.read(1_000_001)
    if len(raw) > 1_000_000:
        raise ValueError("oversized public price source")
    chart = json.loads(raw)["chart"]
    m = chart["result"][0]["meta"]
    now = datetime.now(UTC)
    event = datetime.fromtimestamp(m["regularMarketTime"], UTC)
    if (
        chart.get("error")
        or m["symbol"] != symbol
        or m["instrumentType"] != kind
        or m["currency"] != "USD"
        or m["exchangeTimezoneName"] != "America/New_York"
        or m["dataGranularity"] != "5m"
        or num(m["regularMarketPrice"]) <= 0
        or event > now
    ):
        raise ValueError("unbound public market observation")
    age = (now - event).total_seconds()
    # Thinly traded options can have prior-session prices. Preserve this limitation as evidence.
    if (
        age > 5 * 86400
        or kind != "OPTION"
        and event.astimezone(NY).date() != now.astimezone(NY).date()
    ):
        raise ValueError("independent mark exceeds scenario lookback")
    return {
        "symbol": symbol,
        "price": m["regularMarketPrice"],
        "at": event.isoformat(),
        "received_at": now.isoformat(),
        "age_seconds": round(age, 1),
        "stale_for_execution": True,
        "source": url,
        "public_payload_sha256": sha256(raw).hexdigest(),
    }


def limits(b, sym, px):
    return b._account(
        "acctradinginfo",
        query={
            "code": "US." + sym,
            "order_type": "LIMIT",
            "price": str(px),
            "session": "RTH",
        },
    )


def stock_reads(b, reader):
    out = {}
    snapshots = market.snapshot_batch(reader, SYMBOLS)
    for sym in SYMBOLS:
        row = {}
        out[sym] = row
        try:
            shot = snapshots[sym]
            li = limits(b, sym, shot["raw"]["last_price"])
            cash = num(li["max_cash_buy"])
            row.update(
                some_cash_units=cash > 0,
                whole_share_available=cash >= 1,
                fractional_maximum=cash % 1 != 0,
                incremental_margin_units=num(li["max_cash_and_margin_buy"]) > cash,
                short_units=num(li["max_sell_short"]) > 0,
                limit_checked_at=market.clock(),
            )
        except (broker_auth.Unavailable, KeyError, ValueError) as exc:
            row["capacity_failure"] = type(exc).__name__
        try:
            book = market.book(reader, sym)
            check = market_hours.book_check(book, stamp(book["available_at"]))
            row.update(
                book_status=check["status"],
                venue=check["provider_venue_label"],
                book_at=check["provider_at"],
                book_received_at=check["received_at"],
            )
        except (BrokerError, KeyError, ValueError) as exc:
            row.update(book_status=getattr(exc, "code", type(exc).__name__))
    return out


def option_reads(b, market_data):
    checks = {}
    terms = {}
    for symbol in OPTION_SYMBOLS:
        record = {}
        checks[symbol] = record
        legs = market_data.get("options", {}).get(symbol, {}).get("legs", {})
        terms[symbol] = {}
        for key, l in legs.items():
            if l["underlying"] != symbol or not l["standard"] or l["multiplier"] != 100:
                continue
            term = {
                k: l[k]
                for k in ("kind", "strike", "expiry", "multiplier", "underlying")
            }
            # The listed OCC contract is independently identified again by the public source.
            terms[symbol][key] = term
            record[key + "_greeks_observed"] = all(
                l.get(k) is not None
                for k in ("iv_decimal", "delta", "gamma", "vega", "theta")
            )
            record[key + "_book_at"] = (
                l.get("asof") if l.get("firm_size_source") else None
            )
            record[key + "_snapshot_at"] = l.get("snapshot_asof")
            if key not in ("put", "call"):
                continue
            try:
                maximum = limits(b, l["code"], l["ask"])
                record[key + "_capacity"] = num(maximum["max_cash_buy"]) >= 1
            except (broker_auth.Unavailable, KeyError, ValueError) as exc:
                record[key + "_failure"] = type(exc).__name__
        combo = market_data.get("options", {}).get(symbol, {}).get("combo") or {}
        record["firm_atomic_quote_verified"] = False
        if not {"call", "higher_call"} <= legs.keys():
            record["combo_status"] = "contract pair missing"
            continue
        lo, hi = legs["call"], legs["higher_call"]
        debit = market_hours.net_debit(combo, hi["strike"] - lo["strike"])
        if debit is None:
            record["combo_status"] = "positive matched net indication unavailable"
            continue
        try:
            preview = b._account(
                "combo_trading_info",
                method="POST",
                payload={
                    "multi_leg_info": {
                        "option_strategy": "VerticalSpread",
                        "underlying_symbol": symbol,
                        "leg_infos": [
                            {
                                "leg_code": "US." + l["code"],
                                "leg_side": s,
                                "leg_ratio_qty": "1",
                            }
                            for l, s in ((lo, "BUY"), (hi, "SELL"))
                        ],
                    },
                    "price": str(round(debit, 2)),
                    "qty": "1",
                    "side": "BUY",
                },
            )
            power = num(preview["option_buying_power"])
            needed = num(preview["buying_power_decrease"])
            if needed <= 0:
                raise ValueError("nonpositive debit preview")
            record.update(
                combo_status="estimated capacity sufficient"
                if needed <= power
                else "insufficient option buying power",
                options_power_usd=str(power),
                buying_power_decrease_usd=str(needed),
                combo_estimated_at=market.clock(),
            )
        except (broker_auth.Unavailable, KeyError, ValueError) as exc:
            record["combo_status"] = str(exc)
    return checks, terms


def collect():
    now = datetime.now(UTC)
    if not operations.rth(now):
        raise ValueError(
            "run a new live observation during the regular US session; use --replay for a sealed sample"
        )
    broker = Broker(execution.HOME)
    account = broker.snapshot()
    accs = data(broker._request("accounts/authorized_trd_accs"))["accounts"]
    bound = next(a for a in accs if str(a["account_id"]) == account["account_id"])
    perm = data(broker._request("quote/permissions"))
    quote_rights = {
        i["category"]: i["level"]
        for m in perm["markets"]
        if m["market"] == "US"
        for i in m["items"]
        if i["category"] in {"stock", "option"}
    }
    profile = {
        "account": {
            "type": bound.get("acc_type"),
            "nav": account["nav"],
            "cash_power": account["cash_buying_power"],
            "settled_field": account["reported_settled_cash"] or "unavailable",
            "observed_at": account["as_of"],
            "current_position_symbols": sorted(account["positions"]),
        },
        "us_quote_entitlements": quote_rights,
    }
    with CodexMCP() as conn:
        reader = market.TimedReader(conn)
        _, authorized = market.list_read(reader, "account_authorized_trd_accs", {})
        identifiers = {str(r.get("account_id", r.get("acc_id"))) for r in authorized}
        if identifiers != {account["account_id"]}:
            raise ValueError(
                "account-specific quote diagnostics belong to another grant"
            )
        profile["stocks"] = stock_reads(broker, reader)
        sample = market.collect(conn, OPTION_SYMBOLS)
    profile["market_validation"] = market_hours.validation(
        sample, OPTION_SYMBOLS, sample["completed_at"]
    )
    profile["options"], terms = option_reads(broker, sample)
    options = {s: {} for s in OPTION_SYMBOLS}
    tasks = {s: "ETF" if s not in ("CRM", "BRBR") else "EQUITY" for s in SYMBOLS}
    for group in terms.values():
        for term in group.values():
            tasks[public_symbol(term)] = "OPTION"
    public = {}
    errors = {}
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = {s: pool.submit(public_price, (s, t)) for s, t in tasks.items()}
        for s, f in futures.items():
            try:
                public[s] = f.result()
            except (KeyError, ValueError, URLError, TimeoutError, OSError) as exc:
                errors[s] = type(exc).__name__
    for s, roles in terms.items():
        for key, t in roles.items():
            matched = public.get(public_symbol(t))
            if matched is not None:
                options[s][key] = {
                    **t,
                    "public_price": matched["price"],
                    "public_observation": matched,
                }
    at = datetime.now(UTC)
    packet, issues = operations.latest_research(deploy.HOME, at)
    cases = packet["research"]["opportunities"]
    eligible = [r["symbol"] for r in cases if r["eligible_for_simulated_entry"]]
    decision = {
        "slot": packet["slot"],
        "sealed_at": packet["sealed_at"],
        "cases": len(cases),
        "eligible_entries": eligible,
        "issues": issues,
        "status": "The decision-based simulation held all $290 in cash; no entry qualified."
        if not eligible
        else "Candidates require independent decision and execution checks; these sensitivity cases do not represent fills.",
    }
    return dict(
        schema=2,
        started_at=now.isoformat(),
        completed_at=at.isoformat(),
        hypothetical_cash_usd=290,
        broker=profile,
        decision=decision,
        public_equities={s: public[s] for s in SYMBOLS if s in public},
        public_options=options,
        public_source_errors=errors,
    )
