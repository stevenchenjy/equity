"""Verify retained market observations and reproduce the historical research in an isolated directory."""

import argparse, hashlib, json, os, subprocess, sys, tempfile
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from common import ARCHIVE, CACHE, OUT, HERE, write_json

HISTORICAL = """coverage.csv shortlists.csv.gz cohort.csv features.csv.gz features_enriched.csv.gz signals.csv.gz intraday.csv.gz intraday_coverage.json public_filings.csv.gz filing_scope.json listing_turnover.csv sector_context.csv.gz universe_totals.json annual_models.json replayed_model.json forecasts.csv.gz calibration.csv calibration_quartiles.csv leaderboard.csv trade_attribution.csv.gz annual.csv family_inference.csv joint_daily_inference.csv joint_intraday_inference.csv exceptional_days.csv exclusions.csv unpriced_signals.json instrument_routes.csv allocation_profiles.csv allocation_tickets.csv capital_model_cells.json capital_adaptive.csv conditional_results.csv relative_volume_full_exclusions.csv pnl_attribution.csv""".split()


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def inputs():
    return {
        str(p.relative_to(CACHE)): sha(p)
        for d in ("1d", "5m", "sec", "seed_inputs")
        for p in sorted((CACHE / d).glob("*"))
        if p.is_file()
    }


def replay():
    with tempfile.TemporaryDirectory(prefix="wide-offline-") as tmp:
        base = Path(tmp)
        root = base / ".research-data-private"
        root.mkdir()
        for name in ("active-stocks-20261203", "phase-v-hybrid-20261202"):
            (root / name).symlink_to(CACHE.parent / name, target_is_directory=True)
        raw = root / CACHE.name
        raw.mkdir()
        for d in ("1d", "5m", "sec", "symbols.git", "seed_inputs"):
            (raw / d).symlink_to(CACHE / d, target_is_directory=True)
        env = {
            **os.environ,
            "EQUITY_RESEARCH_ARCHIVE": str(base),
            "EQUITY_WIDE_OFFLINE": "1",
            "OPENBLAS_NUM_THREADS": "1",
        }

        def run(script):
            args = (
                ["-m", "experiments.market_wide.catalysts"]
                if script == "catalysts"
                else [str(HERE / (script + ".py"))]
            )
            subprocess.run(
                [sys.executable, *args], cwd=HERE.parents[1], env=env, check=True
            )

        run("history")
        with ThreadPoolExecutor(3) as pool:
            futures = [
                pool.submit(run, name)
                for name in ("coverage_audit", "signals_wide", "catalysts")
            ]
            for fut in futures:
                fut.result()
        run("enrich")
        run("replay")
        with ThreadPoolExecutor(3) as pool:
            futures = [
                pool.submit(run, n)
                for n in (
                    "allocator",
                    "routes",
                    "capital_models",
                    "volume_sensitivity",
                    "attribution",
                )
            ]
            for fut in futures:
                fut.result()
        dest = base / "market-wide-20261203/results"
        mismatch = [f for f in HISTORICAL if sha(dest / f) != sha(OUT / f)]
        if mismatch:
            raise ValueError("Different historical outputs " + str(mismatch))
        print(
            "Reproduced",
            len(HISTORICAL),
            "historical artifacts from the retained public inputs.",
        )


def main():
    p = argparse.ArgumentParser()
    p.add_argument("action", choices=["seal", "verify", "replay"])
    action = p.parse_args().action
    hashes = OUT / "input_hashes.json"
    manifest = HERE / "result_hashes.json"
    stored = (
        subprocess.check_output(
            [
                "git",
                "--git-dir",
                str(CACHE / "symbols.git"),
                "rev-parse",
                ARCHIVE + "^{commit}",
            ]
        )
        .decode()
        .strip()
    )
    assert stored == ARCHIVE
    if action == "seal":
        write_json(hashes, inputs())
        write_json(
            manifest,
            dict(
                archive=ARCHIVE,
                inputs=sha(hashes),
                historical={f: sha(OUT / f) for f in HISTORICAL},
            ),
        )
    else:
        m = json.loads(manifest.read_text())
        assert sha(hashes) == m["inputs"] and inputs() == json.loads(hashes.read_text())
        for f, h in m["historical"].items():
            if sha(OUT / f) != h:
                raise ValueError("Changed result " + f)
        print("Verified", len(m["historical"]), "historical output hashes.", flush=True)
        if action == "replay":
            replay()


if __name__ == "__main__":
    main()
