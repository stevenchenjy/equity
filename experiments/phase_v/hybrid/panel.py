"""Construct the decision-time feature panel and distinct issuer/market outcome clocks."""

import json
import numpy as np
import pandas as pd

from inputs import CACHE, DATA, P3, REVENUE, prior

HORIZONS = ("intraday", "1", "5", "10", "20", "60", "126", "252")
FEATURES = [
    "quality",
    "improvement",
    "annual_income_change",
    "sales_growth",
    "fcf_assets",
    "operating_capital_return",
    "equity_assets",
    "quarter_change",
    "earnings_yield",
    "peer_yield",
    "historic_yield",
    "momentum",
    "sector_relative",
    "residual",
    "distribution_yield",
    "sector_strength",
    "low_volatility",
    "liquidity",
]
BASE = ["earnings_yield", "momentum", "quality"]
FUND = ["improvement", "sales_growth", "fcf_assets", "equity_assets", "quarter_change"]
QUANT = ["residual", "distribution_yield", "low_volatility"]


def quarterly_calendar():
    """Use standard assets disclosures to identify intervening original reports with missing target tags."""
    records = []
    for s in sorted(prior.CIKS):
        raw = json.loads((CACHE / f"sec_{s}.json").read_bytes())
        for x in raw["facts"]["us-gaap"]["Assets"]["units"]["USD"]:
            if (
                x["form"] == "10-Q"
                and "2018-01-01" <= x["end"] < x["filed"] <= "2026-11-30"
                and (pd.Timestamp(x["filed"]) - pd.Timestamp(x["end"])).days <= 105
            ):
                records.append((s, x["end"], x["filed"], x["accn"]))
    cal = (
        pd.DataFrame(records, columns=["symbol", "end", "filed", "accession"])
        .drop_duplicates()
        .sort_values(["symbol", "end", "filed"])
        .drop_duplicates(["symbol", "end"])
    )
    prior.dump(cal, DATA / "quarterly_calendar.csv.gz")


def annual_data():
    source = pd.read_csv(DATA / "annual_fields.csv.gz", parse_dates=["end", "filed"])
    annual = (
        source.pivot(
            index=["symbol", "end", "filed", "accession"], columns="tag", values="value"
        )
        .reset_index()
        .sort_values(["symbol", "end", "filed"])
        .drop_duplicates(["symbol", "end"])
    )
    rows = []
    for s, g in annual.groupby("symbol"):
        g = g.copy()
        previous = g.shift()
        valid = (g.end - previous.end).dt.days.between(348, 382)
        sales = pd.Series(float("nan"), index=g.index)
        for tag in REVENUE:
            candidate = (g[tag] / previous[tag].where(previous[tag] > 0) - 1).where(
                valid
            )
            sales = sales.fillna(candidate)
        g["sales_growth"] = sales
        g["annual_income_change"] = (
            (g.NetIncomeLoss - previous.NetIncomeLoss) / previous.Assets
        ).where(valid)
        g["fcf_assets"] = (
            g.NetCashProvidedByUsedInOperatingActivities
            - g.PaymentsToAcquirePropertyPlantAndEquipment
        ) / g.Assets
        capital = g.Assets - g.LiabilitiesCurrent
        g["operating_capital_return"] = g.OperatingIncomeLoss / capital.where(
            capital > 0
        )
        g["equity_assets"] = g.StockholdersEquity / g.Assets
        g["annual_roa"] = g.NetIncomeLoss / g.Assets
        rows.append(g)
    return pd.concat(rows, ignore_index=True)


def quarter_data():
    q = pd.read_csv(P3 / "data/quarterly.csv.gz", parse_dates=["end", "filed"])
    qs = pd.read_csv(DATA / "quarterly_calendar.csv.gz", parse_dates=["end", "filed"])
    qs = qs.merge(
        q, how="outer", on=["symbol", "end", "filed", "accession"], validate="1:1"
    ).sort_values(["symbol", "end"])
    qs["quarter_change"] = np.nan
    for _, g in qs.groupby("symbol"):
        for i, row in g.iterrows():
            available = g[
                (row.end - g.end).dt.days.between(350, 380) & (g.filed < row.filed)
            ]
            if len(available) == 1 and available.Assets.iloc[0] > 0:
                qs.loc[i, "quarter_change"] = (
                    row.NetIncomeLoss - available.NetIncomeLoss.iloc[0]
                ) / available.Assets.iloc[0]
    return qs


