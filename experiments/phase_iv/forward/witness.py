"""Verify and retain the registered public shadow ledger on this host. No broker interface."""

import argparse
from datetime import datetime, timedelta
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import statistics
import subprocess
import sys

ROOT = Path.home() / "Library/Application Support/EquityNasdaqShadow"
DEST = ROOT.with_name("EquityNasdaqShadowWitness")
RELEASE = "b37d8ec69e13b9a1e26b406c029141d95093c3303eec03d87d9dc5196d88ac2f"
SCRIPT_DIR = ROOT / "releases" / RELEASE / "experiments/phase_iii/forward"
LABEL = "org.equity.research.nasdaq-shadow-v1"
ANCHOR_HASH = "eb1d1943f14deafe886ef54a5ff8b5a265a5fb57d964b0838915abd87201ad39"
SPEC_HASH = "31993efdb1a4a5374bd0032f279222d0af2e2ad4ebdfed0feb0efe200e47b4a2"


def registered(directory):
    """Check the installed package identity before using its replay implementation."""
    spec = (directory / "specification.json").read_bytes()
    if hashlib.sha256(spec).hexdigest() != SPEC_HASH:
        raise ValueError("wrong specification")
    paths = list(json.loads(spec)["source_sha256"]) + [
        "phase_iii/forward/" + n for n in ("specification.json", "shadow.py")
    ]
    digests = {
        name: hashlib.sha256((directory.parents[1] / name).read_bytes()).hexdigest()
        for name in paths
    }
    if (
        hashlib.sha256(json.dumps(digests, sort_keys=True).encode()).hexdigest()
        != RELEASE
    ):
        raise ValueError("wrong collector bundle")
    sys.path.insert(0, str(directory))
    import shadow

    shadow.verify_registration()
    return shadow


def close(actual, expected):
    if not math.isclose(actual, expected, rel_tol=1e-11, abs_tol=1e-7):
        raise ValueError(f"account reconstruction mismatch: {actual} vs {expected}")


def audit(records, sh, now):
    """Rebuild each cash and units account from signed fills, without using the simulator."""
    if not records or records[0]["sha256"] != ANCHOR_HASH:
        raise ValueError("opening receipt missing or changed")
    balances = {k: 100000.0 for k in sh.FUNDS}
    positions = {k: {} for k in sh.FUNDS}
    prev_nav = balances.copy()
    nav_path = {k: [100000.0] for k in sh.FUNDS}
    excess_path = {k: [] for k in sh.FUNDS}
    trading_costs = {k: 0.0 for k in sh.FUNDS}
    turnover = {k: 0.0 for k in sh.FUNDS}
    notional = {k: 0.0 for k in sh.FUNDS}
    fills = {k: 0 for k in sh.FUNDS}
    late = []
    prev = None
    for envelope in records:
        rec = envelope["record"]
        day = sh.date.fromisoformat(rec["session"])
        stamp = datetime.fromisoformat(rec["sealed_utc"])
        if stamp > now or (prev and stamp < datetime.fromisoformat(prev["sealed_utc"])):
            raise ValueError("out-of-order or future seal")
        if not rec["observed_timely"]:
            late.append(str(day))
        for key, acct in rec["accounts"].items():
            before = balances[key]
            elapsed = (day - sh.date.fromisoformat(prev["session"])).days if prev else 0
            interest = (
                max(before, 0.0) * elapsed / 365 * rec["cash_rate"]["annual_rate"]
            )
            close(interest, acct["state"]["cash_interest"])
            balances[key] += interest
            orders = (
                {o["id"]: o for o in prev["accounts"][key]["orders"]} if prev else {}
            )
            if not rec["observed_timely"] and (
                acct["signal"] is not None or acct["orders"]
            ):
                raise ValueError("late record initiated a position")
            traded = fees = 0.0
            for fill in acct["executions"]:
                order = orders.get(fill["order_id"])
                if (
                    not order
                    or order["eligible_close"] != str(day)
                    or order["symbol"] != fill["symbol"]
                ):
                    raise ValueError("unmatched prior-close order")
                sign = 1 if fill["side"] == "buy" else -1
                symbol = fill["symbol"]
                close(fill["mark"], rec["marks"][symbol])
                close(fill["transaction_cost"], fill["units"] * fill["mark"] * 0.00025)
                balances[key] -= (
                    sign * fill["units"] * fill["mark"] + fill["transaction_cost"]
                )
                positions[key][symbol] = (
                    positions[key].get(symbol, 0.0) + sign * fill["units"]
                )
                fills[key] += 1
                traded += fill["units"] * fill["mark"]
                fees += fill["transaction_cost"]
            for symbol, unit in acct["units"].items():
                close(unit, positions[key].get(symbol, 0.0))
            nav = balances[key] + sum(
                q * rec["marks"][s] for s, q in positions[key].items()
            )
            close(balances[key], acct["state"]["cash"])
            close(nav, acct["state"]["equity"])
            close(nav / prev_nav[key] - 1, acct["state"]["daily_return"])
            close(fees, acct["state"]["transaction_cost"])
            close(traded / prev_nav[key], acct["state"]["turnover"])
            notional[key] += traded
            trading_costs[key] += fees
            turnover[key] += traded / prev_nav[key]
            if prev:
                nav_path[key].append(nav)
                excess_path[key].append(
                    nav / prev_nav[key]
                    - 1
                    - rec["cash_rate"]["annual_rate"] * elapsed / 365
                )
            if "checkpoint" in acct:
                c = acct["checkpoint"]
                path = nav_path[key]
                returns = [b / a - 1 for a, b in zip(path, path[1:])]
                high = path[0]
                losses = []
                for level in path:
                    high = max(high, level)
                    losses.append(1 - level / high)
                close(nav / 100000 - 1, c["net_return"])
                close(max(losses), c["drawdown"])
                close(statistics.stdev(returns) * math.sqrt(252), c["vol_ann"])
                close(trading_costs[key], c["execution_cost_usd"])
                close(notional[key], c["traded_notional_usd"])
                close(turnover[key], c["turnover"])
                xs = excess_path[key]
                if statistics.stdev(xs) > 1e-12:
                    close(
                        statistics.mean(xs) / statistics.stdev(xs) * math.sqrt(252),
                        c["sharpe"],
                    )
                elif c["sharpe"] is not None:
                    raise ValueError("nonempty Sharpe on deterministic excess")
                if c["late_session_dates"] != [s for s in late if s != str(sh.ANCHOR)]:
                    raise ValueError("checkpoint late dates disagree")
                if acct["checkpoint"]["fills"] != fills[key]:
                    raise ValueError("checkpoint count mismatch")
            prev_nav[key] = nav
        if "checkpoint" in rec["accounts"]["nasdaq_126"]:
            checkpoint = rec["accounts"]["nasdaq_126"]["checkpoint"]
            for key in sh.SPEC["benchmarks"]:
                close(
                    (prev_nav["nasdaq_126"] - prev_nav[key]) / 100000,
                    checkpoint["excess_total_return"][key],
                )
        prev = rec
    return {
        "account_count": len(balances),
        "sessions_after_anchor": len(records) - 1,
        "fills": fills,
        "late_dates_including_anchor": late,
        "head": records[-1]["sha256"],
    }


