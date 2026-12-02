"""Render the return and earnings forecasts from their saved tables."""

import argparse
from pathlib import Path
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from inputs import HERE
from panel import HORIZONS


def render(path):
    returns = pd.read_csv(path / "return_horizons.csv", dtype={"horizon": str})
    both = returns[returns.model == "both"].set_index("horizon").loc[list(HORIZONS)]
    earnings = pd.read_csv(path / "company_horizons.csv")
    next_q = (
        earnings[(earnings.target == "quarter") & (earnings.within_sessions == "next")]
        .set_index("model")
        .loc[["fund", "quant", "both"]]
    )
    fig, axes = plt.subplots(
        1, 2, figsize=(10.8, 5.0), gridspec_kw={"width_ratios": [1.4, 1]}
    )
    ax = axes[0]
    ys = np.arange(len(both))
    x = both.top6_vs_base.to_numpy() * 100
    ax.hlines(
        ys,
        both.top6_vs_base_lo * 100,
        both.top6_vs_base_hi * 100,
        color="#6389a0",
        linewidth=2,
    )
    ax.scatter(x, ys, color="#174760", zorder=3)
    ax.set_yticks(ys, ["Open–close", "1", "5", "10", "20", "60", "126", "252"])
    ax.invert_yaxis()
    ax.set_ylabel("Holding period (sessions)")
    ax.set_xlabel("Top-six return difference (percentage points)")
    ax.set_title(
        "Adding both composites to baseline", loc="left", weight="bold", fontsize=12
    )
    ax = axes[1]
    ys = np.arange(3)
    # Errors are squared ratios. Scaling by 10⁶ gives squared units of 0.1 percentage points.
    ax.hlines(
        ys,
        next_q.mse_gain_lo * 1e6,
        next_q.mse_gain_hi * 1e6,
        color="#6389a0",
        linewidth=2,
    )
    ax.scatter(next_q.average_paired_mse_gain * 1e6, ys, color="#174760", zorder=3)
    ax.set_yticks(ys, ["Fundamental", "Quantitative", "Both"])
    ax.set_ylim(2.6, -0.6)
    ax.set_xlabel("Reduction in mean squared error (×10⁻⁶)")
    ax.set_title(
        "Forecasting the next quarterly filing", loc="left", weight="bold", fontsize=12
    )
    for ax in axes:
        ax.axvline(0, color="#8b6652", lw=1)
        ax.grid(axis="x", color="#e7ebed")
        for side in ["top", "right", "left"]:
            ax.spines[side].set_visible(False)
        ax.spines["bottom"].set_color("#b3bfc6")
    fig.text(
        0.10,
        0.025,
        "Circles show historical out-of-time estimates. Lines show 95% calendar-block intervals. Both panels favor positive values.",
        fontsize=9,
        color="#42515b",
    )
    fig.subplots_adjust(left=0.12, right=0.97, bottom=0.21, top=0.88, wspace=0.39)
    fig.savefig(path / "horizon_comparison.png", dpi=160)
    plt.close(fig)


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--out", type=Path, default=HERE / "results")
    render(cli.parse_args().out)
