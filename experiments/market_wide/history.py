"""Screen contemporaneously archived exchange snapshots, independently of later price coverage."""

import json
import subprocess
from collections import defaultdict, deque
from datetime import datetime
from zoneinfo import ZoneInfo
import statistics
import numpy as np
import pandas as pd
from common import CACHE, OUT, ARCHIVE, EXCHANGES, ordinary, write_json


def number(x):
    try:
        return float(str(x).strip("$%").replace(",", ""))
    except (TypeError, ValueError):
        return float("nan")


def run():
    repo = CACHE / "symbols.git"
    git = ["git", "--git-dir", str(repo)]
    log = subprocess.check_output(
        git + ["log", "--first-parent", "--reverse", "--format=%H %ct", ARCHIVE]
    ).decode()
    from prices import get_daily

    anchors = {
        s: get_daily(s)
        for s in ("AAPL", "MSFT", "IBM", "AMZN", "JPM", "NVDA", "GOOG", "WMT")
    }
    dates = {str(d.date()): i for i, d in enumerate(anchors["MSFT"].index)}
    # Take the latest pre-midnight snapshot of a completed trading day.
    snapshots = {}
    for line in log.splitlines():
        sha, ts = line.split()
        clock = datetime.fromtimestamp(int(ts), ZoneInfo("America/New_York"))
        day = clock.date().isoformat()
        if day in dates and clock.hour >= 16:
            snapshots[day] = (sha, clock.isoformat())
    OUT.mkdir(exist_ok=True, parents=True)
    batch = subprocess.Popen(
        git + ["cat-file", "--batch"], stdin=subprocess.PIPE, stdout=subprocess.PIPE
    )
    histories = defaultdict(lambda: deque(maxlen=20))
    coverage = []
    selected = []
    tracked = {}
    latest = {}
    cohort = []
    last_i = -1
    price_days = list(dates)
    last_commit = None
    for day, (sha, stamp) in sorted(snapshots.items()):
        i = dates[day]
        allrows = {}
        valid_exchange = []
        for ex in EXCHANGES:
            query = f"{sha}:{ex}/{ex}_full_tickers.json"
            batch.stdin.write((query + "\n").encode())
            batch.stdin.flush()
            header = batch.stdout.readline().split()
            if header[-1] == b"missing":
                continue
            raw = batch.stdout.read(int(header[-1]))
            batch.stdout.read(1)
            try:
                rows = json.loads(raw)
            except ValueError:
                continue
            if not isinstance(rows, list):
                continue
            valid_exchange.append(ex)
            for r in rows:
                s = str(r.get("symbol", "")).strip()
                name = r.get("name") or ""
                if ordinary(s, name) and s not in allrows:
                    allrows[s] = (
                        name,
                        number(r.get("lastsale")),
                        number(r.get("volume")),
                        number(r.get("pctchange")) / 100,
                        r.get("sector") or "Unknown",
                    )
        votes = []
        for lag in range(min(i, 3) + 1):
            ref = price_days[i - lag]
            hits = 0
            for sym, anchor in anchors.items():
                if sym in allrows and pd.Timestamp(ref) in anchor.index:
                    expected = anchor.loc[ref]
                    hits += bool(
                        abs(expected.move - allrows[sym][3]) < 0.0006
                        and abs(expected.raw_close / allrows[sym][1] - 1) < 0.004
                    )
            votes.append(hits)
        lag = votes.index(max(votes))
        priced = price_days[i - lag]
        record = dict(
            day=day,
            price_day=priced,
            lag=lag,
            commit=sha,
            published=stamp,
            exchanges=len(valid_exchange),
            listed=len(allrows),
            anchors=max(votes),
            eligible=0,
            selected=0,
            ionq_rvol_rank=None,
        )
        coverage.append(record)
        if max(votes) < 3 or len(valid_exchange) != 3 or i - lag <= last_i:
            continue
        i -= lag
        last_i = i
        last_commit = sha
        liquid = []
        today_return = []
        for s, (name, p, v, r, sector) in allrows.items():
            hist = histories[s]
            if not np.isfinite(p + v + r) or p <= 0 or v <= 0 or r <= -1:
                continue
            if hist and (hist[-1][0] != i - 1 or hist[-1][1] != name):
                hist.clear()
            if len(hist) == 20:
                med = statistics.median(a[3] for a in hist)
                dv = statistics.median(a[2] * a[3] for a in hist)
                if p >= 5 and med > 0 and dv >= 1e7:
                    vol = statistics.stdev([a[4] for a in list(hist)[1:]] + [r])
                    liquid.append(
                        dict(
                            day=day,
                            price_day=priced,
                            symbol=s,
                            name=name,
                            sector=sector,
                            raw=p,
                            volume=v,
                            move=r,
                            rvol=v / med,
                            vol=vol,
                            liquidity=dv,
                        )
                    )
            if tracked.get(s) == (i - 1, name):
                today_return.append(r)
            hist.append((i, name, p, v, r))
        # Missing next-day marks receive a full-loss sensitivity in addition to the observed-only series.
        previous = sum(idx == i - 1 for idx, _ in tracked.values())
        cohort.append(
            dict(
                day=priced,
                published_day=day,
                matched=len(today_return),
                prior=previous,
                observed_return=np.mean(today_return) if today_return else None,
                loss_stress=(sum(today_return) - (previous - len(today_return)))
                / previous
                if previous
                else None,
            )
        )
        tracked = {r["symbol"]: (i, r["name"]) for r in liquid}
        byvol = sorted(liquid, key=lambda a: (-a["vol"], a["symbol"]))
        byrv = sorted(
            (a for a in liquid if a["move"] > 0),
            key=lambda a: (-a["rvol"], a["symbol"]),
        )
        for rank, r in enumerate(byrv, 1):
            if r["symbol"] == "IONQ":
                record["ionq_rvol_rank"] = rank
        chosen = {r["symbol"]: r for r in byvol[:10] + byrv[:10]}
        for k, r in enumerate(byvol[:10], 1):
            r["vol_rank"] = k
        for k, r in enumerate(byrv[:10], 1):
            r["rvol_rank"] = k
        selected.extend(chosen.values())
        record.update(eligible=len(liquid), selected=len(chosen))
        latest = (
            {
                s: dict(
                    name=v[-1][1],
                    prices=[a[2] for a in v],
                    volumes=[a[3] for a in v],
                    returns=[a[4] for a in v],
                    sector=allrows[s][4],
                )
                for s, v in histories.items()
                if len(v) == 20 and v[-1][0] == i and s in allrows
            }
            if day >= price_days[-3]
            else {}
        )
    batch.stdin.close()
    batch.wait()
    pd.DataFrame(coverage).to_csv(OUT / "coverage.csv", index=False)
    pd.DataFrame(selected).to_csv(
        OUT / "shortlists.csv.gz",
        index=False,
        compression={"method": "gzip", "mtime": 0},
    )
    pd.DataFrame(cohort).to_csv(OUT / "cohort.csv", index=False)
    write_json(
        CACHE / "baselines.json",
        {
            "day": price_days[last_i],
            "published_day": day,
            "commit": last_commit,
            "symbols": latest,
        },
    )
    print(
        "Sessions",
        len(selected),
        "distinct shortlisted symbols",
        len({r["symbol"] for r in selected}),
        flush=True,
    )


if __name__ == "__main__":
    run()