def join_filing(panel, filings, features, kind):
    z = []
    for s, g in panel.groupby("symbol", sort=False):
        filings_s = (
            filings[filings.symbol == s].sort_values("filed").reset_index(drop=True)
        )
        dates = filings_s.filed.to_numpy()
        ix = dates.searchsorted(g.decision.to_numpy(), side="left")
        out = g.copy()
        for j, (_, r) in enumerate(g.iterrows()):
            prev = filings_s.iloc[ix[j] - 1] if ix[j] else None
            # Reports dated on the decision day cannot supply features; they are also
            # excluded as future targets because their intraday release time is unknown.
            nex = dates.searchsorted(r.decision.to_datetime64(), side="right")
            after = filings_s.iloc[nex] if nex < len(dates) else None
            if prev is not None and (r.decision - prev.end).days <= (
                550 if kind == "annual" else 270
            ):
                for f in features:
                    out.loc[r.name, f] = prev[f]
                out.loc[r.name, kind + "_feature_accession"] = prev.accession
                out.loc[r.name, kind + "_feature_filed"] = prev.filed
            if after is not None:
                f = "annual_roa" if kind == "annual" else "quarter_change"
                out.loc[r.name, kind + "_target"] = after[f]
                out.loc[r.name, kind + "_target_accession"] = after.accession
                out.loc[r.name, kind + "_target_filed"] = after.filed
        z.append(out)
    return pd.concat(z).sort_values(["decision", "symbol"]).reset_index(drop=True)


def archive_session_observations():
    """Store only the single-session return outcomes actually used by the registered sleeves."""
    quotes = pd.read_csv(CACHE / "session_marks.csv.gz", parse_dates=["date"])
    price = quotes.set_index(["date", "symbol"])
    dates = pd.DatetimeIndex(sorted(quotes.date.unique()))
    monthly = pd.read_csv(P3 / "results/signals.csv.gz", parse_dates=["decision"])
    decisions = pd.Series(sorted(monthly.decision.unique()))
    decisions = decisions[~decisions.dt.to_period("M").duplicated()]
    needed = set()
    for day in decisions:
        day_after = dates.get_loc(day) + 1
        if day_after >= len(dates):
            continue
        for s, sec in prior.members(day).items():
            needed.update([(dates[day_after], s), (dates[day_after], sec)])
    for row in quarter_data().itertuples():
        if not np.isfinite(row.quarter_change) or row.quarter_change == 0:
            continue
        i = dates.searchsorted(row.filed, side="right")
        if i + 1 >= len(dates) or dates[i] < pd.Timestamp("2024-01-01"):
            continue
        members = prior.members(dates[i])
        if row.symbol in members:
            needed.update(
                [(dates[i + 1], row.symbol), (dates[i + 1], members[row.symbol])]
            )
    specific = price.loc[sorted(needed)].copy()
    values = (
        (specific.close / specific.open - 1)
        .rename("open_to_close_return")
        .reset_index()
    )
    prior.dump(values, DATA / "session_outcomes.csv.gz")


class Markets:
    def __init__(self):
        q = pd.read_csv(P3 / "data/quote.csv.gz", parse_dates=["date"])
        self.adjusted = q.pivot(
            index="date", columns="symbol", values="adjusted"
        ).sort_index()
        self.calendar = self.adjusted.index
        self.dollar = (
            (q.close * q.volume)
            .groupby([q.date, q.symbol])
            .sum()
            .unstack()
            .sort_index()
        )
        observations = pd.read_csv(
            DATA / "session_outcomes.csv.gz", parse_dates=["date"]
        )
        self.session = observations.pivot(
            index="date", columns="symbol", values="open_to_close_return"
        ).sort_index()
        rates = pd.read_csv(
            P3 / "results/returns.csv.gz",
            usecols=["date", "stock_cash"],
            index_col="date",
            parse_dates=True,
        )
        self.cash = (1 + rates.stock_cash.reindex(self.calendar).fillna(0)).cumprod()
        self.removals = {
            s: self.calendar.searchsorted(pd.Timestamp(d)) + 1
            for d, s, *_ in prior.EVENTS
        }

    def outcome(self, decision, symbol, horizon):
        t = self.calendar.get_loc(decision) + 1
        end = t if horizon == "intraday" else t + int(horizon)
        if end >= len(self.calendar):
            return pd.NaT, np.nan, np.nan
        date = self.calendar[end]
        if horizon == "intraday":
            return date, self.session.at[date, symbol], 0.0
        close_at = max(t, min(end, self.removals.get(symbol, end)))
        stock = self.adjusted.iloc[close_at][symbol] / self.adjusted.iloc[t][symbol]
        post_exit = self.cash.iloc[end] / self.cash.iloc[close_at]
        return date, stock * post_exit - 1, self.cash.iloc[end] / self.cash.iloc[t] - 1


