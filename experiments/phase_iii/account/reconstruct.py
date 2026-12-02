"""Read-only, offline account reconstruction. Financial details are written only to a private directory."""

import argparse
import csv
import hashlib
import io
import json
import math
import os
import sys
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
P2 = ROOT / "experiments/phase_ii"
sys.path.insert(0, str(ROOT / "09_scripts"))
from equity_research.chase_statement import activity_register

D = Decimal
ZERO = D(0)


def number(s):
    return D(str(s).replace(",", "").replace("$", ""))


def read(p):
    return json.loads(p.read_bytes())


def checked(root, ref):
    p = root / ref["path"]
    if hashlib.sha256(p.read_bytes()).hexdigest() != ref["sha256"]:
        raise ValueError("private broker source hash mismatch")
    return p


def activity(day, kind, symbol, qty, amount):
    kind = kind.upper()
    sweep = symbol == "QACDS"
    move = ZERO if kind in ("DBS", "WDL", "REINVEST") and sweep else number(amount)
    if kind in ("DBS", "WDL") and not sweep:
        raise ValueError("unclassified cash transfer")
    if kind not in {
        "DBS",
        "WDL",
        "REINVEST",
        "BUY",
        "SELL",
        "BNK",
        "INTEREST",
        "DIVIDEND",
    }:
        raise ValueError("unclassified statement activity")
    units = number(qty) if kind in ("BUY", "SELL", "REINVEST") and not sweep else ZERO
    if (kind == "BUY" and (units <= 0 or move > 0)) or (
        kind == "SELL" and (units >= 0 or move < 0)
    ):
        raise ValueError("unexpected signed trade")
    return {
        "date": day,
        "kind": kind,
        "symbol": symbol,
        "units": units,
        "cash": move,
        "external": move if kind == "BNK" else ZERO,
    }


def snapshot(stamp, nav, cash, positions, keys):
    ticker, units, mark, basis = keys
    quantity = {p[ticker]: number(p[units]) for p in positions}
    mv = {p[ticker]: number(p[mark]) for p in positions}
    cost = {p[ticker]: number(p[basis]) for p in positions}
    nav, cash = number(nav), number(cash)
    error = nav - cash - sum(mv.values(), ZERO)
    if abs(error) > D("0.02"):
        raise ValueError("broker NAV does not reconcile")
    return {
        "stamp": stamp,
        "nav": nav,
        "cash": cash,
        "positions": quantity,
        "values": mv,
        "basis": cost,
        "nav_error": error,
    }


def load_windows(runtime, workspace):
    register = runtime / "06_execution_records"
    windows = read(register / "dashboard_feedback.local/chase_statements.json")[
        "windows"
    ]
    source_bytes = activity_register(runtime, windows)
    if isinstance(source_bytes, tuple):
        source_bytes = source_bytes[0]
    if isinstance(source_bytes, str):
        source_bytes = source_bytes.encode()
    if source_bytes != (register / "chase_transactions.local.csv").read_bytes():
        raise ValueError(
            "derived activity register differs from retained statement union"
        )
    pre = read(
        runtime
        / "08_reviews/owner_requested.local/premarket-actions-20261109/broker-observation.local.json"
    )
    late = [
        snapshot(
            pre["positions_and_balances_asof_et"],
            pre["balances"]["account_value"],
            pre["balances"]["cash_and_sweep"],
            pre["positions"],
            ("ticker", "shares", "displayed_market_value", "displayed_cost"),
        )
    ]
    for w in windows:
        checked(runtime, w["activity"])
        data = read(checked(runtime, w["observation"]))["accounts"]["chase"]
        bal = data["balances_usd"]
        late.append(
            snapshot(
                w["account_as_of"],
                bal["account_value"],
                bal["cash_and_sweep_funds"],
                data["positions"],
                ("ticker", "quantity_shares", "market_value_usd", "cost_usd"),
            )
        )
    late_events = [
        activity(
            r["trade_date_et"],
            r["transaction_type"],
            r["security_or_broker_code"],
            r["quantity_displayed"],
            r["amount_usd_displayed"],
        )
        for r in csv.DictReader(io.StringIO(source_bytes.decode()))
    ]
    early = workspace / "chase-refresh-2026-09-24"
    early_events = [
        activity(
            r["trade_date"], r["activity"], r["ticker"], r["quantity"], r["net_amount"]
        )
        for r in csv.DictReader(
            (early / "transactions-last-30-days-after-xbi-sale.csv").open()
        )
    ]
    prior = []
    for path in [
        early / "account-snapshot.json",
        early / "account-snapshot-after-xbi-sale-1514.json",
        workspace / "chase-review-2026-09-24-evening/account-snapshot.json",
    ]:
        o = read(path)
        prior.append(
            snapshot(
                o["holdings_as_of"],
                o.get("account_value", o.get("account_value_at_holdings_timestamp")),
                o["cash_and_sweep_net"],
                o["holdings"],
                ("ticker", "shares", "market_value", "aggregate_cost"),
            )
        )
    return [("september", prior, early_events), ("october_november", late, late_events)]


