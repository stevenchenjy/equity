"""Prepare and exercise a dated research candidate, using only temporary runtime copies."""

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
from datetime import date, timedelta
from difflib import unified_diff
from hashlib import sha256
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
CLOCK = Path("experiments/phase_vi/execution/calendar_clock.py")
RUNTIME = [
    CLOCK,
    Path("experiments/phase_vi/execution/simulator.py"),
    Path("experiments/phase_vi/execution/fixtures.py"),
    Path("experiments/phase_vi/execution/config.json"),
    Path("experiments/phase_iv/execution/ledger.py"),
]
BASE_SHA256 = "e33c7f80b359c9d82529596e42091af32894ca3d0dcdc2389cece4a4db37610a"
OLD = "        ) or d == observed\n"
NEW = "        ) or (d == observed and d != date(2028, 11, 10))\n"
GATE = (
    "blocked_pending_2028_dtc_settlement_instructions_and_applicable_occ_confirmation"
)
REVIEW_DATE = "2028-10-02"
DECISION_BY = "2028-11-09T09:30:00-05:00"


def digest(raw):
    return sha256(raw).hexdigest()


def corrected_source(original):
    if digest(original.encode()) != BASE_SHA256 or original.count(OLD) != 1:
        raise ValueError(
            "calendar source differs from reviewed base; review and rebase candidate"
        )
    return original.replace(OLD, NEW)


def candidate_patch():
    baseline = (REPO / CLOCK).read_text()
    proposed = corrected_source(baseline)
    return "".join(
        unified_diff(
            baseline.splitlines(True),
            proposed.splitlines(True),
            "a/" + CLOCK.as_posix(),
            "b/" + CLOCK.as_posix(),
        )
    )


def inventory(clock):
    records = {}
    d = date(2024, 1, 1)
    while d <= date(2028, 12, 31):
        if clock.session(d):
            for asset, option in [("stock", False), ("option", True)]:
                try:
                    value = clock.settlement_date(d, option)
                except ValueError as error:
                    if str(error) != "calendar requires renewed official dates":
                        raise
                    value = None
                records[f"{d.isoformat()}/{asset}"] = value
        d += timedelta(days=1)
    return records


def probe(scratch):
    # The parent launches a new isolated interpreter for each runtime variant.
    sys.path.insert(0, str(scratch))
    from experiments.phase_iv.execution import ledger
    from experiments.phase_vi.execution import (
        calendar_clock as clock,
    )
    from experiments.phase_vi.execution import (
        fixtures,
        simulator,
    )

    for module in (clock, simulator, fixtures, ledger):
        if not Path(module.__file__).resolve().is_relative_to(scratch):
            raise RuntimeError("runtime escaped scratch directory")
    if simulator.settlement_date is not clock.settlement_date:
        raise RuntimeError("simulator does not use the reviewed settlement calendar")

    def at(day):
        return f"2028-11-{day:02d}T16:00:00-05:00"

    def tick(state, day):
        return simulator.advance(
            state,
            at=at(day),
            quotes={symbol: fixtures.q(at(day), 100) for symbol in ("EQ", "ALT")},
            rates={"cash_rate": 0, "debit_spread": 0},
        )

    def queue(state, identifier, symbol, units, day, next_day):
        return simulator.submit(
            state,
            fixtures.order(
                identifier, [(symbol, units)], created=at(day), eligible=at(next_day)
            ),
        )

    state = tick(simulator.initial_state(1100, fractional=False), 7)
    state = tick(queue(state, "open", "EQ", 10, 7, 8), 8)
    state = tick(queue(state, "sale", "EQ", -10, 8, 9), 9)
    sale = next(fill for fill in state["fills"] if fill["order_id"] == "sale")
    queued = queue(state, "reinvest", "ALT", 9, 9, 10)
    # Same previous state and quotes, with and without the previously queued order.
    before_order = simulator.metrics(tick(state, 10))
    friday = tick(queued, 10)
    monday = tick(friday, 13)
    m = simulator.metrics(friday)
    scenario = {
        "initial_capital": 1100,
        "sale_due": sale["settlement_date"],
        "sale_receivable": round(
            next(r["amount"] for r in state["receivables"] if r["origin"] == "sale"), 8
        ),
        "friday_spendable_without_purchase": round(before_order["spendable"], 8),
        "friday_order_status": friday["orders"]["reinvest"]["status"],
        "friday_order_reason": friday["orders"]["reinvest"]["reason"],
        "friday_equity": round(m["nav"], 8),
        "friday_spendable_after_order": round(m["spendable"], 8),
        "friday_positions": {k: v for k, v in friday["positions"].items() if v},
        "friday_fills": [
            {
                "order_id": f["order_id"],
                "quantity": f["quantity"],
                "filled_at_utc": f["at"],
                "settlement_date": f["settlement_date"],
            }
            for f in friday["fills"]
            if f["order_id"] == "reinvest"
        ],
        "monday_unsettled_count": len(monday["receivables"]),
        "monday_settled_cash": round(monday["cash_settled"], 8),
    }
    terms = {"C100": dict(fixtures.spec(100), expiry="2028-11-17")}

    def options_tick(st, day):
        tape = fixtures.chain(at(day))
        return simulator.advance(
            st,
            at=at(day),
            quotes={symbol: tape[symbol] for symbol in ("EQ", "C100")},
            instruments=terms,
        )

    options = options_tick(simulator.initial_state(25000), 8)
    options = options_tick(queue(options, "premium", "C100", 1, 8, 9), 9)
    premium = next(f for f in options["fills"] if f["order_id"] == "premium")
    return {
        "settlements": inventory(clock),
        "cash_account": scenario,
        "option_premium_fill_due": premium["settlement_date"],
    }


