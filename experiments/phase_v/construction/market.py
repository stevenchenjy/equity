"""Historical panels and the explicit exchange-share / distribution bridge."""

import gzip
import json
from types import SimpleNamespace

import numpy as np
import pandas as pd
from pandas.tseries.holiday import USFederalHolidayCalendar

from inputs import DATA, P2, STOCKS, verify
from sources import members


def market():
    verify()
    quote = pd.read_csv(STOCKS / "data/quote.csv.gz", parse_dates=["date"])
    quotes = quote.pivot(index="date", columns="symbol", values="close")
    adjusted = quote.pivot(index="date", columns="symbol", values="adjusted")
    opens = pd.read_csv(DATA / "opens.csv.gz", parse_dates=["date"]).pivot(
        index="date", columns="symbol", values="open"
    )
    dates = quotes.index
    actions = pd.read_csv(
        STOCKS / "data/corporate_actions.csv.gz", parse_dates=["date"]
    )
    extra = []
    for symbol in ["SH", "SPY"]:
        item = json.load(gzip.open(P2 / f"source/{symbol}.json.gz"))
        bars = pd.DataFrame(item["bars"], columns=item["bar_fields"])
        bars.index = pd.to_datetime(bars.date)
        if symbol == "SH":
            quotes[symbol] = bars.close.reindex(dates)
            adjusted[symbol] = bars.adjclose.reindex(dates)
        for ds, kind, row in item["actions"]:
            if ds < str(dates[0].date()) or ds > str(dates[-1].date()):
                continue
            extra.append(
                (
                    symbol,
                    pd.Timestamp(ds),
                    kind,
                    row.get("amount"),
                    row.get("splitRatio"),
                )
            )
    actions = pd.concat(
        [
            actions,
            pd.DataFrame(extra, columns=["symbol", "date", "kind", "amount", "ratio"]),
        ]
    )
    columns = quotes.columns
    denom = pd.DataFrame(1.0, index=dates, columns=columns)
    split = denom.copy()
    # Nonordinary corporate distributions appear as vendor split equivalents.
    for a in actions[actions.kind == "splits"].itertuples():
        n, d = map(float, a.ratio.split(":"))
        denom.loc[denom.index < a.date, a.symbol] *= n / d
        if n == 1 or d == 1:
            split.loc[a.date, a.symbol] *= n / d
    unit = quotes * denom
    div = (
        actions[actions.kind.isin(["dividends", "capitalGains"])]
        .pivot_table(index="date", columns="symbol", values="amount", aggfunc="sum")
        .reindex(index=dates, columns=columns)
        .fillna(0)
    )
    # WBA has a documented adjusted-close history but lacks an archived event file.
    implied = quotes.WBA.shift(1) * (
        1 - quotes.WBA.div(quotes.WBA.shift()) / adjusted.WBA.div(adjusted.WBA.shift())
    )
    div["WBA"] = implied.where(implied > 0.02, 0.0)
    div *= denom
    # Parent-only equivalent: monetize vendor event by preserving theoretical
    # price-adjusted economic exposure. No child share prices or pay dates assumed.
    event_ratio = denom.shift().div(denom).div(split).fillna(1)
    equivalent = (event_ratio - 1) * unit
    rate = (
        pd.read_csv(P2 / "rates.csv.gz", parse_dates=["date"])
        .set_index("date")
        .annual_rate
    )
    lag = rate.reindex(dates - pd.Timedelta(days=7), method="ffill").to_numpy()
    days = dates.to_series().diff().dt.days.fillna(0).to_numpy()
    cashret = lag * days / 365
    holidays = USFederalHolidayCalendar().holidays(
        dates[0], dates[-1] + pd.Timedelta(days=40)
    )
    settlement_sessions = np.flatnonzero(~dates.isin(holidays))
    settle = np.zeros(len(dates), int)
    release = np.zeros(len(dates), int)
    for i, date in enumerate(dates):
        add = 1 if date >= pd.Timestamp("2024-05-28") else 2
        j = np.searchsorted(settlement_sessions, i, side="right") + add - 1
        settle[i] = (
            settlement_sessions[j] if j < len(settlement_sessions) else len(dates) + add
        )
        release[i] = dates.searchsorted(date + pd.Timedelta(days=45))
    raw_signals = pd.read_csv(
        STOCKS / "results/signals.csv.gz", parse_dates=["decision"]
    )
    valuation = pd.read_csv(
        STOCKS / "results/valuation_signals.csv.gz", parse_dates=["decision"]
    ).pivot(index="decision", columns="symbol", values="earnings_yield")
    return SimpleNamespace(
        dates=dates,
        raw=quotes,
        adjusted=adjusted,
        open=opens,
        adjopen=opens * adjusted / quotes,
        unit=unit,
        split=split,
        div=div,
        equivalent=equivalent,
        rate=cashret,
        annual=lag,
        settle=settle,
        release=release,
        signals=raw_signals,
        valuation=valuation,
        actions=actions,
    )


def daily_scores(m):
    yield_score = (m.adjusted / m.adjusted.shift(252)) / (m.raw / m.raw.shift(252)) - 1
    ret = m.adjusted.pct_change(fill_method=None)
    residual = pd.DataFrame(np.nan, index=ret.index, columns=ret.columns)
    first = m.dates.get_loc(m.signals.decision.min())
    r = ret.to_numpy()
    ix = dict(zip(ret.columns, range(len(ret.columns))))
    ib = ix["SPY"]
    for i in range(first, len(ret)):
        b = r[i - 272 : i - 20]
        sector_members = members(m.dates[i])
        for sector in sorted(set(sector_members.values())):
            names = [s for s, group in sector_members.items() if group == sector]
            cols = [ix[s] for s in names]
            X = np.column_stack(
                [np.ones(len(b)), b[:, ib], b[:, ix[sector]] - b[:, ib]]
            )
            y = b[:, cols]
            coef = np.linalg.lstsq(X[:126], y[:126], rcond=None)[0]
            error = y[126:] - X[126:] @ coef
            residual.iloc[i, cols] = error.mean(axis=0) / error.std(axis=0, ddof=1)
    scoremaps = {"distribution_yield": yield_score, "residual": residual}
    for key, values in scoremaps.items():
        for date, group in m.signals.groupby("decision"):
            observed = values.loc[date, group.symbol].to_numpy()
            expected = group[key].to_numpy()
            if not np.allclose(observed, expected, atol=1e-8):
                raise ValueError(
                    f"score parity {key}: {date} max {np.max(abs(observed - expected))}"
                )
    return scoremaps