def make_panel(m, annual, quarters):
    f = pd.read_csv(
        P3 / "results/signals.csv.gz", parse_dates=["decision", "filed", "fiscal_end"]
    )
    days = pd.Series(sorted(f.decision.unique()))
    keep = days[~days.dt.to_period("M").duplicated()]
    f = f[f.decision.isin(keep)].copy()
    v = pd.read_csv(
        P3 / "results/valuation_signals.csv.gz", parse_dates=["decision", "filed"]
    )
    assert (v.filed.dropna() < v.loc[v.filed.notna(), "decision"]).all()
    f = f.merge(
        v[["symbol", "decision", "earnings_yield"]],
        on=["symbol", "decision"],
        validate="1:1",
    )
    f = join_filing(
        f,
        annual,
        [
            "sales_growth",
            "annual_income_change",
            "fcf_assets",
            "operating_capital_return",
            "equity_assets",
        ],
        "annual",
    )
    f = join_filing(f, quarters, ["quarter_change"], "quarter")
    f.loc[f.sector.eq("XLF"), "operating_capital_return"] = np.nan
    # Direct ETF observations keep all same-sector names tied exactly.
    f["sector_strength"] = [
        m.adjusted[s].iloc[m.calendar.get_loc(d) - 21]
        / m.adjusted[s].iloc[m.calendar.get_loc(d) - 252]
        - 1
        for d, s in zip(f.decision, f.sector)
    ]
    f["low_volatility"] = -f.volatility
    f["liquidity"] = [
        np.log(m.dollar.loc[:d, s].tail(60).median())
        for s, d in zip(f.symbol, f.decision)
    ]
    grouped = f.groupby(["decision", "sector"]).earnings_yield
    f["peer_yield"] = (f.earnings_yield - grouped.transform("median")).where(
        grouped.transform("count") >= 2
    )
    f["historic_yield"] = np.nan
    for _, g in f.groupby("symbol"):
        for idx in range(12, len(g)):
            past = g.earnings_yield.iloc[max(0, idx - 36) : idx].dropna()
            now = g.earnings_yield.iloc[idx]
            if len(past) >= 12 and pd.notna(now):
                f.loc[g.index[idx], "historic_yield"] = (
                    past.le(now).sum() - 0.5 * past.eq(now).sum()
                ) / len(past)
    for key, items in [("fund", FUND), ("quant", QUANT)]:
        ranked = f.groupby("decision")[items].rank(pct=True)
        f[key] = ranked.mean(axis=1).where(ranked.notna().sum(axis=1) >= 2)
    for kind in ["quarter", "annual"]:

        def first_session(filing):
            if pd.isna(filing):
                return pd.NaT
            i = m.calendar.searchsorted(filing, side="right")
            return m.calendar[i] if i < len(m.calendar) else pd.NaT

        f[kind + "_public_session"] = f[kind + "_target_filed"].map(first_session)
        f[kind + "_target"] = f[kind + "_target"].where(
            f[kind + "_public_session"].notna()
        )
    for h in HORIZONS:
        if h != "intraday":
            offsets = m.calendar.get_indexer(f.decision) + int(h)
            f["report_due_" + h] = [
                m.calendar[i] if i < len(m.calendar) else pd.NaT for i in offsets
            ]
        obs = [m.outcome(d, s, h) for d, s in zip(f.decision, f.symbol)]
        f["exit_" + h], f["ret_" + h], f["cash_" + h] = zip(*obs)
        sector = [m.outcome(d, s, h)[1] for d, s in zip(f.decision, f.sector)]
        f["sector_ret_" + h] = sector
    return f