def preserve(sh, source, destination, now=None):
    """Append a verified prefix and its source bytes. An older or different source cannot replace it."""
    with (source / "collector.lock").open("rb") as lock:
        fcntl.flock(lock, fcntl.LOCK_SH)
        records = sh.read_chain(source)
        result = audit(records, sh, now if now is not None else sh.wall())
        prior = sorted((destination / "ledger").glob("*.json"))
        if len(prior) > len(records):
            raise ValueError("source ledger is shorter than its independent local copy")
        for env in records:
            rec = env["record"]
            for ref in rec["sources"].values():
                path = Path("sources") / (ref["sha256"] + ".gz")
                sh.atomic(
                    destination / path, (source / path).read_bytes(), immutable=True
                )
            path = Path("ledger") / (rec["session"] + ".json")
            sh.atomic(destination / path, (source / path).read_bytes(), immutable=True)
        # Replay the separately stored bytes before moving its durable head.
        archived = sh.read_chain(destination)
        if archived != records:
            raise ValueError("copied ledger differs")
        sh.pin_head(destination, archived)
    return result


def due_for_takeover(sh, source, gui_present, now):
    paths = sorted((source / "ledger").glob("*.json"))
    pending = sh.schedule()[len(paths) :]
    if not pending:
        return False
    threshold = sh.earliest(pending[0]) + (
        timedelta(minutes=45) if gui_present else timedelta()
    )
    return now >= threshold


def run(mode):
    sh = registered(SCRIPT_DIR)
    source = ROOT / "state"
    DEST.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (DEST / "witness.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        job = subprocess.run(
            ["/bin/launchctl", "print", f"gui/{os.getuid()}/{LABEL}"],
            capture_output=True,
        )
        now = sh.wall()
        # Check custody against independent bytes before permitting catch-up.
        result = preserve(sh, source, DEST)
        takeover = mode == "scheduled" and due_for_takeover(
            sh, source, job.returncode == 0, now
        )
        if takeover:
            sh.collect(source)  # identical bundled collector, state and lock
            result = preserve(sh, source, DEST)
        receipt = dict(
            result,
            checked_utc=sh.wall().isoformat(),
            mode=mode,
            witness_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            gui_job_loaded=job.returncode == 0,
            used_frozen_collector=takeover,
            parent_process=os.getppid(),
        )
        sh.atomic(DEST / ("last_" + mode + ".json"), sh.serialized(receipt))
        return receipt


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["retain", "scheduled"])
    print(json.dumps(run(parser.parse_args().mode), indent=2))
