"""Render a static drawdown comparison from verified holdout NAVs."""
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import PercentFormatter
import pandas as pd

HERE = Path(__file__).resolve().parent
NAMES = {"spy":"SPY", "tqqq":"TQQQ", "equal_weight":"Equal weight", "multi_trend":"Multi-horizon trend"}
COLORS = {"spy":"#254e79","tqqq":"#ad532b","equal_weight":"#157969","multi_trend":"#7256a8"}


def main():
    daily = pd.read_csv(HERE/"results/test/daily.csv.gz",usecols=["date","strategy","equity"],parse_dates=["date"])
    wealth = daily[daily.strategy.isin(NAMES)].pivot(index="date",columns="strategy",values="equity")
    fig, axes = plt.subplots(2,1,figsize=(10,6.6),sharex=True,layout="constrained")
    fig.get_layout_engine().set(w_pad=0.16,h_pad=0.12,hspace=.03)
    fig.suptitle("Two diversified portfolios reduced the depth of losses", x=.083,
                 horizontalalignment="left",fontsize=17,fontweight="bold",color="#1b3543")
    ax,dd = axes
    for key,name in NAMES.items():
        s = wealth[key]/wealth[key].iloc[0]
        ax.plot(s.index,s,label=name,color=COLORS[key],lw=1.55)
        dd.plot(s.index,s/s.cummax()-1,color=COLORS[key],lw=1.3)
    ax.set_yscale("log")
    ax.set_yticks([1,2,4,8,12],labels=["1×","2×","4×","8×","12×"])
    ax.minorticks_off()
    ax.set_title("Growth of starting capital  ·  logarithmic scale",loc="left",fontsize=11)
    ax.legend(loc="upper left",ncols=2,frameon=False,fontsize=9.5)
    dd.set_title("Decline from the previous portfolio high",loc="left",fontsize=11)
    dd.set_ylim(-.9,.03)
    dd.yaxis.set_major_formatter(PercentFormatter(1))
    dd.set_yticks([-.8,-.6,-.4,-.2,0])
    dd.set_xlabel("Historical holdout, December 31, 2018 cash anchor through December 31, 2025")
    for panel in axes:
        panel.grid(axis="y",color="#dae1e4",lw=.7)
        panel.spines[["top","right","left"]].set_visible(False)
        panel.spines["bottom"].set_color("#bccad0")
        panel.tick_params(length=0,pad=6,labelcolor="#394c56")
        panel.margins(x=.005)
        panel.set_axisbelow(True)
    fig.savefig(HERE/"results"/"holdout.png",dpi=150,facecolor="white")
    plt.close(fig)


if __name__ == "__main__":
    main()
