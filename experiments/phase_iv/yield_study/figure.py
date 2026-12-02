import argparse
from pathlib import Path
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd
import numpy as np
from common import RESULTS, panel


def draw(out):
    tests = pd.read_csv(out / "primary_tests.csv").set_index("hypothesis")
    jp = panel(out / "japan_returns.csv.gz")
    fig, axs = plt.subplots(
        1,
        2,
        figsize=(12, 4.2),
        gridspec_kw={"width_ratios": [1, 1.35]},
        layout="constrained",
    )
    ax = axs[0]
    names = ["us_vw", "ex_us_vw", "japan_six"]
    label = [
        "US published sorts\n1927–2026",
        "Ex-US published sorts\n1975–2025",
        "Japanese securities\n2021–2026",
    ]
    for y, (n, color) in enumerate(zip(names, ["#7b8791", "#2d7969", "#294c77"])):
        row = tests.loc[n]
        m, l, h = 100 * row.annual_mean, 100 * row.ci_low, 100 * row.ci_high
        ax.errorbar(
            m, y, xerr=[[m - l], [h - m]], fmt="o", color=color, capsize=4, lw=2
        )
    ax.axvline(0, color="gray", lw=0.9)
    ax.set_yticks(range(3), label)
    ax.invert_yaxis()
    ax.set_xlabel("Annual arithmetic return difference (pp)")
    ax.set_title("Paired means and 95% block intervals", loc="left", fontsize=11)
    ax = axs[1]
    for key, lab, color in [
        ("jp_six", "Six highest yields", "#294c77"),
        ("jp_sector_match", "Sector-matched basket", "#2d7969"),
        ("jp_equal", "Equal 30", "#7b8791"),
    ]:
        scaled = pd.concat(
            [pd.Series({pd.Timestamp("2021-02-01"): 1.0}), (1 + jp[key]).cumprod()]
        )
        ax.plot(scaled.index, scaled, label=lab, color=color, lw=1.8)
    ax.set_title("Japanese security accounts after costs", loc="left", fontsize=11)
    ax.set_ylabel("Growth of ¥1")
    ax.legend(frameon=False, fontsize=8, loc="upper left")
    for a in axs:
        a.spines[["top", "right"]].set_visible(False)
        a.grid(alpha=0.17)
    fig.savefig(out / "yield_evidence.png", dpi=150)
    plt.close(fig)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--output", type=Path, default=RESULTS)
    draw(p.parse_args().output)
