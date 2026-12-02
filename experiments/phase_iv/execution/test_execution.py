import json
import unittest
from dataclasses import replace

import numpy as np
import pandas as pd

from ledger import Instrument, Leg, MockBroker, Order, Quote
from study import CAL, INSTR, HERE, SPEC, BULL, panel, simulate_case

A = Instrument("A", "A")
B = Instrument("B", "B")
D = CAL[:6]


def quote(day, p=100.0, **kw):
    return replace(Quote(day, p, p, p, 10000, p, 1, 1000), **kw)


class MockTests(unittest.TestCase):
    def test_prior_decision_gap_fill_tplus1_and_cash_reuse(self):
        broker = MockBroker([A, B], D, 1001.0, rate=0)
        broker.advance(D[0], {"A": quote(D[0])})
        ticket = Order("buy", D[0], (Leg("A", 10),))
        broker.submit(ticket)
        broker.submit(ticket)
        broker.advance(D[1], {"A": quote(D[1], 99.0)})
        self.assertEqual(broker.positions["A"], 10)
        self.assertEqual(broker.daily[-1]["settled"], 1001.0)
        self.assertAlmostEqual(broker.daily[-1]["unsettled"], -990.099)
        self.assertAlmostEqual(broker.daily[-1]["nav"], 1000.901)
        broker.submit(Order("swap", D[1], (Leg("A", -10), Leg("B", 9))))
        broker.advance(D[2], {"A": quote(D[2]), "B": quote(D[2])})
        self.assertEqual(broker.events[-1]["reason"], "insufficient settled cash")
        self.assertEqual(broker.positions["A"], 10)
        broker.submit(Order("sell", D[2], (Leg("A", -10),)))
        broker.advance(D[3], {"A": quote(D[3]), "B": quote(D[3])})
        self.assertAlmostEqual(broker.daily[-1]["spendable"], 10.901)
        broker.submit(Order("next", D[3], (Leg("B", 10),)))
        broker.advance(D[4], {"B": quote(D[4])})
        self.assertEqual(broker.positions["B"], 10)
        self.assertEqual(sum(e["state"] == "filled" for e in broker.events), 3)
        with self.assertRaisesRegex(ValueError, "conflict"):
            broker.submit(replace(ticket, legs=(Leg("A", 9),)))

    def test_quote_depth_limit_cancel_session_and_fraction(self):
        b = MockBroker([A], D, 2000, rate=0, fractional=False)
        b.advance(D[0], {"A": quote(D[0])})
        for key, leg, params in [
            ("frac", Leg("A", 0.5), {}),
            ("session", Leg("A", 1), {"session": "overnight"}),
            ("lim", Leg("A", 1, 90), {"order_type": "limit"}),
            ("size", Leg("A", 3), {}),
            ("cancel", Leg("A", 1), {}),
        ]:
            b.submit(Order(key, D[0], (leg,), **params))
        self.assertTrue(b.cancel("cancel"))
        self.assertFalse(b.cancel("cancel"))
        b.advance(D[1], {"A": quote(D[1], depth=2.0)})
        self.assertEqual(b.positions["A"], 0)
        self.assertEqual(
            {e["reason"] for e in b.events if e["state"] == "rejected"},
            {
                "fractional restriction",
                "unsupported session or type",
                "insufficient displayed size",
                "limit not marketable",
            },
        )
        with self.assertRaises(ValueError):
            b.advance(D[2], {"A": quote(D[3])})
        b.submit(Order("stale", D[1], (Leg("A", 1),)))
        b.advance(D[2], {"A": quote(D[1])})
        self.assertEqual(b.events[-1]["reason"], "stale or missing quote")

    def test_gap_short_loss_and_forced_close_priorities(self):
        b = MockBroker(
            [A], D, 10000, margin=True, rate=0, debit_spread=0, loan_rate=0.0365
        )
        b.advance(D[0], {"A": quote(D[0])})
        b.submit(Order("short", D[0], (Leg("A", -50),)))
        b.advance(D[1], {"A": quote(D[1])})
        b.advance(D[2], {"A": quote(D[2], 500)})
        self.assertTrue(b.daily[-1]["margin_call"])
        self.assertTrue(b.daily[-1]["insolvent"])
        self.assertEqual(b.daily[-1]["buying_power_stock"], 0)
        self.assertAlmostEqual(b.totals["borrow"], 0.5)
        b.advance(D[3], {"A": quote(D[3], 510, depth=1)})
        self.assertTrue(b.daily[-1]["margin_call"])
        self.assertEqual(b.positions["A"], -50)
        b.advance(D[4], {"A": quote(D[4], 520)})
        self.assertLess(b.daily[-1]["nav"], 0)
        self.assertEqual(b.positions["A"], 0)
        self.assertEqual(b.events[-1]["state"], "liquidated")
        b.submit(Order("unavailable", D[4], (Leg("A", 1),)))
        self.assertEqual(b.events[-1]["reason"], "margin restriction")

    def test_recall_marks_and_cash_interest_excluding_short_proceeds(self):
        b = MockBroker([A], D, 10000, margin=True, rate=0.0365, loan_rate=0)
        b.advance(D[0], {"A": quote(D[0])})
        b.submit(Order("short", D[0], (Leg("A", -10),)))
        b.advance(D[1], {"A": quote(D[1])})
        prev = b.totals["cash_interest"]
        old = b.daily[-1]
        b.advance(D[2], {"A": quote(D[2], locate=0)})
        self.assertAlmostEqual(
            b.totals["cash_interest"] - prev, (old["cash"] - 1000) * 0.0365 / 365
        )
        self.assertTrue(b.daily[-1]["margin_call"])
        b.advance(D[3], {"A": quote(D[3], locate=0)})
        self.assertEqual(b.positions["A"], 0)

    def test_options_are_defined_risk_and_settle_at_expiry(self):
        quotes = panel("up20")
        b = MockBroker(INSTR, CAL, 10000)
        b.advance(CAL[0], quotes[0])
        b.submit(Order("naked", CAL[0], (Leg("C110", -1),)))
        b.advance(CAL[1], quotes[1])
        self.assertEqual(b.events[-1]["reason"], "uncovered option")
        b.submit(Order("spread", CAL[1], (Leg("C100", 1), Leg("C110", -1))))
        for d, q in zip(CAL[2:], quotes[2:]):
            b.advance(d, q)
        expired = [x for x in b.events if x["state"] == "settled at expiry"]
        self.assertEqual(sum(x["qty"] * 100 * x["price"] for x in expired), 1000)
        self.assertEqual(b.daily[-1]["unsettled"], 0)
        self.assertEqual(b.daily[-1]["gross_exposure"], 0)
        self.assertEqual(b.totals["fees"], 2)

    def test_rejected_second_leg_is_atomic(self):
        quotes = panel("flat")
        b = MockBroker(INSTR, CAL, 25000)
        b.advance(CAL[0], quotes[0])
        b.submit(Order("vertical", CAL[0], (Leg("C100", 2), Leg("C110", -2))))
        q = dict(quotes[1])
        q["C110"] = replace(q["C110"], depth=1)
        b.advance(CAL[1], q)
        self.assertFalse(any(b.positions.values()))
        self.assertEqual(b.totals["fees"], 0)
        self.assertEqual(b.events[-1]["reason"], "insufficient displayed size")


