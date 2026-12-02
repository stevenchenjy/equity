"""Paired circular blocks and Holm step-down adjustment over registered variants."""

import numpy as np


def paired(matrix, block, seed=120226, draws=2000):
    values = np.asarray(matrix, float)
    if not np.isfinite(values).all() or values.ndim != 2:
        raise ValueError("paired inputs must be a complete date by rule matrix")
    n = len(values)
    rng = np.random.default_rng(seed)
    index = (
        rng.integers(n, size=(draws, (n + block - 1) // block, 1)) + np.arange(block)
    ) % n
    index = index.reshape(draws, -1)[:, :n]
    boot = values[index].mean(axis=1)
    obs = values.mean(axis=0)
    centered = boot - obs
    p = (1 + (abs(centered) >= abs(obs)).sum(axis=0)) / (draws + 1)
    order = np.argsort(p)
    corrected = np.zeros(len(p))
    corrected[order] = np.minimum(
        1, np.maximum.accumulate(p[order] * np.arange(len(p), 0, -1))
    )
    return obs, *np.quantile(boot, [0.025, 0.975], axis=0), p, corrected
