from pathlib import Path
import hashlib, json, os

HERE = Path(__file__).resolve().parent
BASE = Path(os.environ.get("EQUITY_RESEARCH_ARCHIVE", HERE.parents[2]))
CACHE = BASE / ".research-data-private/earnings-alpha-20261203"
WIDE = BASE / "market-wide-20261203/results"
OLD = CACHE.parent / "market-wide-20261203"
OUT = BASE / "earnings-alpha-20261203/results"


def sha(p):
    with p.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def dump(p, x):
    p.write_text(json.dumps(x, sort_keys=True, indent=2, allow_nan=False) + "\n")


def csv(p, frame):
    frame.to_csv(
        p,
        index=False,
        float_format="%.9g",
        compression={"method": "gzip", "mtime": 0} if p.suffix == ".gz" else None,
    )
