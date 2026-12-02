"""Shared I/O, influence estimates and paired monthly bootstrap."""

import os
import hashlib
import json
import shutil
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
DATA = HERE / "data"
LOCAL_ARCHIVE = (
    Path.home() / "Documents/equity/.research-data-private/phase-iv-yield-20261201"
)
CACHE = Path(
    os.environ.get(
        "EQUITY_YIELD_CACHE",
        LOCAL_ARCHIVE if LOCAL_ARCHIVE.is_dir() else HERE / ".source-cache",
    )
)
RESULTS = HERE / "results"
P3 = HERE.parents[1] / "phase_iii" / "stocks"
P1 = HERE.parents[1] / "multi_strategy"


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def save(df, path, index=False):
    cfg = {"method": "gzip", "mtime": 0} if path.suffix == ".gz" else None
    df.to_csv(
        path, index=index, float_format="%.12g", compression=cfg, lineterminator="\n"
    )


def panel(path):
    return pd.read_csv(path, index_col="date", parse_dates=True)


def monthly(r):
    return (1 + r).resample("ME").prod(min_count=1) - 1


def trial(s, length=12):
    x = s.dropna().to_numpy()
    n = len(x)
    blocks = int(np.ceil(n / length))
    rng = np.random.default_rng(6401)
    sums = np.r_[0, np.cumsum(np.r_[x, x[:length]])]
    full = sums[length : length + n] - sums[:n]
    last = n - (blocks - 1) * length
    end = sums[last : last + n] - sums[:n]
    idx = rng.integers(n, size=(4999, blocks))
    sample = (full[idx[:, :-1]].sum(axis=1) + end[idx[:, -1]]) / n
    mean = x.mean()
    centered = sample - mean
    hits = int(np.count_nonzero(centered >= mean))
    p = (1 + hits) / (1 + len(sample))
    two = (1 + int(np.count_nonzero(np.abs(centered) >= abs(mean)))) / (1 + len(sample))
    lo, hi = np.quantile(sample, [0.025, 0.975])
    return {
        "first": s.dropna().index[0],
        "last": s.dropna().index[-1],
        "months": n,
        "annual_mean": 12 * mean,
        "ci_low": 12 * lo,
        "ci_high": 12 * hi,
        "upper_tail_exceedances": hits,
        "draws": len(sample),
        "p": p,
        "two_sided_diagnostic_p": two,
    }


def regression(y, f):
    df = pd.concat([y.rename("target"), f], axis=1).dropna()
    x = np.column_stack((np.ones(len(df)), df[f.columns]))
    v = df.target.to_numpy()
    b, _, k, _ = np.linalg.lstsq(x, v, rcond=None)
    if k != x.shape[1] or len(df) < 24:
        raise ValueError("insufficient factor observations")
    resid = v - np.einsum("ij,j->i", x, b)
    inv = np.linalg.inv(np.einsum("ij,ik->jk", x, x))
    influence = np.einsum("ij,j->i", x, inv[:, 0]) * resid
    var = np.sum(influence**2) + sum(
        2 * (1 - h / 7) * np.sum(influence[h:] * influence[:-h]) for h in range(1, 7)
    )
    alpha = 12 * b[0]
    se = 12 * np.sqrt(max(var, 0) * len(x) / (len(x) - k))
    out = dict(
        first=df.index[0],
        last=df.index[-1],
        months=len(df),
        alpha=alpha,
        alpha_se=se,
        alpha_low=alpha - 1.96 * se,
        alpha_high=alpha + 1.96 * se,
        r2=1 - np.sum(resid**2) / np.sum((v - v.mean()) ** 2),
        annual_mean=12 * v.mean(),
    )
    for col, beta in zip(f, b[1:]):
        out["beta_" + col] = beta
        out["contribution_" + col] = 12 * df[col].mean() * beta
    return out


def read_manifest(name):
    m = json.loads((DATA / name).read_text())
    for file, digest in m["files"].items():
        if sha((CACHE / file).read_bytes()) != digest:
            raise ValueError(file)
    return m


def restore_or_verify(manifest_name, fetch, namespace):
    """Restore only a byte-identical source vintage; never replace expected receipts."""
    manifest = json.loads((DATA / manifest_name).read_text())
    if all(
        (CACHE / f).is_file() and sha((CACHE / f).read_bytes()) == d
        for f, d in manifest["files"].items()
    ):
        return
    CACHE.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as temporary:
        scratch = Path(temporary)
        trial_data = scratch / "receipts"
        trial_data.mkdir()
        original = (namespace["CACHE"], namespace["DATA"])
        namespace.update(CACHE=scratch, DATA=trial_data)
        try:
            fetch()
        finally:
            namespace["CACHE"], namespace["DATA"] = original
        check = json.loads((trial_data / manifest_name).read_text())["files"]
        bad = [
            f
            for f, d in manifest["files"].items()
            if check.get(f) != d or sha((scratch / f).read_bytes()) != d
        ]
        if bad:
            raise ValueError(
                f"Public source vintage changed for {bad}; original archive and receipts preserved. Restore the original protected cache."
            )
        for file in manifest["files"]:
            if (CACHE / file).exists() and sha((CACHE / file).read_bytes()) != manifest[
                "files"
            ][file]:
                raise ValueError(
                    f"Existing cached file {file} differs from frozen digest; preserved"
                )
        for file in manifest["files"]:
            if not (CACHE / file).exists():
                shutil.copyfile(scratch / file, CACHE / file)
