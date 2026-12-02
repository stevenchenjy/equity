"""Replay public engineering evidence. This program has no credentials or transport."""

import argparse
import csv
import hashlib
import json
from pathlib import Path

from .lifecycle import exercise
from .matched import EXP, RECEIPT, compare

HERE = Path(__file__).resolve().parent
RISK = EXP / "phase_vi/risk"


def inherited_risk():
    receipt = json.loads((RISK / "replay.json").read_text())
    protocol_bytes = (RISK / "protocol.json").read_bytes()
    if hashlib.sha256(protocol_bytes).hexdigest() != receipt["profile_protocol_sha256"]:
        raise ValueError("changed risk protocol")

    def table(name):
        path = RISK / "results" / name
        if hashlib.sha256(path.read_bytes()).hexdigest() != receipt["sha256"][name]:
            raise ValueError("changed previous result: " + name)
        with path.open() as f:
            return list(csv.DictReader(f))

    summaries = table("profile_replay.csv")
    tails = {
        (r["profile"], r["policy"]): r for r in table("conditional_impairment.csv")
    }
    profiles = []
    for profile in json.loads(protocol_bytes)["profiles"]:
        for policy in ("fixed", "adaptive"):
            name = profile["id"]
            data = next(
                r for r in summaries if r["profile"] == name and r["policy"] == policy
            )
            tail = tails[name, policy]
            profiles.append(
                {
                    "profile": name,
                    "policy": policy,
                    "leverage": profile["effective_leverage"],
                    "threshold": profile["drawdown_threshold"],
                    "sessions": int(data["sessions"]),
                    "compound_growth": float(data["total_return"]),
                    "cagr": float(data["cagr"]),
                    "max_drawdown": float(data["max_drawdown"]),
                    "historical_es95": float(data["cvar"]),
                    "breached": float(data["max_drawdown"])
                    > profile["drawdown_threshold"],
                    "resampled_probability_crossing": float(
                        tail["probability_threshold_drawdown"]
                    ),
                    "threshold_as_a_guarantee": "failed"
                    if float(data["max_drawdown"]) > profile["drawdown_threshold"]
                    else "untested",
                }
            )
    book = table("stress_book.csv")
    cases = []
    for name in (
        "margin_gap",
        "margin_gap_thin_exit",
        "standalone_short_squeeze",
        "house_margin_increase",
    ):
        stages = [r for r in book if r["scenario"] == name]
        cases.append(
            {
                "scenario": name,
                "shock_return": float(stages[1]["return_from_funded_open"]),
                "final_return": float(stages[-1]["return_from_funded_open"]),
                "final_nav": float(stages[-1]["nav"]),
                "call_at_shock": stages[1]["margin_call"] == "True",
                "margin_call_outstanding": stages[-1]["margin_call"] == "True",
                "insolvent": stages[-1]["insolvent"] == "True",
            }
        )
    return {
        "frozen_profile_sha256": receipt["profile_protocol_sha256"],
        "profiles": profiles,
        "stress": cases,
        "early_assignment": [
            r for r in table("stress_events.csv") if r["event"] == "contract_assignment"
        ],
        "historical_pricing_source_sha256": RECEIPT,
        "actual_account_profile_approval": "undecided",
    }


def stable(x):
    if isinstance(x, float):
        return round(x, 8)
    if isinstance(x, dict):
        return {k: stable(v) for k, v in x.items()}
    if isinstance(x, (tuple, list)):
        return [stable(v) for v in x]
    return x


def artifacts():
    return {
        "matched.json": compare(),
        "lifecycle.json": {
            "retained_native": exercise(),
            "invalidated_native": exercise(True),
        },
        "risk.json": inherited_risk(),
    }


def replay(folder, check=False):
    if not check:
        folder.mkdir(parents=True, exist_ok=True)
    for name, data in artifacts().items():
        raw = (
            json.dumps(stable(data), allow_nan=False, indent=2, sort_keys=True) + "\n"
        ).encode()
        path = folder / name
        if check:
            if path.read_bytes() != raw:
                raise ValueError("deterministic evidence mismatch: " + name)
        else:
            path.write_bytes(raw)
    return 3


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=HERE / "results")
    parser.add_argument(
        "--check",
        action="store_true",
        help="compare existing public results byte for byte",
    )
    args = parser.parse_args()
    print(replay(args.out, args.check), "reproducible public artifacts")
