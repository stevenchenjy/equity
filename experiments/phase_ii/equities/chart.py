"""Render the fixed-cohort bank study from its exported daily ledgers."""
import argparse
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.ticker as mticker
import pandas as pd


def render(out):
    daily = pd.read_csv(out/"equity_curves.csv.gz",parse_dates=["date"])
    nav = daily.query("period=='examined'").pivot(index="date",columns="strategy",values="equity")
    colors = {"banks_profit":("#00786b","Two highest filing-based ratios"),
              "banks_equal":("#ae620f","All eight banks, equal weights"),
              "spy":("#526390","SPY"),
              "banks_neutral":("#855386","Factor-neutral momentum")}
    fig, (a,b) = plt.subplots(2,1,figsize=(9,6.2),sharex=True,gridspec_kw={"height_ratios":[1.35,1]})
    for key,(color,label) in colors.items():
        a.plot(nav.index,nav[key]/100000,color=color,label=label,linewidth=1.3)
        b.plot(nav.index,nav[key]/nav[key].cummax()-1,color=color,linewidth=1)
    a.set_ylabel("Growth of $1")
    b.set_ylabel("Drawdown")
    b.set_xlim(nav.index[0],nav.index[-1])
    ticks = pd.date_range("2019-01-01","2025-01-01",freq="YS")
    b.set_xticks(ticks, [str(t.year) for t in ticks])
    b.yaxis.set_major_formatter(mticker.PercentFormatter(1,decimals=0))
    for axis in (a,b):
        axis.grid(axis="y",alpha=0.22)
        axis.spines[["top","right"]].set_visible(False)
    a.legend(loc="upper left",fontsize=8,frameon=False)
    fig.suptitle("Stock selection in the eight US systemic banks named in 2015",ha="left",x=.095,fontsize=14)
    fig.subplots_adjust(hspace=.13,left=.095,right=.98,top=.91,bottom=.08)
    fig.savefig(out/"stock_selection.png",dpi=150)
    plt.close(fig)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output",type=Path,default=Path(__file__).resolve().parent/"results")
    render(parser.parse_args().output)