def run_probe(source):
    with tempfile.TemporaryDirectory() as folder:
        scratch = Path(folder).resolve()
        for path in RUNTIME:
            dest = scratch / path
            dest.parent.mkdir(parents=True, exist_ok=True)
            if path == CLOCK:
                dest.write_text(source)
            else:
                shutil.copyfile(REPO / path, dest)
        proc = subprocess.run(
            [
                sys.executable,
                "-I",
                str(Path(__file__).resolve()),
                "_probe",
                str(scratch),
            ],
            check=True,
            capture_output=True,
            text=True,
            cwd=scratch,
        )
        return json.loads(proc.stdout)


def audit():
    original = (REPO / CLOCK).read_text()
    proposed = corrected_source(original)
    before, after = run_probe(original), run_probe(proposed)
    left, right = before["settlements"], after["settlements"]
    if left.keys() != right.keys():
        raise ValueError("trading session or product coverage changed")
    return {
        "gate": GATE,
        "review_date": REVIEW_DATE,
        "decision_before_et": DECISION_BY,
        "reviewed_clock_sha256": BASE_SHA256,
        "candidate_clock_sha256": digest(proposed.encode()),
        "candidate_patch_sha256": digest(candidate_patch().encode()),
        "other_runtime_input_sha256": {
            str(p): digest((REPO / p).read_bytes()) for p in RUNTIME if p != CLOCK
        },
        "distinct_trading_dates": len(left) // 2,
        "product_trade_dates_checked": len(left),
        "unresolved_outside_frozen_horizon": sorted(
            k for k in left if left[k] is None and right[k] is None
        ),
        "changed_product_trade_dates": {
            k: {"baseline": left[k], "candidate": right[k]}
            for k in left
            if left[k] != right[k]
        },
        "baseline_scratch_cash_account": before["cash_account"],
        "candidate_scratch_cash_account": after["cash_account"],
        "option_premium_fill_due": {
            "baseline": before["option_premium_fill_due"],
            "candidate": after["option_premium_fill_due"],
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    cmds = parser.add_subparsers(dest="command", required=True)
    cmds.add_parser("audit")
    prep = cmds.add_parser("prepare")
    prep.add_argument(
        "--out", type=Path, required=True, help="new .patch file outside the checkout"
    )
    child = cmds.add_parser("_probe", help=argparse.SUPPRESS)
    child.add_argument("scratch", type=Path)
    args = parser.parse_args()
    if args.command == "_probe":
        print(json.dumps(probe(args.scratch.resolve())))
    elif args.command == "prepare":
        out = args.out.resolve()
        if out.suffix != ".patch" or out.is_relative_to(REPO):
            parser.error("select a new .patch file outside the checkout")
        patch = candidate_patch()
        with out.open("x") as target:
            target.write(patch)
        print(
            json.dumps(
                {"patch": str(out), "sha256": digest(patch.encode()), "gate": GATE}
            )
        )
    else:
        print(json.dumps(audit(), indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