class StudyTests(unittest.TestCase):
    def test_explicit_zero_sizes_and_reset_path_dependence(self):
        flat, b = simulate_case(5000, "long_call", "flat", panel("flat"))
        self.assertEqual(flat["entry_status"], "zero feasible lots")
        hp, _ = simulate_case(25000, "fund_3x", "whipsaw", panel("whipsaw"))
        un, _ = simulate_case(25000, "ordinary_long", "whipsaw", panel("whipsaw"))
        self.assertAlmostEqual(hp["entry_net_delta"], BULL, places=3)
        self.assertLess(hp["terminal_return"], un["terminal_return"] - 0.10)
        n, _ = simulate_case(25000, "ordinary_short", "no_locate", panel("no_locate"))
        self.assertEqual(n["entry_status"], "short unavailable")

    def test_results_reconcile_and_all_predeclared_cases_visible(self):
        out = HERE / "results"
        s = pd.read_csv(out / "scenarios.csv")
        self.assertEqual(
            len(s), len(SPEC["methods"]) * len(SPEC["scenarios"]) * len(SPEC["sizes"])
        )
        self.assertFalse(s.duplicated(["capital", "method", "path"]).any())
        np.testing.assert_allclose(
            s.loc[s.method == "cash", "entry_cash_committed"], 0, atol=1e-9
        )
        d = pd.read_csv(out / "daily.csv.gz")
        np.testing.assert_allclose(
            d.nav, d.settled + d.unsettled + d.net_value, atol=0.000002
        )
        r = pd.read_csv(out / "observed_replay_daily.csv.gz")
        rows = pd.read_csv(out / "observed_replay.csv").set_index("capital")
        for size, g in r.groupby("capital"):
            self.assertEqual(len(g), 230)
            self.assertAlmostEqual(
                g.nav.iloc[-1] / size - 1, rows.at[size, "return_net"], places=9
            )
        tools = json.loads((HERE / "mcp_catalog.json").read_text())["tool_ids"]
        self.assertTrue(
            {
                "sim_trade_input_order",
                "trading_margin_ratio",
                "quote_option_chain",
                "quote_history_kline",
            }
            <= set(tools)
        )


if __name__ == "__main__":
    unittest.main()
