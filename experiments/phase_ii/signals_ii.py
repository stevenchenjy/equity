"""Phase II ETF rules. Each complete row is a decision made at that session's close."""
import json
from pathlib import Path
import sys

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from multi_strategy.engine import simulate
from multi_strategy.strategies import evaluate_signals

GRID = {row['id']: row for row in json.loads((HERE / 'grid.json').read_text())}


def _clock(index, frequency):
    if frequency == 'daily':
        return np.ones(len(index), dtype=bool)
    periods = index.to_series().dt.to_period({'week': 'W-FRI', 'month': 'M'}[frequency])
    return periods.ne(periods.shift(1)).to_numpy()


def _base(prices, spec, kind):
    parent_kind = {'trend': 'multi_trend', 'equal': 'equal', 'hold': 'hold', 'cash': 'cash'}[kind]
    params = {**spec, 'kind': parent_kind, 'frequency': 'daily', 'leverage': 1.0}
    return evaluate_signals(prices, params)


def risk_weights(covariance, method):
    """Positive long-only risk budgets. ERC solves equal component variances."""
    cov = np.asarray(covariance, dtype=float)
    vol = np.sqrt(np.diag(cov))
    if not np.isfinite(cov).all() or (vol <= 0).any():
        raise ValueError('risk allocation requires a finite covariance and positive variances')
    if method == 'inverse_vol':
        x = 1.0 / vol
        return x / x.sum()
    if method != 'erc':
        raise ValueError(f'unknown risk allocation: {method}')
    # Solve y_i (correlation @ y)_i = 1 via coordinate descent in risk units.
    corr = cov / np.outer(vol, vol)
    y = np.ones(len(vol))
    for _ in range(300):
        for j in range(len(y)):
            cross = corr[j] @ y - y[j]
            y[j] = 2 / (np.hypot(cross, 2) + cross)
        contribution = y * (corr @ y)
        if np.max(np.abs(contribution - 1)) < 1e-8:
            x = y / vol
            return x / x.sum()
    raise ArithmeticError('equal risk contribution solver failed to converge')


def _trailing_covariances(returns, scheduled, spec):
    """Covariance for decision t uses only complete returns t-window through t-1."""
    window = spec['lookback']
    shrinkage = spec.get('shrinkage', 0)
    r = returns.to_numpy()
    for i in np.flatnonzero(scheduled):
        if i < window:
            continue
        prior = r[i-window:i]
        if not np.isfinite(prior).all():
            continue
        raw = np.atleast_2d(np.cov(prior.T, ddof=1))
        cov = (1-shrinkage) * raw + shrinkage * np.diag(np.diag(raw))
        # A 1% annualized instrument/sleeve volatility floor regularizes quiet histories.
        np.fill_diagonal(cov, np.maximum(np.diag(cov), 0.01**2 / 252))
        yield i, cov


def _allocation(prices, spec, scheduled):
    result = pd.DataFrame(np.nan, index=prices.index, columns=prices.columns)
    returns = prices.pct_change(fill_method=None)
    kind = spec['kind']
    if kind == 'vol_target':
        base = _base(prices, spec, spec['base']).to_numpy()
    for i, cov in _trailing_covariances(returns, scheduled, spec):
        if kind == 'vol_target':
            w = base[i]
            sigma = np.sqrt(252 * (w @ cov @ w))
            scale = min(spec['target_vol'] / sigma, spec['cap']) if sigma > 0 else 0
            result.iloc[i] = w * scale
        else:
            result.iloc[i] = risk_weights(cov, kind)
    return result


def _regime(prices, spec):
    market = prices['SPY']
    moving = market.rolling(spec['lookback']).mean()
    vol = market.pct_change(fill_method=None).rolling(spec['vol_window']).std() * np.sqrt(252)
    calm = vol <= spec['vol_threshold']
    favorable = (market > moving) & calm
    adverse = (market < moving) & ~calm
    result = _base(prices, spec, 'equal')
    if spec['kind'] == 'hedge':
        result['SPY'] -= adverse.astype(float) * spec['hedge_weight']
    else:
        scale = np.select([favorable, adverse], [spec['positive_leverage'], spec['adverse_leverage']], default=1.0)
        result = result.mul(scale, axis=0)
    result.loc[moving.isna() | vol.isna()] = np.nan
    return result


