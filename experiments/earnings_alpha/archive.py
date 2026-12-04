"""Turn immutable, time-stamped exchange directory snapshots into dated listing matrices."""

import json, subprocess, sys
import numpy as np
import pandas as pd
from paths import HERE, CACHE, WIDE, OLD, dump

sys.path.insert(0, str(HERE.parent / "market_wide"))
from common import ordinary, EXCHANGES
from history import number


def run():
    cov = pd.read_csv(WIDE / "coverage.csv").dropna(subset=["published"])
    valid = []
    last = ""
    for row in cov.itertuples():
        if row.anchors >= 3 and row.exchanges == 3 and row.price_day > last:
            valid.append(row)
            last = row.price_day
    count = len(valid)
    names = {}
    sectors = {}
    syms = {}
    with subprocess.Popen(
        ["git", "--git-dir", str(OLD / "symbols.git"), "cat-file", "--batch"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
    ) as proc:
        for i, v in enumerate(valid):
            for ex in EXCHANGES:
                proc.stdin.write(f"{v.commit}:{ex}/{ex}_full_tickers.json\n".encode())
                proc.stdin.flush()
                h = proc.stdout.readline().split()
                data = json.loads(proc.stdout.read(int(h[-1])))
                proc.stdout.read(1)
                for r in data:
                    s = str(r.get("symbol", "")).strip()
                    name = r.get("name") or ""
                    if not ordinary(s, name):
                        continue
                    if s not in syms:
                        syms[s] = np.full((count, 6), np.nan, dtype=np.float64)
                    a = syms[s]
                    if np.isfinite(a[i, 4]):
                        continue
                    a[i] = [
                        number(r.get("lastsale")),
                        number(r.get("volume")),
                        number(r.get("pctchange")) / 100,
                        number(r.get("marketCap")),
                        names.setdefault(name, len(names)),
                        sectors.setdefault(r.get("sector") or "Unknown", len(sectors)),
                    ]
            if i % 250 == 0:
                print("listing sessions", i, flush=True)
        proc.stdin.close()
    symbols = sorted(syms)
    array = np.stack([syms[s] for s in symbols])
    np.save(CACHE / "directory.npy", array)
    dump(
        CACHE / "directory.json",
        dict(
            symbols=symbols,
            names=list(names),
            sectors=list(sectors),
            days=[v.price_day for v in valid],
            published=[v.published for v in valid],
        ),
    )


if __name__ == "__main__":
    run()
