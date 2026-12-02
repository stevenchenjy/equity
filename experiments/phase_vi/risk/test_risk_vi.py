from datetime import date, timedelta
from pathlib import Path
import sys
import unittest
import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2]))
from experiments.phase_vi.risk.allocation import (
    PROFILES,
    allocate,
    adaptive_scale,
    weighted_risk,
    reallocation,
    shadow_targets,
)
from experiments.phase_vi.risk.analytics import (
    market_risk,
    drawdowns,
    tails,
    portfolio_risk,
)
from experiments.phase_vi.risk.profiles import (
    funded_reset,
    physical_weights,
    replay,
    conditional,
)
from experiments.phase_vi.execution import simulator as sim


class SizingTests(unittest.TestCase):
    def test_fully_paid_and_caps_include_geared_and_inverse(self):
        items = [
            dict(
                symbol="TQQQ",
                engine="C",
                eligible=True,
                kind="leveraged_etf",
                exposure_multiple=3,
                opportunity_id="t",
            ),
            dict(
                symbol="SQQQ",
                engine="D",
                eligible=True,
                kind="inverse_etf",
                exposure_multiple=-3,
                opportunity_id="h",
            ),
        ]
        e = shadow_targets("E", items, nav=25000.0, drawdown=0.0, realized_vol=0.12)
        self.assertAlmostEqual(e["effective_gross_target"], 1.25)
        self.assertGreater(e["reserve_weight"], 0.1)
        self.assertFalse(e["margin_allowed"])
        c = shadow_targets("C", items, nav=25000.0, drawdown=0.0, realized_vol=0.12)
        self.assertEqual(c["weights"], {})

    def test_known_geared_fund_cannot_be_mislabeled_as_ordinary(self):
        a = dict(
            symbol="TQQQ",
            engine="A",
            eligible=True,
            opportunity_id="1",
            kind="ordinary",
            exposure_multiple=1.0,
        )
        v = shadow_targets("C", [a], nav=10000.0, drawdown=0.0, realized_vol=0.1)
        self.assertEqual(v["weights"], {})
        self.assertEqual(v["decisions"][0]["reason"], "known_fund_terms_inconsistent")

    def test_b_requires_eligibility_and_source_cap(self):
        base = dict(
            symbol="A", engine="B", eligible=True, opportunity_id="1", kind="ordinary"
        )
        for cap, expected in [(None, None), (0.013, 0.013), (1.0, 0.2)]:
            x = shadow_targets(
                "C",
                [dict(base, max_weight=cap)],
                nav=1000.0,
                realized_vol=0.10,
                drawdown=0.0,
            )
            self.assertEqual(x["weights"].get("A"), expected)
        self.assertEqual(
            shadow_targets(
                "C",
                [dict(base, max_weight=0.1)],
                nav=1000,
                realized_vol=None,
                drawdown=0.0,
            )["status"],
            "deferred",
        )

    def test_equity_and_leverage_are_separate_from_evidence(self):
        q = PROFILES["L150_D30"]
        self.assertEqual(adaptive_scale(0.30, 0.1, q), 0.25)
        self.assertEqual(adaptive_scale(0.15, 0.30, q), 0.50)
        x = [
            dict(
                symbol="a",
                engine="A",
                eligible=True,
                reliability=1.0,
                expected_return=0.01,
                uncertainty=0.01,
                round_trip_cost=0.002,
            ),
            dict(
                symbol="b",
                engine="B",
                eligible=True,
                reliability=0.5,
                expected_return=0.02,
                uncertainty=0.03,
                round_trip_cost=0.001,
            ),
        ]
        self.assertEqual(sum(allocate("expected_net", x).values()), 0)
        self.assertAlmostEqual(allocate("evidence", x, budget=0.9)["a"], 0.6)

    def test_risk_contribution_and_invalid_covariance(self):
        x = [dict(symbol="a", eligible=True), dict(symbol="b", eligible=True)]
        w = allocate("risk_contribution", x, covariance=[[0.04, 0.02], [0.02, 0.16]])
        _, c = weighted_risk(list(w.values()), [[0.04, 0.02], [0.02, 0.16]])
        self.assertAlmostEqual(c[0], c[1])
        with self.assertRaises(ValueError):
            allocate("risk_contribution", x, covariance=[[1, 2], [2, 1]])
        self.assertEqual(
            reallocation(
                0.04,
                0.03,
                cost=0.02,
                uncertainty=0.01,
                variance_before=0.02,
                variance_after=0.02,
                liquid=True,
            )["decision"],
            "retain",
        )

    def test_colliding_candidates_never_double_spend(self):
        a = dict(symbol="QQQ", engine="A", eligible=True, opportunity_id="id")
        self.assertEqual(
            shadow_targets("C", [a, a], nav=10, drawdown=0, realized_vol=0.1)["status"],
            "no_action",
        )


