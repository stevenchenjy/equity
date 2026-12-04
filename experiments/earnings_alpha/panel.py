"""As-of issuer identity, market features, and forward paths on a dated listing universe."""

from collections import defaultdict, Counter
import json, re, sys
import numpy as np
import pandas as pd
from paths import CACHE, OUT, HERE, csv, dump

sys.path.insert(0, str(HERE.parent / "market_wide"))
from prices import bars

HORIZONS = (1, 3, 5, 10, 20)


def norm(x):
    x = re.split(
        r"\b(?:class [a-z]|common (?:stock|shares)|ordinary shares|american depositary|depositary shares|series [a-z])\b",
        x.lower(),
    )[0]
    x = re.sub(
        r"\b(?:incorporated|inc|corporation|corp|company|co|limited|ltd|plc|holdings?|group|the|sa)\b",
        "",
        x,
    )
    return re.sub("[^a-z0-9]", "", x)


def number(v):
    return float(v) if np.isfinite(v) else np.nan


def run():
    d = json.loads((CACHE / "directory.json").read_text())
    a = np.load(CACHE / "directory.npy", mmap_mode="r")
    names = [norm(n) for n in d["names"]]
    issuers = json.loads((CACHE / "issuers.json").read_text())
    alias = defaultdict(set)
    tic = defaultdict(set)
    for key, v in issuers.items():
        for n in [v["name"], *(t["name"] for t in v["former"])]:
            if len(n0 := norm(n)) >= 3:
                alias[n0].add(int(key))
        for s in v["tickers"]:
            tic[s.replace("-", ".")].add(int(key))
    receipts = pd.read_csv(CACHE / "filings.csv.gz")
    bycik = defaultdict(dict)
    spy = bars("SPY").sort_index()
    cal = spy.index
    close = np.array(
        [
            pd.Timestamp(str(t.date()) + " 16:00", tz="America/New_York").value
            for t in cal
        ]
    )
    from experiments.phase_vi.execution.calendar_clock import EARLY

    for i, t in enumerate(cal):
        if str(t.date()) in EARLY | {
            "2020-12-24",
            "2021-11-26",
            "2022-11-25",
            "2023-07-03",
            "2023-11-24",
        }:
            close[i] -= 3 * 3600 * 10**9
    for r in receipts.itertuples():
        k = close.searchsorted(pd.Timestamp(r.accepted).value, side="right")
        if k < len(cal):
            old = bycik[r.cik].get(k)
            if not old or old.accepted < r.accepted:
                bycik[r.cik][k] = r
    idx = cal.get_indexer(pd.to_datetime(d["days"]))
    ok = idx >= 0
    di = {j: i for i, j in enumerate(idx) if j >= 0}
    published = [pd.Timestamp(x) for x in d["published"]]
    sec = d["sectors"]
    secmoves = {}
    for n in range(len(sec)):
        with np.errstate(all="ignore"):
            x = np.where(a[:, :, 5] == n, a[:, :, 2], np.nan)
            secmoves[n] = pd.DataFrame(x).median().to_numpy()
    state = Counter()
    out = []
    raw_paths = {}
    end = cal.get_loc(pd.Timestamp("2026-11-30"))
    actions = json.loads(
        (HERE.parent / "market_wide/corporate_actions.json").read_text()
    )
    mret = spy.close.pct_change(fill_method=None)
    for si, s in enumerate(d["symbols"]):
        mat = a[si]
        ids = np.unique(mat[:, 4][np.isfinite(mat[:, 4])]).astype(int)
        mapped = {}
        for nid in ids:
            name = names[nid]
            matches = alias[name]
            both = matches & tic[s]
            if len(both) == 1:
                mapped[nid] = next(iter(both))
            elif len(matches) == 1:
                mapped[nid] = next(iter(matches))
            elif len(tic[s]) == 1:
                c = next(iter(tic[s]))
                cn = norm(issuers[str(c)]["name"])
                if (
                    len(name) >= 5
                    and len(cn) >= 5
                    and (cn.startswith(name) or name.startswith(cn))
                ):
                    mapped[nid] = c
        if not mapped:
            continue
        possible = {
            k for c in set(mapped.values()) for k in bycik[c] if k in di and k <= end
        }
        if not possible:
            continue
        stock = bars(s)
        bar = None if stock.empty else stock.reindex(cal)
        px = np.full(len(cal), np.nan)
        vol = px.copy()
        ret = px.copy()
        cap = px.copy()
        px[idx[ok]] = mat[ok, 0]
        vol[idx[ok]] = mat[ok, 1]
        ret[idx[ok]] = mat[ok, 2]
        cap[idx[ok]] = mat[ok, 3]
        overnight = np.full(len(cal), np.nan)
        bar_ret = np.full(len(cal), np.nan)
        op = np.full(len(cal), np.nan)
        if bar is not None:
            reliable = (
                (bar.raw_close / pd.Series(px, index=cal) - 1)
                .abs()
                .lt(0.012)
                .to_numpy()
            )
            overnight = np.where(
                reliable, (bar.open / bar.close.shift() - 1).to_numpy(), np.nan
            )
            op = np.where(reliable, bar.raw_open, np.nan)
            bar_ret = np.where(reliable, (bar.close / bar.open - 1).to_numpy(), np.nan)
        daily_bar = (
            bar.close.pct_change(fill_method=None).to_numpy()
            if bar is not None
            else np.full(len(cal), np.nan)
        )
        for k in sorted(possible):
            ai = di[k]
            nid = mat[ai, 4]
            if (
                not np.isfinite(nid)
                or (c := mapped.get(int(nid))) is None
                or k not in bycik[c]
            ):
                continue
            r = bycik[c][k]
            state["identity_matched"] += 1
            j0 = k - 20
            if j0 < 0:
                continue
            dollars = px[j0:k] * vol[j0:k]
            rr = ret[j0:k]
            vv = vol[j0:k]
            if not (
                np.isfinite(dollars).sum() >= 18
                and np.isfinite(rr).sum() >= 18
                and np.isfinite(vv).sum() >= 18
            ):
                state["incomplete_history"] += 1
                continue
            adv = np.nanmedian(dollars)
            med = np.nanmedian(vv)
            if not (
                px[k] >= 5 and adv >= 1e7 and med > 0 and np.isfinite(ret[k] + vol[k])
            ):
                state["size_price_or_liquidity"] += 1
                continue
            entry = close.searchsorted(published[ai].value, side="right")
            entry = max(k + 1, entry)
            if entry >= len(cal) or entry > end:
                continue
            sc = int(mat[ai, 5])
            sector = secmoves[sc][ai]
            g = dict(
                symbol=s,
                cik=c,
                accession=r.accession,
                accepted=r.accepted,
                price_day=str(cal[k].date()),
                available=published[ai].isoformat(),
                entry=str(cal[entry].date()),
                i=entry,
                sector=sec[sc],
                sector_ret=sector,
                move=ret[k],
                gap=overnight[k],
                relative=ret[k] - sector,
                rvol=vol[k] / med,
                vol=np.nanstd(rr, ddof=1),
                adv=adv,
                marketcap=cap[k],
                price=px[k],
                pre=np.prod(1 + rr[np.isfinite(rr)]) - 1,
                breakout=px[k] / np.nanmax(px[j0:k]) - 1,
                market=spy.close.iloc[k] / spy.close.iloc[max(0, k - 60)] - 1,
                open_entry=op[entry],
                entry_bar_return=bar_ret[entry],
                entry_close=px[entry],
                source_lag=entry - k,
            )

            # Real identities on future marks are checked solely for execution/outcome accounting.
            def aligned(j):
                z = di.get(j)
                return (
                    z is not None
                    and np.isfinite(mat[z, 4])
                    and mapped.get(int(mat[z, 4])) == c
                )

            if not aligned(entry):
                g["entry_close"] = g["open_entry"] = np.nan
            redeem = False
            for h in range(1, 21):
                j = entry + h
                x = ret[j] if j <= end and aligned(j) else np.nan
                # Bridge a missing directory print only with an independently identified price series.
                if (
                    j <= end
                    and not np.isfinite(x)
                    and bar is not None
                    and reliable[k]
                    and (j not in di or not np.isfinite(mat[di[j], 4]))
                ):
                    x = daily_bar[j]
                if (
                    j <= end
                    and s in actions
                    and str(cal[j].date()) == actions[s][0]
                    and np.isfinite(px[j - 1])
                ):
                    x = actions[s][1] / px[j - 1] - 1
                    redeem = True
                elif redeem and j <= end:
                    x = 0.0
                g["r" + str(h)] = x
            out.append(g)
    f = pd.DataFrame(out).sort_values(["i", "symbol", "accession"])
    csv(CACHE / "panel.csv.gz", f)
    state.update(
        rows=len(f),
        stocks=f.symbol.nunique(),
        dated_listings=len(d["symbols"]),
        listing_sessions=len(d["days"]),
        sec_releases=len(receipts),
        sec_issuers=len(issuers),
        archive_only_signals=int(f.open_entry.isna().sum()),
    )
    dump(OUT / "coverage.json", dict(state))
    print(state)


if __name__ == "__main__":
    run()