def marked_panel(runtime, private_dir):
    p = runtime / "03_source_data/equity_research/market_close_history.local.csv"
    a = pd.read_csv(p, dtype={"ticker": str}).pivot(
        index="market_session", columns="ticker", values="close"
    )
    # bars are trade-date, as-traded prices. Analytic bars in this same source have a separate split-adjusted basis.
    pairs = {}
    base = runtime / "03_source_data/equity_research"
    for path in [
        *sorted(
            (base / "market_coverage_recompositions.local").glob(
                "*/tactical_price_history.local.json"
            )
        ),
        base / "tactical_price_history.local.json",
    ]:
        if not path.exists():
            continue
        for ticker, record in read(path).get("tickers", {}).items():
            for b in record.get("bars", []):
                pairs[(b["session_date"], ticker)] = float(b["close"])
    more = pd.Series(pairs).unstack() if pairs else pd.DataFrame()
    marks = a.combine_first(more)
    supplement = private_dir / "public_closes.csv"
    if supplement.exists():
        cert = read(private_dir / "public_quotes_receipt.json")
        if hashlib.sha256(supplement.read_bytes()).hexdigest() != cert["csv_sha256"]:
            raise ValueError("public mark cache mismatch")
        s = pd.read_csv(supplement).pivot(
            index="date", columns="symbol", values="as_traded_close"
        )
        marks = marks.combine_first(s)
    return marks


