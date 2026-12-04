"""Matched earnings tickets in retained regular bars and listed single-stock products."""

import numpy as np
import pandas as pd
from model import bars, inputs, HORIZONS
from paths import CACHE, OLD, WIDE, OUT, csv
from competition import quantity, cost
from experiments.phase_vi.execution.calendar_clock import EARLY


def ticket(start, ratio, side=1, units=1):
    qty = quantity(290, start, False, True, sell=side < 0)
    if not qty:
        return np.nan
    stake = qty * start
    return (
        side * stake * (ratio - 1)
        - cost(stake, qty, side < 0, True)
        - cost(stake * ratio, qty * units, side > 0, True)
    )


def products(f, root):
    forecasts = pd.read_csv(root / "forecasts.csv.gz")
    bands = forecasts[forecasts.side == 1].set_index(["idx", "hold"]).band
    rows = []
    for s, wraps in {"NVDA": ["NVDL", "NVDD"], "COIN": ["CONL", "CONI"]}.items():
        for prod in wraps:
            stock = bars(s)
            fund = bars(prod)
            for e in f[(f.symbol == s) & (f.entry >= "2024-01-01")].itertuples():
                for h in HORIZONS:
                    i = stock.index.get_indexer([e.entry])[0]
                    if i < 0 or i + h >= len(stock):
                        continue
                    t, u = stock.index[i], stock.index[i + h]
                    if (
                        u > pd.Timestamp("2026-11-30")
                        or t not in fund.index
                        or u not in fund.index
                    ):
                        continue

                    def result(b):
                        a = b.loc[t]
                        z = b.loc[u]
                        return ticket(
                            a.raw_close, z.close / a.close, units=a.unit / z.unit
                        )

                    x = result(stock)
                    z = result(fund)
                    rows.append(
                        dict(
                            accession=e.accession,
                            symbol=s,
                            fund=prod,
                            entry=t.date(),
                            exit=u.date(),
                            hold=h,
                            band=bands.get((e.Index, h)),
                            reaction=e.move,
                            ordinary=x,
                            product=z,
                            increment=z - x,
                        )
                    )
    df = pd.DataFrame(rows)
    csv(root / "instrument_pairs.csv", df)
    a = (
        df.dropna(subset=["increment"])
        .groupby(["fund", "hold"])
        .agg(
            n=("symbol", "size"),
            ordinary=("ordinary", "mean"),
            product=("product", "mean"),
            increment=("increment", "mean"),
            win_pair=("increment", lambda x: (x > 0).mean()),
        )
        .reset_index()
    )
    csv(root / "instrument_contrasts.csv", a)


def intraday(f, root):
    spy = bars("SPY", "5m")
    shortlist = pd.read_csv(WIDE / "shortlists.csv.gz")
    earliest = shortlist[shortlist.day >= "2026-10-08"].groupby("symbol").day.min()
    receipts = pd.read_csv(CACHE / "filings.csv.gz")
    cutoff = pd.Timestamp("2026-12-01", tz="America/New_York")
    rows = []
    for path in sorted((OLD / "5m").glob("*.json.gz")):
        s = path.name.split(".json")[0]
        names = f[(f.symbol == s) & (f.price_day < "2026-10-08")].cik.unique()
        if len(names) != 1 or s not in earliest:
            continue
        b = bars(s, "5m")
        daily = bars(s)
        if b.empty or daily.empty:
            continue
        for e in receipts[
            (receipts.cik == names[0])
            & (receipts.accepted >= "2026-10-09")
            & (receipts.accepted < "2026-12-01")
        ].itertuples():
            received = pd.Timestamp(e.accepted).tz_convert("America/New_York")
            z = b.index.searchsorted(received)
            if z >= len(b):
                continue
            start = b.index[z]
            day = start.date()
            ds = str(day)
            if (
                start >= cutoff
                or earliest[s] >= ds
                or (start - received) > pd.Timedelta(days=4)
            ):
                continue
            previous = daily.loc[daily.index < pd.Timestamp(day)].tail(20)
            if (
                len(previous) != 20
                or previous.raw_close.iloc[-1] < 5
                or previous.dollar_vol.median() < 1e7
            ):
                continue
            session_open = pd.Timestamp(ds + " 09:30", tz=start.tz)
            session_end = pd.Timestamp(
                ds + (" 13:00" if ds in EARLY else " 16:00"), tz=start.tz
            )
            deadline = session_end - pd.Timedelta(minutes=5)
            if deadline not in spy.index:
                raise ValueError("missing market benchmark close")
            decision = start + pd.Timedelta(minutes=5)
            bar = b.loc[start]
            direction = np.sign(bar.close / bar.open - 1)
            if not np.isfinite(direction) or not direction:
                continue
            for interval in (5, 10, 30):
                step = pd.Timedelta(minutes=interval)
                grid = (
                    session_open + int(np.ceil((decision - session_open) / step)) * step
                )
                # The first completed bar at the monitor tick's end supplies an execution proxy.
                if grid >= deadline or grid not in b.index or grid not in spy.index:
                    continue
                entry = b.at[grid, "close"]
                if not np.isfinite(entry) or entry <= 0:
                    continue
                exit_px = b.close.get(deadline, np.nan)
                missing_exit = not np.isfinite(exit_px) or exit_px <= 0
                if missing_exit:
                    exit_px = 0 if direction > 0 else 2 * entry
                pnl = ticket(entry, exit_px / entry, direction)
                if not np.isfinite(pnl):
                    continue
                q = quantity(290, entry, False, True, sell=direction < 0)
                stake = q * entry
                bench = (
                    direction
                    * stake
                    * (spy.at[deadline, "close"] / spy.at[grid, "close"] - 1)
                )
                rows.append(
                    dict(
                        accession=e.accession,
                        symbol=s,
                        accepted=e.accepted,
                        first_watch=earliest[s],
                        day=ds,
                        side=int(direction),
                        monitor_minutes=interval,
                        decision=decision.isoformat(),
                        entry=(grid + pd.Timedelta(minutes=5)).isoformat(),
                        exit=session_end.isoformat(),
                        price=entry,
                        missing_exit=missing_exit,
                        exit_price=exit_px,
                        stake=stake,
                        net=pnl,
                        matched_spy=bench,
                        excess=pnl - bench,
                    )
                )
    cols = [
        "accession",
        "symbol",
        "accepted",
        "first_watch",
        "day",
        "side",
        "monitor_minutes",
        "decision",
        "entry",
        "exit",
        "price",
        "exit_price",
        "missing_exit",
        "stake",
        "net",
        "matched_spy",
        "excess",
    ]
    df = pd.DataFrame(rows, columns=cols)
    csv(root / "intraday_ledger.csv", df)
    complete = df.groupby(["accession", "symbol"]).filter(
        lambda x: x.monitor_minutes.nunique() == 3
    )
    summary = (
        complete.groupby(["monitor_minutes", "side"])
        .agg(
            n=("net", "size"),
            issuers=("symbol", "nunique"),
            net_dollars=("net", "mean"),
            matched_spy=("matched_spy", "mean"),
            excess=("excess", "mean"),
            win=("net", lambda x: (x > 0).mean()),
        )
        .reset_index()
    )
    csv(root / "intraday_matched.csv", summary)


def main(root):
    f = inputs()
    products(f, root)
    intraday(f, root)


if __name__ == "__main__":
    main(OUT)
