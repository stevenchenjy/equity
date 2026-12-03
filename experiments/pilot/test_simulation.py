from decimal import Decimal as D
import unittest
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from experiments.phase_vi_hardening.reporting import custody
from experiments.pilot import simulation as sim
from experiments.pilot.simulation_observation import public_symbol


def write_simulation(path, observed):
    e = dict(
        completed_at=observed,
        started_at=observed,
        hypothetical_cash_usd=290,
        decision=dict(
            slot="observed",
            cases=2,
            status="no entries",
            eligible_entries=[],
            sealed_at=observed,
        ),
        broker=dict(
            account=dict(type="test", nav="0", cash_power="0", settled_field="unknown"),
            stocks={},
            options={},
            us_quote_entitlements={},
        ),
        public_equities={},
        public_options={},
    )
    r = sim.calculate(e)
    custody.publish(
        path / "simulation.json",
        json.dumps(dict(evidence=e, result=r)).encode(),
        private=True,
    )
    custody.publish(path / "simulation.md", sim.display(e, r).encode(), private=True)


class CashStartSimulationTests(unittest.TestCase):
    def test_latest_verified_is_local_past_only_and_fails_closed_on_damaged_report(
        self,
    ):
        with TemporaryDirectory() as tmp:
            home = Path(tmp).resolve()
            at = "2026-12-03T20:13:00.000000+00:00"
            self.assertIsNone(sim.latest_verified(home, at))
            path = custody.private_directory(
                home,
                home / "simulations" / "2026-12-03" / "20-12-00.000000",
                create=True,
            )
            observed = "2026-12-03T20:12:00.000000+00:00"
            write_simulation(path, observed)
            custody.private_directory(
                home, path.parent / "21-00-00.000000", create=True
            )
            status = sim.latest_verified(home, at)
            self.assertEqual(
                (status["status"], status["decision_entry_count"], status["cash_held"]),
                ("verified", 0, 290),
            )
            self.assertEqual(status["report_path"], str(path / "simulation.md"))
            self.assertIsNone(sim.latest_verified(home, "2026-12-03T20:11:59+00:00"))
            self.assertEqual(
                sim.latest_verified(home, "2026-12-04T01:00:00+00:00")["status"],
                "unavailable",
            )
            (path / "simulation.md").write_bytes(b"modified")
            self.assertEqual(sim.latest_verified(home, at)["status"], "unavailable")

    def test_cutoff_across_utc_and_eastern_midnights(self):
        with TemporaryDirectory() as tmp:
            home = Path(tmp).resolve()

            def recorded(day, hour):
                stamp = f"{day}T{hour}:00:00.000000+00:00"
                sub = custody.private_directory(
                    home,
                    home / "simulations" / day / (hour + "-00-00.000000"),
                    create=True,
                )
                write_simulation(sub, stamp)
                return str(sub / "simulation.md")

            previous_eastern = recorded("2026-12-03", "02")
            before_utc = recorded("2026-12-03", "23")
            after_utc = recorded("2026-12-04", "02")
            self.assertEqual(
                sim.latest_verified(home, "2026-12-02T22:30:00-05:00")["report_path"],
                previous_eastern,
            )
            self.assertIsNone(sim.latest_verified(home, "2026-12-03T10:00:00-05:00"))
            self.assertEqual(
                sim.latest_verified(home, "2026-12-03T19:01:00-05:00")["report_path"],
                before_utc,
            )
            self.assertEqual(
                sim.latest_verified(home, "2026-12-03T21:30:00-05:00")["report_path"],
                after_utc,
            )
            self.assertIsNone(sim.latest_verified(home, "2026-12-04T00:00:00-05:00"))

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
