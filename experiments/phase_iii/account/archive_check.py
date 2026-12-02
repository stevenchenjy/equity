"""Count real local evidence and replay timestamped research cohorts without identifying holdings."""

import argparse
import csv
import hashlib
import json
from collections import Counter
from pathlib import Path

import pandas as pd
from reconstruct import private_output


def canonical_sha256(value):
    encoded = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode()
    return hashlib.sha256(encoded).hexdigest()


def research_archive(runtime):
    ledger = runtime / "08_reviews/momentum_experiment.local/ledger.jsonl"
    records = [json.loads(z) for z in ledger.open()]
    previous = ""
    observed = {}
    keys = set()
    outcomes = []
    count = Counter()
    for r in records:
        if (
            r["previous_hash"] != previous
            or canonical_sha256({k: v for k, v in r.items() if k != "record_hash"})
            != r["record_hash"]
        ):
            raise ValueError("broken research ledger chain")
        previous = r["record_hash"]
        if r["recorded_at"][:10] > "2026-11-30":
            continue
        key = (r["kind"], r["observation_id"])
        if key in keys:
            raise ValueError("duplicate event")
        keys.add(key)
        count[r["kind"]] += 1
        if r["kind"] == "observation":
            observed[r["observation_id"]] = r
            continue
        signal = observed[r["observation_id"]]
        if r["status"] != "matured_price_path_study":
            count["excluded_correction"] += 1
            continue
        if r["entry_session"] < signal["earliest_modeled_entry_session"]:
            raise ValueError("outcome predates the earliest allowed entry")
        for name, m in r["models"].items():
            row = {"model": name, "status": m["status"], "net_return_25bp": None}
            if m["status"] == "modeled":
                check = m["exit"] * (1 - 0.0025) / (m["entry"] * (1 + 0.0025)) - 1
                recorded = m["net_return_pct_by_one_way_bps"]["25"] / 100
                if abs(check - recorded) > 1e-8:
                    raise ValueError("modeled return disagrees with published fills")
                row["net_return_25bp"] = recorded
            outcomes.append(row)
    a = pd.DataFrame(outcomes)
    result = a.groupby(["model", "status"], as_index=False).agg(
        count=("status", "size"), mean_net_return_25bp=("net_return_25bp", "mean")
    )
    return result, dict(count)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--runtime", type=Path, required=True)
    ap.add_argument("--private-output", type=Path, required=True)
    args = ap.parse_args()
    dst = private_output(args.private_output)
    root = args.runtime
    table, counts = research_archive(root)
    table.to_csv(dst / "shadow_cohorts.csv", index=False)
    for alias, p in [
        ("manual_order_states", "06_execution_records/manual_executions.local.csv"),
        ("delivery_attempts", "07_automation/email_delivery/daily_delivery_ledger.csv"),
    ]:
        with (root / p).open() as f:
            a = list(csv.DictReader(f))
            counts[alias] = len(a)
            if alias == "manual_order_states":
                counts["manual_status_counts"] = dict(
                    Counter(i["order_status"] for i in a)
                )
            else:
                counts["delivery_status_counts"] = dict(Counter(i["status"] for i in a))
    counts["canonical_performance_observations"] = sum(
        1
        for _ in (
            root / "05_risk_and_positions/performance_observations.local.jsonl"
        ).open()
    )
    (dst / "archive_counts.json").write_text(
        json.dumps(counts, indent=2, sort_keys=True) + "\n"
    )
    print(table.to_string(index=False))
    print(
        "Research ledger observations, outcomes, and counts written to private evidence."
    )


if __name__ == "__main__":
    main()
