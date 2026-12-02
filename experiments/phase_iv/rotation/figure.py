"""Plot observed wealth and reconciled 2026 dollar contributions."""

import argparse
from pathlib import Path
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import StrMethodFormatter
import pandas as pd

HERE = Path(__file__).resolve().parent


def draw(source, dest):
    returns = pd.read_csv(
        source / "annual_control_returns.csv.gz", index_col="date", parse_dates=True
    )
    totals = (
        pd.read_csv(source / "attribution.csv")
        .query("period=='recent'")
        .set_index("component")
    )
    fig, (ax, bx) = plt.subplots(
        1,
        2,
        figsize=(11, 4.5),
        gridspec_kw={"width_ratios": [1.12, 1]},
        layout="constrained",
    )
    for key, color, label in [
        ("frozen", "#153b52", "Frozen rotation"),
        ("risk_qqq", "#b34c32", "Prior-year volatility match"),
        ("net_qqq", "#69938d", "Prior-year net exposure match"),
    ]:
        wealth = (1 + returns[key]).cumprod()
        ax.plot(wealth.index, wealth, color=color, lw=1.6, label=label)
    ax.set(title="Growth of $1 from January 2012", ylabel="Funded portfolio value")
    ax.yaxis.set_major_formatter(StrMethodFormatter("${x:,.1f}"))
    ax.legend(loc="upper left", fontsize=8, frameon=False)
    labels = {
        "passive_at_allocation": "QQQ at 25.96%",
        "mean_directional_weight_difference": "Average directional weight",
        "directional_timing": "Varying directional weight",
        "extra_leverage": "Extra leveraged exposure",
        "fund_tracking": "ETF tracking vs daily ±3×",
        "cash_yield": "Cash interest",
        "execution_cost": "Execution costs",
    }
    values = totals.loc[list(labels), "points_on_initial_nav"]
    bx.barh(
        [labels[k] for k in values.index],
        values,
        color=["#268079" if v > 0 else "#b34c32" for v in values],
    )
    bx.invert_yaxis()
    bx.set(
        title="2026 return attribution",
        xlabel="Percentage points on opening capital",
        xlim=(-2.25, 7.4),
    )
    bx.axvline(0, color="#90989a", lw=0.8)
    for i, v in enumerate(values):
        bx.text(
            v + (0.08 if v >= 0 else -0.08),
            i,
            f"{v:+.2f}",
            ha="left" if v >= 0 else "right",
            va="center",
            fontsize=8,
        )
    for axis in [ax, bx]:
        axis.set_axisbelow(True)
        axis.grid(axis="y" if axis == ax else "x", alpha=0.16)
        for side in ["top", "right"]:
            axis.spines[side].set_visible(False)
    dest.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(dest, dpi=160, metadata={"Software": "Equity Phase IV"})
    plt.close(fig)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--source", type=Path, default=HERE / "results")
    p.add_argument("--out", type=Path, default=HERE / "results/attribution.png")
    args = p.parse_args()
    draw(args.source, args.out)
