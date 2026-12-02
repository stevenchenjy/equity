"""Verify values transcribed into the two user-facing comparison tables."""
from pathlib import Path
import unittest

import pandas as pd


HERE = Path(__file__).resolve().parent


def report_table(heading):
    source = (HERE / 'REPORT.md').read_text().splitlines()
    header = next(i for i, line in enumerate(source) if line.startswith('| '+heading+' |'))
    rows = []
    for line in source[header+2:]:
        if not line.startswith('|'):
            break
        rows.append([cell.strip() for cell in line.strip('|').split('|')])
    return rows


def display(value, percent=True):
    if pd.isna(value):
        return '—'
    s = f'{100 * value:.2f}%' if percent else f'{value:.2f}'
    return s.replace('-', '−')


class PublishedTableTests(unittest.TestCase):
    def test_leverage_ladder_and_passive_controls(self):
        ids = {f'{title} {target}×': f'{family}_{suffix}'
               for title,family in [('Equal','equal'),('Trend','trend')]
               for target,suffix in [('1','1'),('1.25','125'),('1.5','15'),('2','2'),('3','3')]}
        ids.update({'Cash proxy':'cash', 'SPY':'spy', 'QQQ':'qqq', 'Actual TQQQ':'tqqq'})
        rows = report_table('Portfolio and target')
        self.assertEqual(len(rows),len(ids))
        self.assertEqual({r[0] for r in rows},set(ids))
        hist, reserved = [pd.read_csv(HERE/f'results/{part}/metrics.csv',index_col='strategy')
                          for part in ['history','reserved']]
        for label,*cells in rows:
            with self.subTest(strategy=label):
                h,r = hist.loc[ids[label]],reserved.loc[ids[label]]
                expected = [display(h.cagr),display(h.max_drawdown),display(h.sharpe,False),
                            display(r.total_return),display(r.max_drawdown)]
                self.assertEqual(cells,expected)

    def test_drawdown_bands_use_locked_choices_and_reserved_total_returns(self):
        labels = {'partial_equal_1_50':'Half equal weight, half cash',
                  'combo2_inverse_vol':'Inverse-volatility blend of equal weight and trend',
                  'trend_125':'Trend 1.25×','nasdaq_unlevered':'QQQ/cash trend','trend_2':'Trend 2×',
                  'qqq':'QQQ','trend_3':'Trend 3×','tqqq':'TQQQ'}
        hist = pd.read_csv(HERE/'results/history/budget_menu/expanded_bands.csv')
        reserved = pd.read_csv(HERE/'results/reserved/budget_menu/locked_bands.csv',dtype={'historical_band':str})
        rows = report_table('Historical drawdown band')
        self.assertEqual(len(rows),len(reserved))
        for visible,h,r in zip(rows,hist.itertuples(),reserved.itertuples(),strict=True):
            with self.subTest(band=r.historical_band):
                self.assertEqual(r.locked_choice,h.winner)
                if r.historical_band=='unconstrained':
                    self.assertTrue(pd.isna(h.band))
                    band = 'Unconstrained'
                else:
                    self.assertAlmostEqual(float(r.historical_band),h.band)
                    band = f'{100*h.band:.0f}%'
                self.assertEqual(visible,[band,labels[r.locked_choice],display(h.cagr),
                                          display(h.max_drawdown),display(r.reserved_total_return),
                                          display(r.reserved_max_drawdown)])


if __name__=='__main__':
    unittest.main()
