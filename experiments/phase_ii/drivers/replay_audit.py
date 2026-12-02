"""Reconstruct economic-lot metrics; compare two runs without modifying the frozen experiment."""

import argparse
import gzip
import json
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
CANONICAL = HERE.parent / "results"
MIN_LOT_USD = 0.01
LOT_KEY = ["strategy", "symbol", "direction", "entry_date", "exit_date"]
FILL_KEY = ["strategy", "symbol", "side", "date", "signal_date", "reason"]


def lot_tables(root):
    rows = []
    for path in sorted(root.rglob("closed_lots.csv.gz")):
        panel = path.parent.relative_to(root).as_posix()
        accounts = pd.read_csv(
            path.with_name("daily.csv.gz"), usecols=["strategy"]
        ).strategy.unique()
        raw = pd.read_csv(path)
        retained = raw[raw.units * raw.entry_mark >= MIN_LOT_USD]
        for key in sorted(accounts):
            lots = retained[retained.strategy == key]
            pnl = lots.net_pnl
            losers = -pnl[pnl < 0].sum()
            rows.append(
                {
                    "panel": panel,
                    "strategy": key,
                    "closed_lots": len(lots),
                    "win_fraction": (pnl > 0).mean(),
                    "expectancy_usd": pnl.mean(),
                    "avg_holding_days": lots.holding_days.mean(),
                    "profit_factor": pnl[pnl > 0].sum() / losers
                    if losers > 0
                    else np.nan,
                }
            )
    return pd.DataFrame(rows)


def compare_lock(a, b):
    equal = [
        "expanded_band_choices",
        "identities",
        "prior_band_choices",
        "prior_data_end",
    ]
    assert all(a[k] == b[k] for k in equal)
    scale_error = 0.0
    score_error = 0.0
    fit_error = 0.0
    ns = 0
    nc = 0
    for year, groups in a["nested_choices"].items():
        for group, first in groups.items():
            other = b["nested_choices"][year][group]
            assert first["id"] == other["id"]
            ns += 1
            scale_error = max(scale_error, abs(first["scale"] - other["scale"]))
            score_error = max(score_error, abs(first["score"] - other["score"]))
    for key, dimensions in a["reserved_controls"].items():
        for dim, first in dimensions.items():
            other = b["reserved_controls"][key][dim]
            assert (
                first["tenths"] == other["tenths"]
                and first["outside_calibration_range"]
                == other["outside_calibration_range"]
            )
            nc += 1
            fit_error = max(
                fit_error,
                *(abs(first[f] - other[f]) for f in ("candidate_fit", "control_fit")),
            )
    return {
        "identical_nested_ids": ns,
        "identical_control_choices": nc,
        "identical_band_choices": True,
        "identical_input_code_hashes": True,
        "max_scale_difference": scale_error,
        "max_score_difference": score_error,
        "max_control_fit_difference": fit_error,
    }


def csv_or_json(root):
    return {
        p.relative_to(root)
        for p in root.rglob("*")
        if p.is_file() and (p.name.endswith((".csv", ".csv.gz", ".json")))
    }


def contents(path):
    return (
        gzip.decompress(path.read_bytes())
        if path.suffix == ".gz"
        else path.read_bytes()
    )


