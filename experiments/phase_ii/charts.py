"""Static plots from actual simulated portfolio ledgers."""
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import PercentFormatter
import numpy as np
import pandas as pd

ROOT=Path(__file__).resolve().parent
COLORS={"equal":"#117f6a","trend":"#6f54a0","spy":"#355c83","tqqq":"#bd572a"}


def plot(root=ROOT/"results"):
    fig,axes=plt.subplots(1,2,figsize=(11,4.9),layout="constrained")
    for ax,period,label in zip(axes,["history","reserved"],["2011–25 · examined history","Jan–Nov 2026 · reserved observations"]):
        m=pd.read_csv(root/period/"metrics.csv",index_col="strategy")
        frontier=pd.read_csv(root/period/"pareto.csv").query("risk == 'max_drawdown' and on_frontier").sort_values("risk_value")
        ax.scatter(m.max_drawdown,m.cagr,color="#9cabb1",s=20,alpha=.7)
        ax.step(frontier.risk_value,frontier.cagr,where="post",lw=1,color="#8c9aa3",label="Observed frontier",zorder=1)
        for prefix in ("equal","trend"):
            sub=m.loc[[f"{prefix}_{suffix}" for suffix in ("1","125","15","2","3")]]
            ax.plot(sub.max_drawdown,sub.cagr,marker="o",ms=4.5,color=COLORS[prefix],lw=1.4,
                    label=("Equal weight" if prefix=="equal" else "Multi-horizon trend")+" · 1–3×")
        for k in ("spy","tqqq"):
            r=m.loc[k]
            ax.scatter(r.max_drawdown,r.cagr,marker="D",s=35,color=COLORS[k],label=k.upper(),zorder=5)
        ax.set_title(label,loc="left",fontsize=11)
        ax.set_xlabel("Maximum drawdown")
        ax.xaxis.set_major_formatter(PercentFormatter(1,decimals=0))
        ax.yaxis.set_major_formatter(PercentFormatter(1,decimals=0))
        ax.grid(color="#dde4e7",lw=.65)
        ax.set_axisbelow(True)
        ax.spines[["top","right"]].set_visible(False)
        ax.margins(x=.04,y=.11)
    axes[0].set_ylabel("Compound annual growth rate")
    axes[0].legend(loc="best",frameon=True,fontsize=8,facecolor="white",framealpha=.9)
    fig.suptitle("Return and drawdown across the ETF strategies",fontsize=16,fontweight="bold")
    fig.savefig(root/"frontier.png",dpi=160)
    plt.close(fig)
    fig,ax=plt.subplots(figsize=(9,4.4),layout="constrained")
    daily=pd.read_csv(root/"reserved"/"returns.csv.gz",index_col="date",parse_dates=True)
    fit=pd.read_csv(root/"reserved"/"risk_matched.csv")
    choices=fit[(fit.strategy.isin(["equal_15","trend_15"])) & (fit.matching_dimension=="volatility")].tenths.unique()
    if len(choices)!=1:
        raise ValueError("plot expects the published common prefit control")
    fitted=pd.read_csv(root/"reserved"/"matched_control_returns.csv.gz",index_col="date",parse_dates=True)
    daily["fitted"]=fitted[f"spy_{choices[0]}tenths"]
    for k,label,c in [("equal_15","Equal weight · 1.5×",COLORS["equal"]),
                      ("trend_15","Trend · 1.5×",COLORS["trend"]),
                      ("spy","SPY",COLORS["spy"]),("fitted",f"Fitted control · {choices[0]*10}% SPY",COLORS["tqqq"])]:
        ret=daily[k]
        wealth=pd.concat([pd.Series([1.],index=[pd.Timestamp("2025-12-31")]),(1+ret).cumprod()])
        ax.plot(wealth.index,wealth-1,lw=1.6,color=c,label=label)
    ax.set_title("Reserved period · cumulative net return",loc="left",fontsize=14,fontweight="bold")
    ax.yaxis.set_major_formatter(PercentFormatter(1,decimals=0));ax.grid(axis="y",lw=.6,color="#d9e2e5")
    ax.spines[["top","right"]].set_visible(False);ax.legend(ncols=2,frameon=False,fontsize=9)
    fig.savefig(root/"reserved_paths.png",dpi=150);plt.close(fig)


if __name__=="__main__":
    import argparse
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output",type=Path,default=ROOT/"results")
    plot(parser.parse_args().output)
