"""Visualize eligibility and equal-opening-delta gap outcomes from the offline simulator."""

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import PercentFormatter
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent


def plot(out):
    data = pd.read_csv(out / "scenarios.csv")
    names = {
        "ordinary_long": "Ordinary shares",
        "fund_3x": "3× fund",
        "long_call": "Long call",
        "call_vertical": "Call spread",
        "protective_put": "Shares + put",
    }
    flat = data[data.path.eq("flat")].pivot(
        index="method", columns="capital", values="entry_net_delta"
    )
    shocks = data[data.capital.eq(100000)].pivot(
        index="method", columns="path", values="terminal_return"
    )
    fig, (left, right) = plt.subplots(
        1,
        2,
        figsize=(11, 4.5),
        layout="constrained",
        gridspec_kw={"width_ratios": [1, 1.13]},
    )
    values = flat.loc[list(names)].to_numpy()
    left.imshow(values, vmin=0, vmax=0.8, cmap="Blues", aspect="auto")
    for (i, j), value in np.ndenumerate(values):
        left.text(
            j,
            i,
            f"{value:.1%}",
            ha="center",
            va="center",
            color="white" if value > 0.45 else "#263746",
        )
    left.set_xticks(range(4), ["$1k", "$5k", "$25k", "$100k"])
    left.set_yticks(range(len(names)), list(names.values()))
    left.set_xlabel("Starting capital")
    left.set_title("Opening delta as a share of NAV", loc="left", fontsize=12)
    y = np.arange(len(names))
    for p, label, offset, color in [
        ("crash50", "50% underlying gap down", -0.16, "#ad5537"),
        ("whipsaw", "Whipsaw ending flat", 0.16, "#237766"),
    ]:
        right.barh(
            y + offset,
            shocks.loc[list(names), p],
            height=0.26,
            color=color,
            label=label,
        )
    right.axvline(0, color="#394552", linewidth=0.8)
    right.set_yticks(y, list(names.values()))
    right.invert_yaxis()
    right.set_xticks([-0.4, -0.3, -0.2, -0.1, 0])
    right.xaxis.set_major_formatter(PercentFormatter(1, decimals=0))
    right.set_xlabel("Net portfolio return")
    right.set_title("Terminal outcomes at $100,000", loc="left", fontsize=12)
    right.legend(frameon=False, fontsize=9, loc="lower left")
    fig.suptitle(
        "The same bullish delta budget can produce different losses",
        fontsize=14,
        fontweight="bold",
    )
    fig.savefig(out / "delta_and_gap.png", dpi=150)
    plt.close(fig)


if __name__ == "__main__":
    plot(ROOT / "results")