class RiskTests(unittest.TestCase):
    def test_beta_exposure_offsets_and_missing_synchronous_bar(self):
        obs = {
            str(date(2026, 1, 1) + timedelta(days=i)): {
                "SPY": (i % 3 - 1) * 0.01,
                "TECH": 2 * (i % 3 - 1) * 0.01,
            }
            for i in range(65)
        }
        r = market_risk({"SPY": 0.5, "TECH": -0.2}, obs)
        self.assertAlmostEqual(r["beta"], 0.1)
        self.assertAlmostEqual(sum(r["variance_contributions"].values()), 1.0)
        obs[next(iter(obs))]["TECH"] = None
        self.assertEqual(
            market_risk({"TECH": 1}, obs)["status"], "insufficient_synchronous_history"
        )
        self.assertEqual(market_risk({}, None)["beta"], 0.0)

    def test_date_cutoff_and_half_day_do_not_read_future_close(self):
        d = {
            str(date(2026, 9, 20) + timedelta(days=i)): {
                "SPY": 0.01 if i % 2 else -0.01
            }
            for i in range(70)
        }
        for cutoff, last in [
            ("2026-11-27T12:59:59-05:00", "2026-11-26"),
            ("2026-11-27T13:00:00-05:00", "2026-11-27"),
        ]:
            self.assertEqual(market_risk({"SPY": 1.0}, d, cutoff=cutoff)["last"], last)

    def test_drawdown_recovery_and_tail(self):
        d = drawdowns([100.0, 110.0, 88.0, 99.0, 110.0, 111.0, 95.0])
        self.assertAlmostEqual(d["max_drawdown"], 0.20)
        self.assertEqual(d["worst_peak_to_recovery_sessions"], 3)
        self.assertEqual(d["ongoing_drawdown_sessions"], 1)
        self.assertIsNone(drawdowns([100.0, 60.0, 90.0])["recovery_index"])
        self.assertAlmostEqual(tails([-0.1] + [0.02] * 19)["cvar"], 0.1)

    def test_funded_fee_and_next_session_order(self):
        v, c, fee, _ = funded_reset(np.array([0.0, 0.0]), 100.0, physical_weights(3))
        self.assertAlmostEqual(sum(v) + c + fee, 100.0)
        self.assertGreaterEqual(c, 0.0)
        d = pd.DataFrame(
            dict(
                QQQ=[0.0, 0.2, 0.1],
                TQQQ=[0.0, 0.6, 0.3],
                vol=[0.15] * 3,
                cashret=[0.0] * 3,
            ),
            index=pd.to_datetime(["2025-03-03", "2025-03-04", "2025-03-05"]),
        )
        z = replay(d, PROFILES["L100_D20"], False)
        self.assertLess(z.nav.iloc[1], 100000.0)
        self.assertGreater(z.nav.iloc[2], 109000.0)
        self.assertEqual(z.filled_prior_signal_from.iloc[1], z.date.iloc[0])

    def test_impairment_stochastic_seed_and_zero_cash_risk(self):
        x = conditional(np.zeros(62), 0.5)
        self.assertEqual(x["probability_half_initial_capital"], 0)
        self.assertEqual(x["conditional_terminal_loss_es95"], 0)
        r = portfolio_risk(sim.initial_state(1000.0), nav_history=[1000.0])
        self.assertEqual(r["market_risk"]["status"], "cash_only")
        self.assertEqual(r["estimated_annual_debit_interest"], 0)

    def test_stressed_ledger_margin_and_assignment(self):
        csv = HERE / "results/stress_book.csv"
        d = pd.read_csv(csv).set_index(["scenario", "stage"])
        self.assertTrue(d.loc[("house_margin_increase", "shock"), "margin_call"])
        self.assertTrue(d.loc[("standalone_short_squeeze", "shock"), "insolvent"])
        self.assertGreater(
            d.loc[("margin_gap_thin_exit", "next_close"), "effective_leverage"], 0.0
        )
        e = pd.read_csv(HERE / "results/stress_events.csv")
        assign = e[e.event.eq("contract_assignment")]
        self.assertEqual(assign.delivered.sum(), 100.0)
        self.assertGreater(len(e[e.event.eq("contract_expiry")]), 0)
