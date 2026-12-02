"""Publication figures from the reconciled simulation and influence tables."""

import argparse
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import PercentFormatter
import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent


def style(ax):
    ax.grid(axis="y", lw=0.6, color="#dbe1e4")
    ax.spines[["top", "right"]].set_visible(False)
    ax.set_axisbelow(True)


def render(root):
    path = HERE / "rotation/results"
    fig, axes = plt.subplots(1, 2, figsize=(11.5, 4.4), layout="constrained")
    returns = pd.read_csv(
        path / "recent_returns.csv.gz", index_col="date", parse_dates=True
    )
    colors = {
        "n126_scaled": "#176b63",
        "n200_scaled": "#be602e",
        "n252_scaled": "#626099",
        "control_scaled": "#556575",
    }
    labels = {
        "n126_scaled": "126 sessions",
        "n200_scaled": "200 sessions",
        "n252_scaled": "252 sessions",
        "control_scaled": "Static QQQ / cash",
    }
    for k in colors:
        ret = returns[k]
        nav = pd.concat(
            [pd.Series([1.0], index=[pd.Timestamp("2025-12-31")]), (1 + ret).cumprod()]
        )
        axes[0].plot(
            nav.index,
            nav - 1,
            label=labels[k],
            color=colors[k],
            lw=1.6,
            linestyle="--" if k == "n252_scaled" else "-",
        )
    axes[0].axvline(pd.Timestamp("2026-10-30"), lw=0.8, color="grey", linestyle=":")
    axes[0].annotate(
        "Oct 30",
        xy=(pd.Timestamp("2026-10-30"), 0.156),
        xytext=(-3, 0),
        textcoords="offset points",
        horizontalalignment="right",
        fontsize=8,
        color="#5c6870",
    )
    axes[0].set_title("Net cumulative return", loc="left")
    axes[0].tick_params(axis="x", labelrotation=25)
    axes[0].legend(fontsize=8, frameon=False)
    best = pd.read_csv(path / "best_days.csv").query("period=='recent'")
    for k in list(colors)[:3]:
        sub = best[best.strategy == k]
        axes[1].plot(
            [0, *sub.removed],
            [np.expm1(np.log1p(returns[k]).sum()), *sub.remaining_total],
            marker="o",
            ms=4,
            color=colors[k],
            label=labels[k],
            linestyle="--" if k == "n252_scaled" else "-",
        )
    axes[1].set_xticks([0, 1, 3, 5, 10])
    axes[1].set_xlabel("Number of each strategy’s best days removed")
    axes[1].axhline(0, lw=0.7, color="#68767c")
    axes[1].set_title("Return after removing top days", loc="left")
    for ax in axes:
        style(ax)
        ax.yaxis.set_major_formatter(PercentFormatter(1, decimals=0))
    axes[0].yaxis.set_major_formatter(PercentFormatter(1, decimals=1))
    fig.suptitle(
        "Nasdaq rotation at the frozen allocation · January–November 2026",
        fontsize=15,
        fontweight="bold",
    )
    root.mkdir(exist_ok=True, parents=True)
    fig.savefig(root / "rotation_influence.png", dpi=155)
    plt.close(fig)
    fig, axes = plt.subplots(1, 2, figsize=(11.2, 4.4), layout="constrained")
    for ax, period, title in zip(
        axes,
        ["observed_2022_25", "observed_2026"],
        ["2022–25", "January–November 2026"],
    ):
        m = pd.read_csv(root / period / "leaderboard.csv").set_index("strategy")
        f = (
            pd.read_csv(root / period / "frontier.csv")
            .query("risk=='max_drawdown' and on_frontier")
            .sort_values("risk_value")
        )
        ax.step(f.risk_value, f.cagr, where="post", color="#6a7e85", lw=0.9, zorder=1)
        for kind, c, marker, label in [
            ("market exposure", "#6a74ae", "o", "Market exposure"),
            ("defensive", "#248271", "s", "Defensive"),
            (
                "potential independent alpha",
                "#bd643c",
                "^",
                "Stock selection and spreads",
            ),
        ]:
            sel = m[m.role == kind]
            ax.scatter(
                sel.max_drawdown,
                sel.cagr,
                s=28,
                marker=marker,
                color=c,
                alpha=0.85,
                label=label,
            )
        for k, label in [
            ("n126_scaled", "126 scaled"),
            ("stock_distribution_yield", "Stock yield"),
        ]:
            row = m.loc[k]
            ax.annotate(
                label,
                (row.max_drawdown, row.cagr),
                xytext=(6, 4 if k == "stock_distribution_yield" else -11),
                textcoords="offset points",
                fontsize=8,
            )
        ax.set_title(title, loc="left", fontsize=12)
        ax.set_xlabel("Maximum drawdown")
        ax.xaxis.set_major_formatter(PercentFormatter(1, decimals=0))
        ax.yaxis.set_major_formatter(PercentFormatter(1, decimals=0))
        ax.margins(x=0.07, y=0.2)
        style(ax)
    axes[0].set_ylabel("Compound annual growth rate")
    axes[0].legend(fontsize=8, frameon=False, loc="best")
    fig.suptitle(
        f"Growth and drawdown across {len(m)} comparable accounts",
        fontsize=15,
        fontweight="bold",
    )
    fig.savefig(root / "frontiers.png", dpi=155)
    plt.close(fig)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=HERE / "results")
    render(parser.parse_args().out)
