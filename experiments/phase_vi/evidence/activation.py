"""Read committed-release identity, launchd configuration and a fresh redacted shadow audit."""

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import plistlib
import subprocess
import sys
from experiments.phase_vi.shadow import install
from experiments.phase_vi.shadow.common import HOME, ROOT


def receipt():
    result = install.status(HOME, install.AGENTS)
    jobs = {}
    for role, x in result["jobs"].items():
        config = plistlib.loads(Path(x["path"]).read_bytes())
        if not x["loaded"] or x.get("last_exit_code") != "0":
            raise ValueError("service lacks a successful launchd run: " + role)
        jobs[role] = dict(
            label=x["label"],
            loaded=x["loaded"],
            runs_in_load=int(x["runs"]),
            last_exit_code=int(x["last_exit_code"]),
            interval_seconds=config["StartInterval"],
        )
    release = Path(result["jobs"]["collector"]["release"])
    if Path(result["jobs"]["health"]["release"]) != release:
        raise ValueError("different operating releases")
    manifest = install.verify_release(release)
    for k, digest in manifest["files"].items():
        if hashlib.sha256((ROOT.parents[1] / k).read_bytes()).hexdigest() != digest:
            raise ValueError("source/installed file mismatch " + k)
    audited = subprocess.run(
        install.arguments(release, "audit"), text=True, capture_output=True, check=True
    )
    health = json.loads(audited.stdout)
    if health["status"] != "ok" or health["issues"]:
        raise ValueError("research health is degraded")
    latest = json.loads((HOME / "last_ok.json").read_bytes())
    registered = json.loads((HOME / "inception.json").read_bytes())
    if (
        health["sessions"] != latest["sessions"]
        or health["simulated_fills"] != latest["simulated_fills"]
    ):
        raise ValueError("collector and isolated reader disagree")
    return dict(
        audited_at=datetime.now(timezone.utc).isoformat(),
        source_commit=manifest["source_commit"],
        release_id=release.name,
        verified_runtime_files=len(manifest["files"]),
        jobs=jobs,
        latest_source_read=latest["registry_observation"]["status"],
        registration=registered,
        portfolios=latest["portfolios"],
        health=health,
        classification="operational observation of the private simulation",
    )


if __name__ == "__main__":
    print(json.dumps(receipt(), sort_keys=True, indent=2))
