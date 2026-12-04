"""Recover balances and closed-lot outcomes from original Phase III execution ledgers."""

from functools import lru_cache
import pandas as pd
from market import EX


@lru_cache(maxsize=None)
def table(path):
    return pd.read_csv(EX / path)


def enrich_common(result, source, row, carry):
    aliases = {
        "stock_filings": ("stocks", "filing_"),
        "stock_valuation": ("stocks", "valuation_"),
    }
    folder, prefix = aliases.get(source, (source, ""))
    root = f"phase_iii/{folder}/results/"
    is_carry = source == "rotation" and carry
    file = "carry_in_daily.csv.gz" if is_carry else prefix + "daily.csv.gz"
    df = table(root + file)
    g = df[
        (df.strategy == row.strategy) & df.date.between(row.start, row.end)
    ].sort_values("date")
    if len(g) != row.sessions or g.date.duplicated().any():
        return
    nav = "equity" if "equity" in g else "nav"
    ret = "daily_return" if "daily_return" in g else "net_return"
    start = g[nav].iloc[0] / (1 + g[ret].iloc[0])
    end = g[nav].iloc[-1]
    if abs((end / start - 1) - row.net_total) > 1e-7:
        return
    result.update(
        starting_capital=start,
        ending_capital=end,
        net_profit=end - start,
        execution_cost=g.transaction_cost.sum(),
        financing=g.financing_cost.sum(),
        borrow=g.borrow_cost.sum(),
    )
    lotfile = (
        "trade_lots.csv.gz" if source == "rotation" else prefix + "closed_lots.csv.gz"
    )
    if not is_carry and (EX / root / lotfile).exists():
        lots = table(root + lotfile)
        sub = lots[
            (lots.strategy == row.strategy) & lots.exit_date.between(row.start, row.end)
        ]
        if source == "rotation":
            sub = sub[
                sub.period == ("recent" if row.start >= "2026-01-01" else "history")
            ]
        pnl = sub.net_pnl
        result.update(
            trades=len(sub),
            win_rate=(pnl > 0).mean(),
            average_holding_days=sub.holding_days.mean(),
            profit_factor=pnl[pnl > 0].sum() / -pnl[pnl < 0].sum()
            if (pnl < 0).any()
            else None,
        )
