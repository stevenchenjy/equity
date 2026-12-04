import json
import unittest
import numpy as np
import pandas as pd
from engine import Market, simulate, quantity, cost, settlement, settlement_index
from instruments import option_value, premium
from market import THEMES, bars, members, HERE, file_for, digest, OUT
from scan import scan, archived_panel
from study import inference


class ResearchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dates = pd.bdate_range("2024-01-02", periods=14)
        d = pd.DataFrame(
            dict(
                open=10.0,
                close=10.0,
                raw_open=10.0,
                raw_close=10.0,
                unit=1.0,
                dollar_vol=2e8,
            ),
            index=cls.dates,
        )
        cls.frame = d

    def sim(self, rule, entries, *, stock=None, **kw):
        d = self.frame.copy() if stock is None else stock
        m = Market({"SPY": self.frame, "X": d})
        sig = {
            (self.dates[i], rule): (
                "X",
                "short" if rule == "deterioration_short" else "",
            )
            for i in entries
        }
        return simulate(m, sig, {}, rule, 100, self.dates[0], self.dates[-1], **kw)

    def test_cash_and_delayed_fill(self):
        d, t, _ = self.sim("gap_reverse", [0], low_fee=True)
        self.assertEqual(t.entry_date.iloc[0], self.dates[1])
        self.assertEqual(t.exit_date.iloc[0], self.dates[3])
        self.assertAlmostEqual(d.nav.iloc[-1] - 100, t.basket_net.sum())
        self.assertGreater(t.entry_cost.iloc[0], 0)

    def test_no_verified_borrow(self):
        _, t, r = self.sim("deterioration_short", [0], unavailable=True)
        self.assertTrue(t.empty)
        self.assertEqual(r["no verified short locate"], 1)

    def test_cash_wait_before_settlement_change(self):
        _, t, _ = self.sim("gap_reverse", list(range(14)), low_fee=True)
        self.assertGreaterEqual((t.entry_date.iloc[1] - t.exit_date.iloc[0]).days, 2)
        self.assertEqual(settlement(pd.Timestamp("2024-05-24")), 2)
        self.assertEqual(settlement(pd.Timestamp("2024-05-28")), 1)

    def test_bank_holidays(self):
        weekdays = pd.bdate_range("2026-11-10", periods=4)
        self.assertEqual(
            weekdays[settlement_index(weekdays, 0, 1)], pd.Timestamp("2026-11-12")
        )
        old = pd.bdate_range("2023-11-09", periods=4)
        self.assertEqual(old[settlement_index(old, 0, 1)], pd.Timestamp("2023-11-10"))

    def test_next_open_gap_loss(self):
        d = self.frame.copy()
        d.loc[self.dates[1], ["close", "raw_close"]] = 9.0
        d.loc[self.dates[2], ["open", "raw_open"]] = 5.0
        _, t, _ = self.sim("momentum", [0], stock=d)
        self.assertEqual(t.raw_exit.iloc[0], 5.0)
        self.assertEqual(t.exit_clock.iloc[0], "open")

    def test_fractional_minimum(self):
        self.assertEqual(quantity(4.5, 20, True, True), 0)
        for budget in [5.05, 290.0, 25000.0]:
            for px in [5.0, 13.77, 1234.5]:
                for frac in [True, False]:
                    for sell in [True, False]:
                        q = quantity(budget, px, frac, True, sell=sell)
                        if q:
                            self.assertLessEqual(
                                q * px + cost(q * px, q, sell, True), budget + 1e-9
                            )
                        self.assertAlmostEqual(
                            q * (10000 if frac else 1),
                            round(q * (10000 if frac else 1)),
                            places=6,
                        )

    def test_membership_and_split(self):
        self.assertIn("WBA", members("2024-02-23"))
        self.assertNotIn("WBA", members("2024-02-26"))
        self.assertNotIn("NVDA", members("2024-11-07"))
        self.assertIn("NVDA", members("2024-11-08"))
        d = bars("NVDA")
        self.assertAlmostEqual(
            d.loc["2024-06-07", "unit"] / d.loc["2024-06-10", "unit"], 10.0
        )

    def test_premiums_expiry(self):
        self.assertEqual(premium(80, 100, 0, 0.25, -1), 20)
        self.assertEqual(premium(120, 100, 0, 0.25, 1), 20)
        self.assertAlmostEqual(option_value(120, 100, 0, 0.25, 1, True, False), 500)
        self.assertAlmostEqual(option_value(80, 100, 0, 0.25, -1, True, False), 500)

    def test_flat_control(self):
        p = inference({"cash": np.zeros(90)})
        self.assertEqual(p.corrected_p.iloc[0], 1.0)

    def test_input_seals(self):
        for r in json.loads((HERE / "sources.json").read_text()):
            self.assertEqual(digest(file_for(r["symbol"], r["interval"])), r["sha256"])

    def test_scanner_clock_and_completeness(self):
        f, roster, day = archived_panel(THEMES, "2025-06-02")
        out = scan(f, roster, day, "relative_volume")
        expected = pd.read_csv(OUT / "daily_signals.csv.gz").query(
            'universe=="thematic" and rule=="relative_volume" and signal_date==@day'
        )
        self.assertEqual(
            out["candidate"], None if expected.empty else expected["first"].iloc[0]
        )
        with self.assertRaises(ValueError):
            scan(f.iloc[1:], roster, day, "relative_volume")
        with self.assertRaises(ValueError):
            scan(
                f,
                {**roster, "observed_at": "2025-06-02T09:31:00-04:00"},
                day,
                "relative_volume",
            )


if __name__ == "__main__":
    unittest.main()
