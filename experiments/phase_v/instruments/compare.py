"""Reprice implementation choices versus the same invested cash alternative."""

import argparse
import csv
from pathlib import Path

HERE = Path(__file__).resolve().parent
PRIOR = HERE.parents[1] / "phase_iv/execution/results"


def read(name):
    with (PRIOR / name).open() as f:
        return list(csv.DictReader(f))


def write(path, rows):
    with path.open("w", newline="") as f:
        out = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator="\n")
        out.writeheader()
        out.writerows(rows)


def compare(out):
    out.mkdir(exist_ok=True, parents=True)
    delta = read("scenarios.csv")
    cash = {
        (r["capital"], r["path"]): float(r["terminal_return"])
        for r in delta
        if r["method"] == "cash"
    }
    rows = []
    by_case = {}
    for r in delta + read("loss_matched.csv"):
        baseline = cash[r["capital"], r["path"]]
        excess = float(r["terminal_return"]) - baseline
        row = dict(**r, cash_return=baseline, excess_over_cash=excess)
        rows.append(row)
        by_case.setdefault((r["capital"], r["method"], r["basis"]), {})[r["path"]] = row
    summary = []
    for (capital, method, basis), paths in by_case.items():
        up, down = (
            paths.get(k, {}).get("excess_over_cash") for k in ("up20", "down20")
        )
        paired = up is not None and down is not None

        def expectation(prob):
            return up * prob + down * (1 - prob) if paired else None

        p = -down / (up - down) if paired and up != down else None
        flat = paths["flat"]
        stress = min(paths.values(), key=lambda x: float(x["terminal_return"]))
        filled = flat["entry_status"] == "filled"
        close = (
            filled
            and basis == "delta"
            and abs(float(flat["entry_delta_error"])) <= 0.10
        )
        summary.append(
            dict(
                capital=capital,
                method=method,
                basis=basis,
                flat_entry_status=flat["entry_status"],
                opening_cash_committed=flat["entry_cash_committed"],
                initial_margin=flat["entry_initial_margin"],
                contracts=flat["entry_option_contracts"],
                entry_delta=flat["entry_net_delta"],
                within_delta_tolerance=close if basis == "delta" else "",
                cash_return=flat["cash_return"],
                flat_excess=flat["excess_over_cash"],
                up_excess=up,
                down_excess=down,
                expected_excess_p_up_25=expectation(0.25),
                expected_excess_p_up_50=expectation(0.5),
                expected_excess_p_up_75=expectation(0.75),
                breakeven_p_up=p if p is not None and 0 <= p <= 1 else "",
                slope="unpaired"
                if not paired
                else "positive"
                if up > down
                else "negative"
                if up < down
                else "flat",
                worst_tested_path=stress["path"],
                worst_tested_return=stress["terminal_return"],
            )
        )
    write(out / "path_comparisons.csv", rows)
    write(out / "cash_hurdles.csv", summary)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=HERE / "results")
    compare(ap.parse_args().out)
