"""Write reproducible behavior checks, using synthetic inputs only."""

import argparse
import json
from pathlib import Path

from .daily import evaluate_day
from .fixtures import CLOSE, DAY, INTRADAY, market, profile, sample_registry


def run():
    outputs = []
    for label, slope, phase, reg, prof in [
        ("rising_market", 1, "close", None, profile()),
        ("falling_market", -1, "close", None, profile()),
        ("flat_market", 0, "close", None, profile()),
        ("no_hedge_authority", -1, "close", None, {}),
        ("complete_native_buy", 1, "intraday", sample_registry(), {}),
        ("complete_native_reduce", 1, "intraday", sample_registry("REDUCE_REVIEW"), {}),
        ("native_no_action", 1, "intraday", sample_registry("NO_ACTION"), {}),
        ("missing_market", None, "close", None, profile()),
        ("expired_native_instruction", 1, "close", sample_registry(), profile()),
    ]:
        at = CLOSE if phase == "close" else INTRADAY
        rows = evaluate_day(
            DAY, at, at, {} if slope is None else market(slope), reg, prof, phase
        )
        for r in rows:
            impl = r["implementation"] or {}
            outputs.append(
                dict(
                    case=label,
                    engine=r["engine"],
                    underlying=r["underlying"],
                    status=r["status"],
                    reason=r["reason"],
                    side=impl.get("side"),
                    target_weight=impl.get("target_weight"),
                    max_quantity=impl.get("max_quantity"),
                    phase=phase,
                    version_id=r["version_id"],
                )
            )
    return dict(
        data_class="synthetic behavior fixtures", observed_returns=0, rows=outputs
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--out", type=Path)
    args = cli.parse_args()
    msg = json.dumps(run(), sort_keys=True, indent=2, allow_nan=False) + "\n"
    if args.out:
        args.out.write_text(msg)
    else:
        print(msg, end="")
