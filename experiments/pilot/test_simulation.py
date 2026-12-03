from decimal import Decimal as D
import unittest
from experiments.pilot import simulation as sim
from experiments.pilot.simulation_observation import public_symbol


class CashStartSimulationTests(unittest.TestCase):
    def test_share_sizing_includes_costs_and_floors(self):
        q = sim.largest_qty(D(290), D("28.50"), False)
        self.assertEqual(q, 10)
        self.assertLessEqual(sim.equity_cost(q, D("28.50")), 290)
        self.assertGreater(sim.equity_cost(q + 1, D("28.50")), 290)
        f = sim.largest_qty(D(290), D("672"), True)
        self.assertLessEqual(sim.equity_cost(f, D(672)), 290)
        self.assertGreater(sim.equity_cost(f + D(".0001"), D(672)), 290)
        self.assertEqual(sim.largest_qty(D(3), D(600), True), 0)
        self.assertEqual(sim.largest_qty(D(290), D(672), False), 0)

    def test_optimizer_selects_combination_and_reserves_every_ticket(self):
        p = {"BRBR": D(80), "SCHB": D(50), "CRM": D(1200)}
        lots = sim.best_integer_lots(p)
        expected = max(
            q * 80 + r * 50
            for q in range(5)
            for r in range(7)
            if sim.equity_cost(D(q), p["BRBR"]) + sim.equity_cost(D(r), p["SCHB"])
            <= 290
        )
        self.assertEqual(sum(n * p[k] for k, n in lots.items()), expected)
        self.assertEqual(expected, 280)
        self.assertEqual(sim.best_integer_lots({}), {})

    def test_alternatives_keep_cash_separate_and_model_leverage_reset(self):
        prices = {"QQQ": D(20), "TQQQ": D(20), "SQQQ": D(20)}
        a = sim.stock_case("fund", {"TQQQ": D(5)}, prices)
        b = sim.stock_case("inverse", {"SQQQ": D(5)}, prices)
        self.assertAlmostEqual(a["committed_usd"] + a["cash_left_usd"], 290)
        self.assertGreater(b["scenario_pnl_usd"]["down_10pct"], 0)
        self.assertLess(a["scenario_pnl_usd"]["down_10pct"], 0)
        self.assertLess(
            a["scenario_pnl_usd"]["two_day_reversal"], a["scenario_pnl_usd"]["flat"]
        )

    def test_unfunded_protection_and_debit_vertical(self):
        call = dict(
            kind="call",
            strike=20,
            expiry="2027-01-15",
            underlying="XYZ",
            multiplier=100,
            public_price=1.1,
        )
        put = dict(call, kind="put")
        high = dict(call, strike=25, public_price=0.50)
        v = sim.option_case("spread", D(21), [(call, 1), (high, -1)])
        self.assertEqual(v["one_package_max_loss_usd"], 72)
        self.assertEqual(v["holdings"]["packages"], "4")
        self.assertEqual(v["scenario_pnl_usd"]["down_10pct"], -288)
        h = sim.option_case("protective put", D(21), [(put, 1)], protected=True)
        self.assertEqual(h["holdings"]["packages"], "0")
        self.assertEqual(h["cash_left_usd"], 290)
        for change in (
            dict(expiry="2027-02-01"),
            dict(multiplier=10),
            dict(underlying="OTHER"),
            dict(public_price=2),
        ):
            with self.assertRaises(ValueError):
                sim.option_case("bad", D(21), [(call, 1), (dict(high, **change), -1)])

    def test_margin_and_short_costs_do_not_disguise_the_cash_requirement(self):
        m = sim.stock_case(
            "margin", {"BRBR": D(18)}, {"BRBR": D("19")}, mechanics="margin"
        )
        self.assertGreater(m["debit_usd"], 0)
        self.assertGreater(m["modeled_carry_30d_usd"], 0)
        s = sim.stock_case(
            "short", {"BRBR": D(-8)}, {"BRBR": D("19")}, mechanics="short"
        )
        self.assertEqual(s["maximum_loss"], "unbounded")
        self.assertLess(s["cash_left_usd"], 290)
        self.assertLess(s["scenario_pnl_usd"]["up_10pct"], 0)

    def test_public_option_occ_identity(self):
        base = {
            "expiry": "2027-01-15",
            "strike": 17.5,
            "kind": "call",
            "underlying": "XYZ",
        }
        self.assertEqual(public_symbol(base), "XYZ270115C00017500")
        with self.assertRaises(ValueError):
            public_symbol(dict(base, strike=17.5001))
