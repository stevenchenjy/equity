"""Theoretical single-expiry option scenarios. No market history or quotes."""
import csv
import json
import math
from pathlib import Path

HERE = Path(__file__).resolve().parent
GREEKS = ("delta_per_point", "gamma_per_point2", "vega_per_vol_point", "theta_per_day", "rho_per_rate_point")


def cdf(x):
    return math.erfc(-x / math.sqrt(2)) / 2


def put(spot, strike, days, iv, rate, dividend):
    """European put per index point. Intrinsic-only settlement at expiry."""
    if spot <= 0 or strike <= 0 or days < 0 or iv <= 0:
        raise ValueError("positive spot, strike, IV and nonnegative time required")
    if days == 0:
        return max(strike - spot, 0), (None,) * len(GREEKS)
    t = days / 365
    root_t = math.sqrt(t)
    df = math.exp(-rate * t)
    dq = math.exp(-dividend * t)
    d1 = (math.log(spot / strike) + (rate - dividend + iv ** 2 / 2) * t) / (iv * root_t)
    d2 = d1 - iv * root_t
    density = math.exp(-d1 ** 2 / 2) / math.sqrt(2 * math.pi)
    mid = strike * df * cdf(-d2) - spot * dq * cdf(-d1)
    delta = -dq * cdf(-d1)
    gamma = dq * density / (spot * iv * root_t)
    vega = spot * dq * density * root_t / 100
    theta = (-spot * dq * density * iv / (2 * root_t) + rate * strike * df * cdf(-d2)
             - dividend * spot * dq * cdf(-d1)) / 365
    rho = -strike * t * df * cdf(-d2) / 100
    return max(mid, 0), (delta, gamma, vega, theta, rho)


def quote(mid, cfg):
    gap = max(cfg['min_half_spread_points'], mid * cfg['half_spread_fraction'])
    return max(0, mid - gap), mid + gap


def packages(cfg):
    high, low, size = cfg['high_strike'], cfg['low_strike'], cfg['multiplier']
    return {'unhedged': (size, []), 'protective_put': (size, [(high, 1)]),
            'bear_put_spread': (0, [(high, 1), (low, -1)])}


def valuation(cfg, name, spot, remaining, iv, entry=False):
    units, legs = packages(cfg)[name]
    size = cfg['multiplier']
    value = spot * units
    sensitivities = [units, 0.0, 0.0, 0.0, 0.0]
    leg_rows = []
    for strike, side in legs:
        mid, greeks = put(spot, strike, remaining, iv, cfg['rate'], cfg['dividend_yield'])
        bid, ask = quote(mid, cfg)
        price = (ask if side > 0 else bid) if entry else (bid if side > 0 else ask)
        if remaining:
            fee = cfg['fee_per_contract_usd']
            value += side * size * price + (fee if entry else -fee)
            sensitivities = [v + side * size * greek for v, greek in zip(sensitivities, greeks)]
        else:
            value += side * size * mid
        leg_rows.append(dict(package=name, put_strike=strike, signed_contracts=side,
                             model_mid=mid, assumed_bid=bid, assumed_ask=ask,
                             assumed_entry_price=price, multiplier=size))
    return value, sensitivities if remaining else [None] * len(GREEKS), leg_rows


def grid(cfg):
    rows, entries = [], []
    for name in packages(cfg):
        cost, _, legs = valuation(cfg, name, cfg['spot'], cfg['days'], cfg['initial_iv'], entry=True)
        entries.extend(legs)
        for age in cfg['elapsed_days']:
            left = cfg['days'] - age
            for shock in cfg['spot_shocks']:
                spot = cfg['spot'] * (1 + shock)
                for iv in (cfg['iv_levels'] if left else [cfg['initial_iv']]):
                    exit_value, greeks, _ = valuation(cfg, name, spot, left, iv)
                    rows.append(dict(package=name, elapsed_days=age, remaining_days=left, spot_shock=shock,
                                     spot=spot, iv_assumption=iv if left else None, entry_debit_usd=cost,
                                     exit_or_settlement_usd=exit_value, pnl_usd=exit_value-cost,
                                     **dict(zip(GREEKS, greeks))))
    return rows, entries


def chart(rows, cfg, output):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    from matplotlib.colors import TwoSlopeNorm
    import numpy as np

    names = ['protective_put', 'bear_put_spread']
    titles = ['Index exposure with a protective put', 'Bear put spread']
    fig, axes = plt.subplots(1, 2, figsize=(12, 4.2), layout='constrained')
    for ax, name, title in zip(axes, names, titles):
        data = {(r['spot_shock'], r['iv_assumption']): r['pnl_usd']/1000 for r in rows
                if r['package'] == name and r['elapsed_days'] == 15}
        shocks, ivs = cfg['spot_shocks'], cfg['iv_levels']
        values = np.array([[data[s, iv] for s in shocks] for iv in ivs])
        norm = TwoSlopeNorm(vmin=min(values.min(), -0.01), vcenter=0, vmax=max(values.max(), 0.01))
        ax.imshow(values, cmap='RdBu', norm=norm, aspect='auto', origin='lower')
        for y in range(len(ivs)):
            for x in range(len(shocks)):
                v = values[y, x]
                ax.text(x, y, f'{v:.1f}', ha='center', va='center',
                        color='white' if norm(v) < 0.19 or norm(v) > 0.81 else 'black', fontsize=9)
        ax.set_xticks(range(len(shocks)), [f'{s:.0%}' for s in shocks])
        ax.set_yticks(range(len(ivs)), [f'{v:.0%}' for v in ivs])
        ax.set(xlabel='Index move since entry', ylabel='Assumed annual volatility', title=title)
    fig.suptitle('Theoretical P&L after 15 days ($ thousands)', fontweight='bold')
    fig.savefig(output, dpi=150)
    plt.close(fig)


def main():
    cfg = json.loads((HERE / 'scenario.json').read_text())
    rows, entries = grid(cfg)
    for name, data in [('stress.csv', rows), ('entry_assumptions.csv', entries)]:
        with (HERE / name).open('w', newline='') as f:
            writer = csv.DictWriter(f, fieldnames=list(data[0]), lineterminator='\n')
            writer.writeheader()
            writer.writerows(data)
    chart(rows, cfg, HERE / 'stress.png')


if __name__ == '__main__':
    main()