def xirr(flows):
    """Unique root for an opening investment, nonnegative contributions, and a terminal redemption."""
    if len(flows) < 2 or any(value > 0 for _, value in flows[:-1]) or flows[-1][1] <= 0:
        return math.nan
    start = pd.Timestamp(flows[0][0])
    times = [(pd.Timestamp(d) - start).days / 365 for d, _ in flows]

    def value(rate):
        return sum(
            float(v) * math.exp(-math.log1p(rate) * t)
            for (_, v), t in zip(flows, times)
        )

    lo, hi = -0.999999999, 1.0
    while value(hi) > 0 and hi < 1e12:
        hi = 2 * hi + 1
    if value(lo) * value(hi) > 0:
        return math.nan
    for _ in range(160):
        mid = (lo + hi) / 2
        if value(mid) > 0:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def reconstruct(label, obs, events, calendar, marks):
    anchor = obs[-1]
    start = min(e["date"] for e in events)
    end = anchor["stamp"][:10]
    days = calendar[(calendar >= start) & (calendar <= end)]
    drift = defaultdict(list)
    for e in events:
        drift[e["date"]].append(e)
    pos = Counter(anchor["positions"])
    cash = anchor["cash"]
    records = []
    guesses = {}
    missing = set()
    holding_ledger = []
    for day in reversed(days):
        active = {s: u for s, u in pos.items() if u}
        if any(q < 0 for q in active.values()):
            raise ValueError("position reconstruction went negative")
        absent = [
            s
            for s in active
            if day not in marks.index or s not in marks or pd.isna(marks.loc[day, s])
        ]
        missing.update(absent)
        mv = (
            math.nan
            if absent
            else sum(float(q) * marks.loc[day, s] for s, q in active.items())
        )
        equity = float(cash) + mv
        for symbol, quantity in active.items():
            mark = math.nan if symbol in absent else marks.loc[day, symbol]
            value = float(quantity) * mark
            holding_ledger.append(
                {
                    "window": label,
                    "date": day,
                    "symbol": symbol,
                    "shares": float(quantity),
                    "public_close": mark,
                    "market_value": value,
                    "weight": value / equity if equity > 0 else math.nan,
                }
            )
        ev = drift[day]
        records.append(
            {
                "window": label,
                "date": day,
                "marked_nav": equity,
                "cash": float(cash),
                "held_names": len(active),
                "external_flow": float(sum((e["external"] for e in ev), ZERO)),
                "num_missing_marks": len(absent),
                "gross_exposure": mv / equity if equity > 0 else math.nan,
            }
        )
        guesses[day] = (active, cash)
        for e in ev:
            cash -= e["cash"]
            pos[e["symbol"]] -= e["units"]
    a = pd.DataFrame(records[::-1]).set_index("date")
    a["marked_pnl"] = a.marked_nav.diff() - a.external_flow
    # Exact TWR requires external-flow valuations. No such assumption on deposit dates.
    a["flow_free_return"] = (a.marked_nav / a.marked_nav.shift() - 1).where(
        a.external_flow.eq(0)
    )
    # No historic cost lots assumed. A completed flat-to-flat round trip needs none.
    flat_groups = []
    held = Counter(pos)
    net = Counter()
    track = {s: q == 0 for s, q in held.items()}
    for day in days:
        for s in sorted({e["symbol"] for e in drift[day] if e["units"]}):
            changes = [e for e in drift[day] if e["symbol"] == s and e["units"]]
            if not held[s]:
                track[s] = True
                net[s] = ZERO
            held[s] += sum((e["units"] for e in changes), ZERO)
            net[s] += sum((e["cash"] for e in changes), ZERO)
            if held[s] == 0 and track.get(s):
                flat_groups.append(
                    {
                        "window": label,
                        "symbol": s,
                        "exit_date": day,
                        "net_trade_pnl": float(net[s]),
                    }
                )
                track[s] = False
    observations = []
    intervals = []
    for k, o in enumerate(obs):
        # Weekend screenshot marks refer to the previous exchange session.
        stamp = o["stamp"]
        day = calendar[calendar <= stamp[:10]][-1]
        afterclose = pd.Timestamp(stamp).hour >= 16
        shares, cash = guesses[day]
        valid_eod = afterclose
        quantity_match = shares == o["positions"]
        cash_diff = cash - o["cash"]
        if valid_eod and (not quantity_match or abs(cash_diff) > D("0.02")):
            raise ValueError(f"cash or shares disagree at {day}")
        observations.append(
            {
                "window": label,
                "observed_at": stamp,
                "mark_session": day,
                "nav": float(o["nav"]),
                "holdings_value": float(sum(o["values"].values())),
                "cash": float(o["cash"]),
                "unrealized_pnl": float(
                    sum(o["values"].values()) - sum(o["basis"].values())
                ),
                "gross_exposure": float(sum(o["values"].values()) / o["nav"]),
                "nav_identity_diff": float(o["nav_error"]),
                "is_after_close": afterclose,
                "shares_match_daily_close": quantity_match,
                "cash_diff_vs_daily_close": float(cash_diff),
                "public_close_nav_minus_observed": a.loc[day, "marked_nav"]
                - float(o["nav"]),
            }
        )
        if k and obs[k - 1]["stamp"] < stamp:
            old = obs[k - 1]
            prev = calendar[calendar <= old["stamp"][:10]][-1]
            flows = [
                (e["date"], e["external"])
                for e in events
                if prev < e["date"] <= day and e["external"]
            ]
            if day == prev and any(e["external"] for e in events if e["date"] == day):
                continue
            pnl = o["nav"] - old["nav"] - sum((v for _, v in flows), ZERO)
            old_unr = sum(old["values"].values()) - sum(old["basis"].values())
            new_unr = sum(o["values"].values()) - sum(o["basis"].values())
            r = float(pnl / old["nav"]) if not flows else math.nan
            money = r
            if flows:
                investor = (
                    [(prev, -old["nav"])]
                    + [(day, -amount) for day, amount in flows]
                    + [(day, o["nav"])]
                )
                rate = xirr(investor)
                money = (
                    (1 + rate) ** ((pd.Timestamp(day) - pd.Timestamp(prev)).days / 365)
                    - 1
                    if math.isfinite(rate)
                    else math.nan
                )
            intervals.append(
                {
                    "window": label,
                    "from_observed": old["stamp"],
                    "to_observed": stamp,
                    "start_session": prev,
                    "end_session": day,
                    "external_flow": float(sum((v for _, v in flows), ZERO)),
                    "flow_events": len(flows),
                    "observed_pnl": float(pnl),
                    "actual_holding_period_twr": r,
                    "actual_mwr_period": money,
                    "benchmark_close_alignment": (
                        pd.Timestamp(old["stamp"]).hour >= 16
                        and pd.Timestamp(stamp).hour >= 16
                    ),
                    "same_session_intraday": (day == prev),
                    "change_broker_unrealized": float(new_unr - old_unr),
                    "residual_realized_income_basis_effects": float(
                        pnl - (new_unr - old_unr)
                    ),
                }
            )
    return a, observations, intervals, flat_groups, holding_ledger