def _nasdaq(prices, spec):
    q = prices['QQQ']
    moving = q.rolling(spec['lookback']).mean()
    momentum = q.pct_change(spec['momentum_window'], fill_method=None)
    vol = q.pct_change(fill_method=None).rolling(spec['vol_window']).std() * np.sqrt(252)
    above = q > moving
    calm = vol <= spec['vol_threshold']
    result = pd.DataFrame(0.0, index=prices.index, columns=prices.columns)
    result['QQQ'] = above.astype(float)
    if spec['accelerate']:
        strong = above & (momentum > 0) & calm
        result.loc[strong, ['QQQ','TQQQ']] = [0.0,1.0]
    if spec['use_inverse']:
        stressed = (q < moving) & (momentum < 0) & ~calm
        result.loc[stressed, 'SQQQ'] = spec['inverse_weight']
    result.loc[moving.isna() | momentum.isna() | vol.isna()] = np.nan
    return result


def _sleeve_returns(prices, targets):
    """Reference account starting at the first valid decision. Zero cash rate by design."""
    series = pd.Series(np.nan, index=prices.index, dtype=float)
    valid = targets.dropna().index
    if len(valid) == 0:
        return series
    index = prices.loc[valid[0]:].index
    daily, _, _ = simulate(prices.loc[index], targets.loc[index], pd.Series(0.0,index=index),
                           {'max_gross':1.0, 'initial_margin':1.0})
    # First possible invested return follows the first next-close acquisition.
    series.loc[index[2:]] = daily.daily_return.iloc[2:]
    return series


def _combine(prices, spec, scheduled):
    names = spec['sleeves']
    targets = [build_signals(prices, GRID[name]) for name in names]
    common = [t.reindex(columns=prices.columns, fill_value=0.0) for t in targets]
    # All component sleeves make decisions on the same monthly schedule.
    components = np.stack([t.to_numpy() for t in common], axis=1)
    method = spec['method']
    if method == 'fixed':
        weights = np.full((len(prices), len(names)), 1 / len(names))
    else:
        reference = pd.concat([_sleeve_returns(prices[t.columns], t).rename(name)
                               for t,name in zip(targets,names)], axis=1)
        weights = np.full((len(prices), len(names)), np.nan)
        for i, cov in _trailing_covariances(reference, scheduled, spec):
            weights[i] = risk_weights(cov, method)
    net = (components * weights[:, :, None]).sum(axis=1)
    return pd.DataFrame(net, columns=prices.columns, index=prices.index)


def build_signals(prices, spec):
    """Return exactly spec['symbols'] in declared order; wholly absent rows mean hold."""
    if not isinstance(prices.index, pd.DatetimeIndex) or not prices.index.is_monotonic_increasing or prices.index.has_duplicates:
        raise ValueError('prices require unique increasing session dates')
    p = prices.loc[:, spec['symbols']]
    if (p <= 0).any().any() or np.isinf(p.to_numpy()).any():
        raise ValueError('available adjusted marks must be positive and finite')
    kind = spec['kind']
    scheduled = _clock(p.index, spec['frequency'])
    if kind in {'cash','hold','equal','trend'}:
        result = _base(p, spec, kind) * spec['leverage']
    elif kind in {'vol_target','inverse_vol','erc'}:
        result = _allocation(p, spec, scheduled)
    elif kind in {'regime','hedge'}:
        result = _regime(p, spec)
    elif kind == 'nasdaq':
        result = _nasdaq(p, spec)
    elif kind == 'cross_momentum':
        # 12-minus-1-month signal measured in trading sessions. Ties follow grid order.
        scores = p.shift(spec['skip']).div(p.shift(spec['lookback'])).sub(1)
        ranks = scores.rank(axis=1, method='first', ascending=False)
        result = ((ranks <= spec['top']) & (scores > 0)).astype(float) / spec['top']
        result.loc[scores.isna().any(axis=1)] = np.nan
    elif kind == 'combination':
        result = _combine(p, spec, scheduled)
    else:
        raise ValueError(f'unknown strategy kind: {kind}')
    result.loc[~scheduled | p.isna().any(axis=1) | result.isna().any(axis=1)] = np.nan
    return result
