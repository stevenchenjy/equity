"""Produce the owner-facing report and audited controls from the result books."""

import json
import pandas as pd
import numpy as np
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import StrMethodFormatter
from market import OUT, THEMES, END, members, bars
from signals import SHORT
from study import dump
from scan import archived_panel, scan

LABELS = {
    "breakout": "20-session momentum breakout",
    "relative_volume": "Relative volume",
    "gap_continue": "Gap continuation",
    "gap_reverse": "Gap reversal",
    "atr_break": "ATR breakout",
    "momentum": "10-session momentum",
    "residual": "Residual momentum",
    "long_short": "Momentum long/short",
    "earnings": "SEC earnings-release reaction",
    "deterioration_short": "Fundamental deterioration short",
    "stat_reversal": "Market-residual reversal",
    "sector_pair": "Same-sector pairs",
    "opening_range": "Opening-range breakout",
    "vwap_recovery": "VWAP recovery",
}


def money(x):
    return ("−" if x < 0 else "+") + f"${abs(x):,.2f}"


def tbl(header, rows):
    return "\n".join(
        ["| " + " | ".join(header) + " |", "|" + "|".join(["---"] * len(header)) + "|"]
        + ["| " + " | ".join(map(str, row)) + " |" for row in rows]
    )


def main():
    base = OUT.parent if OUT.name == "results" else OUT / "report"
    base.mkdir(exist_ok=True, parents=True)
    a = pd.read_csv(OUT / "leaderboard.csv")
    hist = a[
        (a.window.isin(["holdout", "intraday"]))
        & (
            (a["mode"] == "low_fee")
            | ((a["mode"] == "cash") & ~a.rule.isin(SHORT))
            | ((a["mode"] == "model_1x") & a.rule.isin(SHORT))
        )
    ].copy()
    hist["cost_case"] = np.where(hist["mode"] == "low_fee", "US schedule", "reserve")
    key = ["universe", "rule", "capital", "mode"]
    joint = (
        pd.concat(
            [
                pd.read_csv(OUT / f)
                for f in ("joint_daily_inference.csv", "intraday_inference.csv")
            ]
        )
        .drop(columns="rule")
        .rename(columns={"strategy": "rule"})
    )
    hist = hist.merge(joint[key + ["corrected_p"]], on=key, validate="one_to_one")
    hist["execution_tier"] = np.where(hist.rule.isin(SHORT), 3, 1)
    group = ["universe", "window", "capital", "cost_case"]
    for col in (
        "net_profit",
        "cagr",
        "max_drawdown",
        "profit_per_trade",
        "profit_factor",
        "win_rate",
        "trades_per_year",
        "profit_per_dollar_traded",
        "corrected_p",
        "execution_tier",
    ):
        hist["rank_" + col] = hist.groupby(group)[col].rank(
            ascending=col in ("corrected_p", "max_drawdown", "execution_tier"),
            method="min",
        )
    dump(hist.sort_values(group + ["rank_net_profit"]), "decision_rankings.csv")
    failures = hist[
        [
            "universe",
            "rule",
            "capital",
            "mode",
            "window",
            "round_trips",
            "net_profit",
            "corrected_p",
        ]
    ].copy()
    failures["finding"] = np.select(
        [
            failures.round_trips.eq(0),
            failures.net_profit.le(0),
            failures.corrected_p.ge(0.05),
        ],
        [
            "No completed trade",
            "Nonpositive net profit",
            "Positive dollars, insufficient corrected evidence",
        ],
        default="Passed financial and joint statistical checks",
    )
    dump(
        failures[failures.finding != "Passed financial and joint statistical checks"],
        "failed_experiments.csv",
    )
    # Verify the research scanner on real dated bars, including a detected event.
    source = pd.read_csv(OUT / "daily_signals.csv.gz")
    examples = base / "scanner_examples"
    examples.mkdir(exist_ok=True)
    for rule, uni in [("gap_reverse", "dow"), ("relative_volume", "thematic")]:
        day = source[(source.rule == rule) & (source.universe == uni)].signal_date.max()
        f, roster, _ = archived_panel(
            THEMES if uni == "thematic" else members(day), day
        )
        roster["source"] = (
            "Phase III dated Dow membership"
            if uni == "dow"
            else "Locked four-company thematic case roster"
        )
        f.to_csv(examples / (rule + ".csv"), index=False)
        (examples / (rule + "_roster.json")).write_text(
            json.dumps(roster, indent=2) + "\n"
        )
        sc = scan(pd.read_csv(examples / (rule + ".csv")), roster, day, rule)
        assert (
            sc["candidate"]
            == source[
                (source.universe == uni)
                & (source.rule == rule)
                & (source.signal_date == day)
            ]["first"].item()
        )
        (examples / (rule + "_replay.json")).write_text(json.dumps(sc, indent=2) + "\n")
    keys = ["universe", "rule", "capital", "mode", "window"]
    c = pd.read_csv(OUT / "equity_curves.csv.gz", parse_dates=["date"])
    final = c.groupby(keys).nav.last()
    book = a.set_index(keys)
    assert np.allclose(final, book.end_nav.reindex(final.index))
    t = pd.read_csv(OUT / "trades.csv.gz")
    gains = t.groupby(keys).basket_net.sum().reindex(book.index, fill_value=0)
    assert np.allclose(gains, book.net_profit, atol=0.0001)
    u = c.query(
        'capital==290 and window=="holdout" and universe=="thematic" and rule=="relative_volume"'
    )
    fig, (ax, bx) = plt.subplots(
        1,
        2,
        figsize=(10, 4.1),
        gridspec_kw={"width_ratios": [1.65, 1]},
        layout="constrained",
    )
    for mode, label, color in [
        ("low_fee", "Relative volume · US fee model", "#126758"),
        ("cash", "Relative volume · cost reserve", "#a54538"),
    ]:
        z = u[u["mode"] == mode]
        ax.plot(z.date, z.nav, label=label, color=color, lw=1.8)
    z = bars("SPY").loc["2024-01-01":END]
    ax.plot(
        z.index,
        290 * z.close / z.open.iloc[0],
        color="#68778a",
        lw=1,
        label="SPY · fractional index comparison",
    )
    ax.axhline(290, c="0.55", ls=":", lw=1)
    ax.set_title("Growth of a simulated $290", loc="left")
    ax.yaxis.set_major_formatter(StrMethodFormatter("${x:,.0f}"))
    ax.legend(fontsize=8, frameon=False)
    ax.tick_params(axis="x", rotation=24)
    contrib = pd.read_csv(OUT / "volume_contributions.csv").sort_values("profit")
    bx.barh(
        contrib.symbol,
        contrib.profit,
        color=["#a54538" if v < 0 else "#126758" for v in contrib.profit],
    )
    bx.axvline(0, color="0.6", lw=1)
    bx.set_title("Profit by stock · US fee model", loc="left")
    bx.xaxis.set_major_formatter(StrMethodFormatter("${x:,.0f}"))
    for p in (ax, bx):
        p.spines[["top", "right"]].set_visible(False)
        p.grid(axis="y" if p == ax else "x", color="0.92")
        p.set_axisbelow(True)
    fig.savefig(base / "relative-volume.png", dpi=160)
    plt.close(fig)
    rep = pd.read_csv(OUT / "prior_leaderboard.csv", low_memory=False)
    d = hist[hist.capital.eq(290) & hist.universe.eq("dow")]
    daily_table = []
    for rule, label in LABELS.items():
        b = d[(d.rule == rule) & (d.cost_case == "US schedule")].iloc[0]
        stress = d[(d.rule == rule) & (d.cost_case == "reserve")].iloc[0]
        daily_table.append(
            [
                label,
                money(b.net_profit),
                money(stress.net_profit),
                int(b.round_trips),
                f"{100 * b.max_drawdown:.1f}%",
            ]
        )
    th = a.query(
        'capital==290 and window=="holdout" and universe=="thematic" and rule=="relative_volume"'
    )
    lr = th[th["mode"] == "low_fee"].iloc[0]
    sr = th[th["mode"] == "cash"].iloc[0]
    j = joint.query(
        'universe=="thematic" and rule=="relative_volume" and capital==290 and mode=="low_fee"'
    ).iloc[0]
    sen = pd.read_csv(OUT / "volume_sensitivity.csv")
    via = sen[sen.omitted == "IONQ"].iloc[0]
    amt = contrib[contrib.symbol == "IONQ"].iloc[0]
    gr = d[(d.rule == "gap_reverse") & (d.cost_case == "US schedule")].iloc[0]
    chosen = hist.query(
        'window=="holdout" and cost_case=="US schedule" and execution_tier==1'
    )
    account = []
    for n, g in chosen.groupby("capital"):
        best = g[g.universe == "dow"].nlargest(1, "net_profit").iloc[0]
        vol = g[(g.universe == "thematic") & (g.rule == "relative_volume")].iloc[0]
        stress = hist[
            (hist.universe == "thematic")
            & (hist.capital == n)
            & (hist.rule == "relative_volume")
            & (hist.cost_case == "reserve")
        ].iloc[0]
        account.append(
            [
                f"${n:,}",
                LABELS[best.rule],
                money(best.net_profit),
                money(vol.net_profit),
                money(stress.net_profit),
            ]
        )
    ins = pd.read_csv(OUT / "instrument_results.csv")
    ii = ins.query(
        'universe=="dow" and rule=="gap_reverse" and capital==290'
    ).set_index("mode")
    ff = (
        pd.read_csv(OUT / "funded_benchmarks.csv")
        .query("capital==290 and fractional and low_fee")
        .set_index("symbol")
    )
    selector = (
        pd.read_csv(OUT / "walk_forward_selection.csv")
        .query("capital==290 and low_fee and year==2026")
        .end_nav.item()
    )
    reptext = f"""# Aggressive individual-stock trading research

**The clearest lead for paper observation is a three-session relative-volume rule in AMD, COIN, IONQ and RIOT.** In the historical January 2, 2024 through November 30, 2026 window, a hypothetical $290 grew to ${lr.end_nav:.2f} with the US fee model. It fell to ${sr.end_nav:.2f} with the existing Equity cost reserve. IonQ contributed {money(amt.profit)} of the {money(lr.net_profit)} gain. Excluding IonQ and rerunning the entire selection and cash ledger produced {money(via.net_profit)}. A shared correction across the daily rules, universes, account sizes and fee assumptions gave this $290 result an adjusted p-value of {j.corrected_p:.4f}. The record supports measuring actual spreads and future signals. It does not support allocating capital.

![Growth of $290 and contribution by company](relative-volume.png)

The rule buys the strongest eligible name whose completed daily volume exceeds twice its prior 20-session median and whose return is positive. It enters the following regular open and exits on the third close, or the next open after an 8% adverse close mark. The four companies were chosen retrospectively as industry examples from contemporaneous sources. The source universe for the principal statistical test was the dated Dow instead. Among its ten most volatile eligible stocks, the same volume rule earned only {money(d[(d.rule == "relative_volume") & (d.cost_case == "US schedule")].net_profit.iloc[0])} at $290 with the US fee model. [Volume and fee sensitivity](results/volume_sensitivity.csv) · [Stock-level contributions](results/volume_contributions.csv) · [Joint inference](results/joint_daily_inference.csv)

## What $290 earned or lost

Daily tests cover 731 sessions from January 2, 2024 through November 30, 2026. The final two rows cover October 9 through November 30, 2026 using actual five-minute bars. The dollar columns show net gains and losses of separate whole-share accounts. The trade counts and drawdowns use the US fee model. Short and paired rows assume locates. Enforcing the actual account’s unverified short availability yielded zero trades and zero profit for those rules.

{tbl(["Rule", "US fee model", "Equity reserve", "Round trips", "Max drawdown"], daily_table)}

Within the dated Dow, gap reversal led the lower-fee $290 cash simulations at {money(gr.net_profit)} and a {gr.max_drawdown:.1%} drawdown. It lost money at all three larger account sizes. The comparable fractional buy-and-hold simulations earned {money(ff.loc["SPY", "profit"])} in SPY and {money(ff.loc["QQQ", "profit"])} in QQQ. Neither ETF permitted a whole-share purchase with $290 on the starting date. The same-stock buy-and-hold basket for the four-name volume study returned 69.87% before trading costs. Its signed-exposure-matched SPY control returned {lr.matched_spy:.2%}. This control matches exposure dollars and trade clocks. Differences can also reflect stock beta, sector, volatility and concentration. [Benchmarks](results/benchmarks.csv) · [Whole and fractional benchmark accounts](results/funded_benchmarks.csv) · [Same-stock histories](results/underlying_buy_hold.csv)

## Account size and instruments

{tbl(["Starting cash", "Best Dow cash rule, US fees", "Dow profit", "Four-name volume, US fees", "Four-name volume, reserve"], account)}

Every cash simulation starts with its stated capital fully settled. The December 3 account audit verified a settled-funding floor below the hypothetical $290 starting balance. Its short and incremental borrowing capacity were zero. The other balances are hypothetical. They do not establish broker permission. Fractional routes use 0.0001-share precision and a $5 minimum buy. The live adapter had whole-share evidence only. Moomoo removed day-trade counting in June 2026 and applies intraday margin monitoring to margin accounts. This study modeled cash settlement for ordinary purchases and separate, hypothetical borrowing. [Broker verification](../pilot-policy-20261203.local/REVIEW.md) · [Fractional rules](https://www.moomoo.com/us/support/topic4_480) · [Moomoo intraday rules](https://www.moomoo.com/us/support/topic4_5.)

The instrument comparison starts from a common signal clock generated in the $25,000 reference account, then funds each route independently at each balance. On the $290 Dow gap-reversal clock, ordinary shares earned {money(ii.loc["ordinary", "profit"])}, a modeled 30-day long call {money(ii.loc["long_option_30d", "profit"])}, and a modeled 30-day call debit spread {money(ii.loc["vertical_30d", "profit"])}. These different reference clocks explain differences from the independently sized $290 strategy table. Actual NVDL, NVDD, CONL and CONI prices are used only during available history of their underlying signals. Both costs and outcomes are paired with the corresponding ordinary or short underlying on product-available dates. Buying an inverse fund on a bullish signal is an opposite-direction diagnostic. Daily reset and expense effects are present in product returns. Synthetic options use entry-time trailing volatility, a 100-share multiplier, integer contracts, explicit spreads, fees and expiry. Historical option NBBOs, exercise funding, American assignment and locates were unavailable. A theoretical payoff is not a broker-executable result. [Instrument results](results/instrument_results.csv) · [Instrument ticket ledger](results/instrument_tickets.csv.gz) · [Fund sponsor](https://graniteshares.com/etfs/nvdl/)

The stock books test 1×, 1.5× and 2× gross exposure. A 50% overnight fall exhausts $290 invested at 2× before costs. A 100% rally against a 2× short creates a $290 deficit. The model checks maintenance at marked closes and executes a required reduction at the next open. A real broker can act sooner or liquidate at a worse price. Fixed financing is 9% annually on debit and the short fee is 10% annually, stressed to 50%. They are assumed rates. [Leverage and account comparisons](results/leaderboard.csv) · [Liquidation scenarios](results/liquidation_scenarios.csv)

## Evidence and scope

The primary universe derives from the 30-name historical Dow and implements all four dated replacements in the frozen registry. It retains removals, including subsequently acquired Walgreens. For passive comparison after its acquisition the calculation uses confirmed cash of $11.45 per share and gives its nontransferable contingent right zero value. Each close selects the ten most volatile constituents passing a $5 share price and $10 million trailing median dollar-volume floor. ATR, relative volume, beta, momentum and gaps are calculated using contemporaneously available bars. Daily histories use split-reconstructed share prices for sizing and dividend-adjusted marks for economic returns. Reinvested distributions and fractional entitlements across corporate actions are approximations. The primary pool represents liquid large caps. It does not resolve all-exchange survivorship for microcaps, failed miners or bankrupt SPACs. The four-name thematic study supports company cases only. [Dated universe](results/universe.csv.gz) · [Walgreens closing terms](https://www.sec.gov/Archives/edgar/data/1618921/000119312525190603/d87240dex991.htm) · [Quantum ETF disclosure](https://www.sec.gov/Archives/edgar/data/1540305/000114554922035453/qtum.htm) · [Crypto fund disclosure](https://www.sec.gov/Archives/edgar/data/1452937/000121390022078442/s145723_ncsrs.htm)

The rules were committed before return calculation at `a22c5bd4`. January 2021 onward supplies overlapping historical development. The fixed rules use 2022–23 for historical validation and 2024, 2025 and 2026 through November as chronological evaluation folds. The thematic sample begins in 2023. All these market periods have been examined previously in Equity. A separate expanding-window selector removes the final ten training sessions before each test year, includes cash and funds the next year at prior terminal NAV. At $290 it selected cash every year with the reserve and ended at ${selector:.2f} with the US fee approximation. The principal daily family test uses a shared 20-session circular block bootstrap, 1,999 draws and a maximum statistic against signed-exposure-matched SPY. Intraday results cover a short, separate window and use observed five-minute trades as bar proxies. A completed close triggers the following bar open. VWAP is volume-weighted typical price from bars. The November 27 half-day had missing closing bars. Where needed, the observed daily closing price supplied the exit or control mark. Full-depth execution, spread history and price improvement remain unverified. Daily drawdown omits within-session troughs. [Walk-forward selections](results/walk_forward_selection.csv) · [Inference](results/inference_low_fee.csv) · [Missing intraday observations](results/intraday_missing.csv)

The US fee approximation assumes zero commission and platform fees, modeled regulatory charges and 10 basis points per side for spread and slippage. The Equity reserve adds $2.02 plus $0.05 per share or fractional unit rounded up on each side. Applying today's schedules to past observations is a deployment sensitivity. Cash earns zero. Sale proceeds remain unavailable through T+2 before May 28, 2024 and T+1 afterward, allowing for non-settlement banking holidays. Opening sizing uses the bar price and cancels unaffordable tickets. Actual fills at that price are uncertain. Each basket is atomic in simulation. A financing or borrow indication cannot guarantee both sides of a pair. No configuration was optimized on its ending dollars. [Moomoo fee schedule](https://www.moomoo.com/us/pricing) · [Settlement transition](https://www.moomoo.com/us/support/topic4_494)

## Earlier Equity research

The consolidated ledger contains {len(rep):,} source-result and registration rows across Phases I–VI. Variants, dates, cost stresses, overlapping slices and synthetic engineering cases retain their source identities. Each record links to its file and row or group. Missing metrics are blank when their source does not support them. Return-only rows include a separate normalized $100,000 profit column. Japan retains yen for funded portfolios. A score or a forward return on an overlapping cohort cannot establish funded starting capital, win rate or profit factor. The compact index selects one representative row per phase and identifier by source priority without using its return. The complete ledger retains every imported variation. [Consolidated prior leaderboard](results/prior_leaderboard.csv) · [Compact strategy index](results/prior_strategy_index.csv) · [Source and implementation inventory](results/prior_source_inventory.csv)

Earlier aggressive stock tests included the eight-bank momentum, profitability, hybrid, beta-neutral and spread rules in Phase II. Phase III tested Dow momentum and residual variants, deterioration spreads, bank-pair distance selection at three z thresholds, SEC filing long and long/short reactions, and quarterly-filing drift. Phase IV evaluated distribution-yield selection and sector explanations. Phase V compared stock ranks at different horizons, thirteen entry/exit methods and funded portfolio construction. Phase VI registered five shadow portfolios and ran replay and synthetic risk fixtures. Those fixtures supply no historical stock alpha. This study changes the clocks, selection pool or economic hypothesis where it overlaps. Opening-range/VWAP entries, completed-volume spikes, daily gaps, short-horizon residual reversals and actual single-stock leveraged-fund paths specifically extend that coverage.

## Reproduction and further observation

The offline replay produced {len(a):,} account configurations, {len(t):,} simulated fill-leg records and {len(c):,} daily account marks. A round trip can contain two legs. The sums of realized basket profits reconcile to ending capital for every simulated account. The four-company volume rule merits timestamped paper observation to establish whether fresh signals persist outside IonQ and whether actual spreads preserve the apparent payoff. The dated Dow gap reversal is a secondary cost and sizing comparison. Neither qualifies for live deployment from this study. The deterministic scanner has been replayed on authentic historical signals. It uses a sealed daily panel, as-of roster and exchange-session evidence, requires no model inference, and has no order interface. The historical accounts contain zero prospective fills. The December 3 post-close watch is documented separately. [December 3 dated observation](december-03-observation.json) Existing pilot controls, frozen experiments and schedules keep their configured operation.

[Practical rankings](results/decision_rankings.csv) · [Failed and inconclusive tests](results/failed_experiments.csv) · [Monthly results](results/monthly.csv) · [Annual results](results/annual.csv) · [Equity curves](results/equity_curves.csv.gz) · [Individual trade logs](results/trades.csv.gz) · [Reproduction guide](../stock-trading-research/experiments/active_stocks/README.md)
"""
    (base / "REPORT.md").write_text(reptext)


if __name__ == "__main__":
    main()