def private_output(path):
    path = path.expanduser().resolve()
    if path.is_relative_to(ROOT) or (path / ".git").exists():
        raise ValueError("use a private output directory outside this worktree")
    for parent in [path, *path.parents]:
        if (parent / ".git").exists():
            raise ValueError("private outputs cannot be written inside a Git checkout")
    os.umask(0o077)
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.stat().st_mode & 0o077:
        raise ValueError("private output directory must have mode 0700")
    return path


def fetch_quotes(groups, dest):
    """Supplement public raw closes from individual public symbol charts; save only in a private directory."""
    from datetime import UTC, datetime

    from curl_cffi import requests

    directory = dest / "public_raw"
    directory.mkdir(exist_ok=True)
    names = sorted(
        {e["symbol"] for _, _, events in groups for e in events if e["units"]}
        | {
            s
            for _, observations, _ in groups
            for o in observations
            for s in o["positions"]
        }
    )
    rows = []
    receipts = []
    for s in names:
        url = f"https://query1.finance.yahoo.com/v8/finance/chart/{s}"
        params = {
            "period1": "1788134400",
            "period2": "1796169600",
            "interval": "1d",
            "events": "split,div",
        }
        target = directory / (s + ".json")
        if not target.exists():
            reply = requests.get(url, params=params, impersonate="chrome", timeout=35)
            reply.raise_for_status()
            target.write_bytes(reply.content)
        raw = read(target)["chart"]["result"][0]
        if raw["meta"]["symbol"] != s:
            raise ValueError("public ticker mismatch")
        to_day = lambda t: datetime.fromtimestamp(t, UTC).date().isoformat()
        splits = [
            (to_day(z["date"]), z["numerator"] / z["denominator"])
            for z in raw.get("events", {}).get("splits", {}).values()
        ]
        for date, c in zip(raw["timestamp"], raw["indicators"]["quote"][0]["close"]):
            day = to_day(date)
            if c is not None:
                c *= math.prod(ratio for ex, ratio in splits if ex > day)
                rows.append({"date": day, "symbol": s, "as_traded_close": c})
        receipts.append(
            {
                "symbol": s,
                "url": url,
                "params": params,
                "sha256": hashlib.sha256(target.read_bytes()).hexdigest(),
                "split_events": splits,
            }
        )
    p = dest / "public_closes.csv"
    pd.DataFrame(rows).to_csv(p, index=False)
    (dest / "public_quotes_receipt.json").write_text(
        json.dumps(
            {
                "sources": receipts,
                "csv_sha256": hashlib.sha256(p.read_bytes()).hexdigest(),
            },
            indent=2,
        )
    )


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--runtime", type=Path, required=True)
    ap.add_argument("--workspace", type=Path, required=True)
    ap.add_argument("--private-output", type=Path, required=True)
    ap.add_argument("--fetch-public-closes", action="store_true")
    ap.add_argument(
        "--pin-private-inputs",
        action="store_true",
        help="Create a content-checked, private offline evidence snapshot",
    )
    args = ap.parse_args()
    dst = private_output(args.private_output)
    if args.pin_private_inputs:
        from evidence import pin

        pin(args.runtime, args.workspace, dst / "evidence")
        args.runtime = dst / "evidence/runtime"
        args.workspace = dst / "evidence/workspace"
    if (args.runtime.parent / "sha256.json").is_file():
        from evidence import verify

        verify(args.runtime.parent)
    groups = load_windows(args.runtime, args.workspace)
    if args.fetch_public_closes:
        fetch_quotes(groups, dst)
    marks = marked_panel(args.runtime, dst)
    p = pd.read_csv(P2 / "data/prices.csv.gz").set_index("date")
    calendar = p.index
    daily = []
    snaps = []
    observed = []
    lots = []
    periods = []
    holdings = []
    for key, obs, ev in groups:
        a, o, h, f, positions = reconstruct(key, obs, ev, calendar, marks)
        a["spy_total_return"] = p.SPY.pct_change().loc[a.index]
        a["active_flow_free_return"] = a.flow_free_return - a.spy_total_return
        daily.append(a.reset_index())
        snaps += o
        observed += h
        lots += f
        holdings += positions
        for x in h:
            x["spy_close_to_close"] = (
                math.nan
                if not x["benchmark_close_alignment"]
                else p.at[x["end_session"], "SPY"] / p.at[x["start_session"], "SPY"] - 1
            )
            x["active_vs_spy"] = (
                x["actual_holding_period_twr"] - x["spy_close_to_close"]
            )
        if a.marked_nav.notna().all():
            flows = (
                [(a.index[0], -a.marked_nav.iloc[0])]
                + [(d, -v) for d, v in a.external_flow.iloc[1:].items() if v]
                + [(a.index[-1], a.marked_nav.iloc[-1])]
            )
            rate = xirr(flows)
            n = (pd.Timestamp(a.index[-1]) - pd.Timestamp(a.index[0])).days
            quote = (1 + rate) ** (n / 365) - 1 if math.isfinite(rate) else None
            periods.append(
                {
                    "window": key,
                    "first_date": a.index[0],
                    "last_date": a.index[-1],
                    "num_sessions": len(a),
                    "public_marked_xirr_annual": rate,
                    "public_marked_mwr_period": quote,
                    "external_flows": len(flows) - 2,
                    "marked_pnl": a.marked_pnl.sum(),
                    "benchmark_total": p.at[a.index[-1], "SPY"]
                    / p.at[a.index[0], "SPY"]
                    - 1,
                }
            )
    for name, table in [
        ("daily", pd.concat(daily)),
        ("holdings", pd.DataFrame(holdings)),
        ("snapshots", pd.DataFrame(snaps)),
        ("observed_intervals", pd.DataFrame(observed)),
        ("realized_round_trips", pd.DataFrame(lots)),
        ("marked_windows", pd.DataFrame(periods)),
    ]:
        table.to_csv(dst / (name + ".csv"), index=False)
    print(
        f"Reconstructed {sum(len(x) for x in daily)} candidate daily marks, {sum(x.marked_nav.notna().sum() for x in daily)} complete; {len(snaps)} broker observations, {len(observed)} broker intervals and {len(lots)} closed flat-to-flat segments. Private files written."
    )


if __name__ == "__main__":
    main()
