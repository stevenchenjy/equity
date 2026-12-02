"""Run the Phase VI registered scenarios and an observed ETF path accounting check."""

import argparse
import csv
import gzip
import hashlib
import json
from pathlib import Path

from .comparison import compare_opportunity
from .simulator import CFG, advance, initial_state, submit

HERE = Path(__file__).resolve().parent
EXPERIMENTS = HERE.parents[1]


def write(path, rows):
    with path.open("w", newline="") as f:
        fields = list(dict.fromkeys(k for r in rows for k in r))
        writer = csv.DictWriter(f, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        for r in rows:
            writer.writerow(
                {
                    k: (format(v, ".12g") if isinstance(v, float) else v)
                    for k, v in r.items()
                }
            )


def observed(out):
    path = EXPERIMENTS / "phase_ii/data/prices.csv.gz"
    expected = json.loads(
        (EXPERIMENTS / "phase_iv/execution/results/historical_inputs.json").read_bytes()
    )["phase_ii/data/prices.csv.gz"]
    if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
        raise ValueError("historical product data mismatch")
    with gzip.open(path, "rt") as f:
        rows = [
            r for r in csv.DictReader(f) if "2025-12-31" <= r["date"] <= "2026-11-30"
        ]
    reference = {s: float(rows[0][s]) for s in ("QQQ", "TQQQ", "SQQQ")}
    previous = reference.copy()
    levels = {"TQQQ": 1.0, "SQQQ": 1.0}
    result = []
    for r in rows[1:]:
        actual = {s: float(r[s]) for s in reference}
        move = actual["QQQ"] / previous["QQQ"] - 1
        for s, m in [("TQQQ", 3), ("SQQQ", -3)]:
            levels[s] *= max(0, 1 + m * move)
            result.append(
                dict(
                    date=r["date"],
                    product=s,
                    observed_daily_return=actual[s] / previous[s] - 1,
                    daily_underlying_multiple=m * move,
                    actual_cumulative_return=actual[s] / reference[s] - 1,
                    ideal_daily_reset_return=levels[s] - 1,
                    simple_multiple_of_period_return=m
                    * (actual["QQQ"] / reference["QQQ"] - 1),
                    actual_minus_daily_reset=actual[s] / reference[s] - levels[s],
                    evidence="frozen observed adjusted product marks; ideal reset is theoretical",
                )
            )
        previous = actual
    write(out / "observed_products.csv", result)


def run(out):
    out.mkdir(exist_ok=True, parents=True)
    now = "2026-12-01T16:00:00-05:00"

    def quote(p, delta):
        return dict(
            asof=now,
            mark=p,
            bid=p * 0.9995,
            ask=p * 1.0005,
            depth=100000,
            delta=delta,
            spot=100.0,
            source="synthetic validation book",
            borrow_rate=0.02,
            borrow_available=100000,
        )

    q = {"QQQ": quote(100, 1), "TQQQ": quote(50, 1.5), "SQQQ": quote(50, -1.5)}
    summaries = []
    paths = []
    for direction in ("bullish", "bearish"):
        opp = dict(
            opportunity_id="fixture-" + direction,
            version_id="fixture-v1-" + direction,
            underlying="QQQ",
            status="PROPOSED",
            direction=direction,
            created_at=now,
            holding_period={"expected_sessions": 20},
        )
        for capital in CFG["scenario"]["capital"]:
            for fractional in [False, True]:
                caps = dict(
                    quotes=q,
                    margin=True,
                    borrow_verified=True,
                    fractional=fractional,
                    max_leverage=2,
                )
                for row in compare_opportunity(
                    opp, capital=capital, spot=100.0, capabilities=caps
                ):
                    tag = dict(
                        capital=capital, fractional=fractional, direction=direction
                    )
                    summaries.append(
                        {
                            **tag,
                            **{
                                k: v
                                for k, v in row.items()
                                if k not in ("path_payoffs_usd", "costs_by_path_usd")
                            },
                        }
                    )
                    for key, val in row["path_payoffs_usd"].items():
                        paths.append(
                            dict(
                                **tag,
                                method=row["method"],
                                path=key,
                                status=row["status"],
                                payoff_usd=val,
                                **row.get("costs_by_path_usd", {}).get(key, {}),
                            )
                        )
    write(out / "instrument_comparisons.csv", summaries)
    write(out / "scenario_payoffs.csv", paths)
    observed(out)
    # A reproducible multi-instrument book with an actual short cash obligation,
    # an early assigned option leg and a later cash-settled put payoff.
    from .fixtures import D0, D1, D2, D3, D4, chain, spec, order

    inst = {"C100": spec(100), "C110": spec(110), "P95": spec(95, "put", "cash")}
    state = initial_state(25000, margin=True, max_leverage=2)
    daily = []
    for at, spot, events in (
        (D0, 100, []),
        (D1, 100, []),
        (
            D2,
            120,
            [
                dict(
                    id="explicit-assign",
                    kind="assignment",
                    symbol="C110",
                    quantity=1,
                    known_at=D2,
                    effective_date="2026-12-03",
                )
            ],
        ),
        (
            D3,
            90,
            [
                dict(
                    id="dividend",
                    kind="dividend",
                    symbol="EQ",
                    amount=1,
                    known_at=D1,
                    effective_date="2026-12-04",
                    pay_date="2026-12-07",
                )
            ],
        ),
        (D4, 95, []),
    ):
        state = advance(
            state, at=at, quotes=chain(at, spot), instruments=inst, actions=events
        )
        if at == D0:
            state = submit(
                state,
                order("mixed", [("EQ", 25), ("C100", 1), ("C110", -1), ("P95", 1)]),
            )
        daily.append(
            dict(
                at=at,
                **state["metrics"],
                positions=json.dumps(state["positions"], sort_keys=True),
            )
        )
    write(out / "mixed_book.csv", daily)
    (out / "mixed_book_trace.json").write_text(
        json.dumps(
            dict(orders=state["orders"], fills=state["fills"], events=state["events"]),
            indent=2,
            sort_keys=True,
        )
        + "\n"
    )
    (out / "manifest.json").write_text(
        json.dumps(
            dict(
                classification="retrospective observed ETF verification and synthetic deterministic comparisons",
                registry_sha256=hashlib.sha256(
                    (HERE / "config.json").read_bytes()
                ).hexdigest(),
                inputs={
                    "phase_ii/data/prices.csv.gz": hashlib.sha256(
                        (EXPERIMENTS / "phase_ii/data/prices.csv.gz").read_bytes()
                    ).hexdigest()
                },
                outputs={
                    p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                    for p in sorted(out.glob("*"))
                    if p.name != "manifest.json"
                },
            ),
            indent=2,
            sort_keys=True,
        )
        + "\n"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, default=HERE / "results")
    run(parser.parse_args().out)