def audit(reference, replay):
    files = csv_or_json(reference)
    assert files == csv_or_json(replay), "Result inventory mismatch"
    unchanged = []
    changed = []
    physical = 0
    lot_rows = []
    field_max = {}
    raw_lots = [0, 0]
    daily = []
    fills = []
    for rel in sorted(files):
        x, y = reference / rel, replay / rel
        physical += x.read_bytes() == y.read_bytes()
        same = contents(x) == contents(y)
        (unchanged if same else changed).append(str(rel))
        if rel.suffix == ".json":
            if rel.name != "locked.json":
                assert same, rel
            continue
        if same and rel.name not in {
            "daily.csv.gz",
            "closed_lots.csv.gz",
            "executions.csv.gz",
        }:
            continue
        a, b = [pd.read_csv(p) for p in (x, y)]
        if rel.name == "closed_lots.csv.gz":
            raw_lots[0] += len(a)
            raw_lots[1] += len(b)
            joined = a.merge(
                b,
                on=LOT_KEY,
                how="outer",
                indicator=True,
                validate="one_to_one",
                suffixes=("_ref", "_replay"),
            )
            unmatched = joined[joined._merge != "both"]
            common = joined[joined._merge == "both"]
            qualifying_ref = common.units_ref * common.entry_mark_ref >= MIN_LOT_USD
            qualifying_replay = (
                common.units_replay * common.entry_mark_replay >= MIN_LOT_USD
            )
            assert qualifying_ref.equals(qualifying_replay), rel
            record = {
                "file": str(rel),
                "shared_keys": len(common),
                "shared_economic_keys": int(qualifying_ref.sum()),
                "shared_max_abs_net_pnl_difference_usd": float(
                    (common.net_pnl_ref - common.net_pnl_replay).abs().max()
                ),
            }
            for where, suffix in [("left_only", "ref"), ("right_only", "replay")]:
                part = unmatched[unmatched._merge == where]
                entry_notional = part["entry_mark_" + suffix] * part["units_" + suffix]
                assert (entry_notional < MIN_LOT_USD).all(), rel
                record[suffix + "_only"] = len(part)
                for col, vals in [
                    ("entry_notional_usd", entry_notional),
                    ("net_pnl_usd", part["net_pnl_" + suffix]),
                ]:
                    record[suffix + "_max_abs_" + col] = (
                        float(vals.abs().max()) if len(vals) else 0.0
                    )
            lot_rows.append(record)
            continue
        if a.shape != b.shape or list(a) != list(b):
            raise ValueError(f"table schema mismatch {rel}")
        if rel.name == "daily.csv.gz":
            daily.append((a.strategy.nunique(), len(a) - a.strategy.nunique()))
        if rel.name == "executions.csv.gz":
            pd.testing.assert_frame_equal(a[FILL_KEY], b[FILL_KEY])
            fills.append(len(a))
        for c in a:
            if not pd.api.types.is_numeric_dtype(a[c]) or pd.api.types.is_bool_dtype(
                a[c]
            ):
                if not a[c].equals(b[c]):
                    raise ValueError(f"Changed discrete value {rel} {c}")
                continue
            if not a[c].isna().equals(b[c].isna()):
                raise ValueError(f"Changed missing values {rel} {c}")
            delta = (a[c] - b[c]).abs().max()
            if np.isfinite(delta) and delta > field_max.get(c, {}).get(
                "max_absolute_difference", 0.0
            ):
                field_max[c] = {
                    "max_absolute_difference": float(delta),
                    "path": str(rel),
                }
    econ_a, econ_b = lot_tables(reference), lot_tables(replay)
    pd.testing.assert_frame_equal(
        econ_a[["panel", "strategy", "closed_lots"]],
        econ_b[["panel", "strategy", "closed_lots"]],
    )
    econ_errors = {}
    for c in ["win_fraction", "expectancy_usd", "avg_holding_days", "profit_factor"]:
        np.testing.assert_allclose(
            econ_a[c], econ_b[c], rtol=1e-10, atol=1e-8, equal_nan=True
        )
        econ_errors[c] = float((econ_a[c] - econ_b[c]).abs().max())
    lock = compare_lock(
        *[
            json.loads((root / "locked.json").read_text())
            for root in (reference, replay)
        ]
    )
    return {
        "compared_files": len(files),
        "byte_identical_files": physical,
        "equal_uncompressed_files": len(unchanged),
        "changed_uncompressed_files": changed,
        "accounts": sum(v[0] for v in daily),
        "daily_returns": sum(v[1] for v in daily),
        "matched_executions": sum(fills),
        "raw_lots_reference": int(raw_lots[0]),
        "raw_lots_replay": int(raw_lots[1]),
        "economic_lots": int(econ_a.closed_lots.sum()),
        "min_entry_notional_usd": MIN_LOT_USD,
        "economic_lot_stat_max_differences": econ_errors,
        "lot_key_differences": lot_rows,
        "selection": lock,
        "numeric_field_maxima": field_max,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference", type=Path, default=CANONICAL)
    parser.add_argument("--other", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.other:
        result = audit(args.reference, args.other)
        data = json.dumps(result, indent=2, sort_keys=True, allow_nan=False) + "\n"
        if args.output:
            args.output.write_text(data)
        print(
            f"{result['compared_files']} tables/JSON; {result['byte_identical_files']} byte identical. "
            f"{result['matched_executions']} identical fill keys, {result['economic_lots']} matched economic lots."
        )
    else:
        frame = lot_tables(args.reference)
        target = args.output or HERE / "economic_lots.csv"
        frame.to_csv(target, index=False, float_format="%.12g", lineterminator="\n")
        print(
            f"{len(frame)} accounts, {frame.closed_lots.sum()} closed lots of at least ${MIN_LOT_USD:.2f} opening notional."
        )


if __name__ == "__main__":
    main()
