import json
import unittest

from model import HERE, grid, put, quote, valuation


class OptionScenarioTests(unittest.TestCase):
    def setUp(self):
        self.cfg = json.loads((HERE / 'scenario.json').read_text())

    def test_greeks_match_independent_finite_differences(self):
        s, k, d, iv, r, div = 4900, 4800, 30, .23, .03, .015
        def value(s=s, d=d, iv=iv, r=r):
            return put(s,k,d,iv,r,div)[0]
        _, gs = put(s,k,d,iv,r,div)
        h = .01
        checks = [(value(s=s+h)-value(s=s-h))/(2*h), (value(s=s+h)-2*value()+value(s=s-h))/h**2,
                  (value(iv=iv+1e-5)-value(iv=iv-1e-5))/(2e-5*100),
                  (value(d=d-h)-value(d=d+h))/(2*h),
                  (value(r=r+1e-5)-value(r=r-1e-5))/(2e-5*100)]
        for actual,expected in zip(gs,checks):
            self.assertAlmostEqual(actual,expected, places=5)

    def test_expiry_floors_caps_and_entry_spreads(self):
        cfg = self.cfg
        rows, _ = grid(cfg)
        caps = {row['package']:row['entry_debit_usd'] for row in rows}
        high, low, mult = cfg['high_strike'],cfg['low_strike'],cfg['multiplier']
        for spot in (3000,4475,4600,4750,5100):
            val, _, _ = valuation(cfg, 'protective_put',spot,0,.06)
            self.assertEqual(val,max(spot,high)*mult)
            val, _, _ = valuation(cfg,'bear_put_spread',spot,0,.99)
            self.assertEqual(val,(max(high-spot,0)-max(low-spot,0))*mult)
        self.assertGreater(caps['bear_put_spread'],0)
        self.assertLess(caps['bear_put_spread'],(high-low)*mult)
        same = [row for row in rows if row['elapsed_days']==0 and row['spot_shock']==0 and row['iv_assumption']==cfg['initial_iv']]
        self.assertTrue(all(row['pnl_usd'] < 0 for row in same if row['package'] != 'unhedged'))
        self.assertEqual(quote(0.001,cfg)[0],0)


if __name__ == '__main__':
    unittest.main()
