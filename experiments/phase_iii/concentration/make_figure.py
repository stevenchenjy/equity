"""Draw the frozen event from the verified dollar contributions and prior weights."""

import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd

p = Path(__file__).resolve().parent / "results"
a = pd.read_csv(p / "frozen_event_daily.csv", index_col="date", parse_dates=True)
fig, axes = plt.subplots(2, 1, figsize=(8.5, 6.0), sharex=True, layout="constrained")
colors = {"SPY": "#336D9B", "IEF": "#578F7F", "GLD": "#A57615"}
cumulative = a[[*colors, "nav_change"]].cumsum() / 1000
cumulative.loc[pd.Timestamp(json.loads((p / "event.json").read_text())["start"])] = 0.0
cumulative = cumulative.sort_index()
for s, c in colors.items():
    axes[0].plot(cumulative.index, cumulative[s], color=c, label=s, linewidth=1.7)
    axes[1].plot(a.index, 100 * a["open_weight_" + s], color=c, label=s, linewidth=1.5)
axes[0].plot(
    cumulative.index,
    cumulative.nav_change,
    color="#302F30",
    label="Portfolio net",
    linewidth=1.4,
    linestyle="--",
)
axes[0].set_ylabel("Cumulative P&L ($ thousands)")
axes[0].legend(loc="lower left", ncol=2, frameon=False)
axes[1].set_ylabel("Prior-close weight (%)")
axes[1].axhline(100 / 3, color="#999999", lw=0.8, linestyle=":")
axes[0].set_title(
    "Gold drove the January–November 2026 equal-weight drawdown",
    loc="left",
    fontsize=14,
)
for ax in axes:
    ax.grid(axis="y", alpha=0.22)
    ax.spines[["top", "right"]].set_visible(False)
fig.savefig(p / "gold_drawdown.png", dpi=150)
