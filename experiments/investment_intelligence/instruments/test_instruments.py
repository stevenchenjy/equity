"""Independent cash-flow oracles, causal field gates and owner presentation checks."""

import json
import unittest
from datetime import UTC, datetime
from unittest.mock import patch

from . import analyze, build, persistable, public_example, render
from .economics import IDS, equity_route, option_package, payoff, recovery, reset_return
from .market import session_label

AT = "2026-12-02T22:02:00+00:00"
EXP = "2027-01-02"


def leg(side, strike, bid, ask, delta):
    return {
        "kind": side,
        "underlying": "QQQ",
        "strike": strike,
        "multiplier": 100,
        "expiry": EXP,
        "bid": bid,
        "ask": ask,
        "delta": delta,
        "gamma": 0.05,
        "theta": -0.15,
        "vega": 0.20,
        "iv_decimal": 0.25,
        "asof": AT,
        "code": f"private-{side}{strike}",
        "style": "AMERICAN",
        "fresh_at_completion": False,
        "volume": 11,
        "open_interest": 80,
        "option_implied_volatility": 25.0,
        "venue": "fixture",
        "bid_size": 12,
        "ask_size": 6,
    }


def market():
    close = {"price": 100, "asof": AT, "annualized_realized_vol": 0.19}
    asset = {
        "mark": 100.0,
        "asof": AT,
        "received_at": AT,
        "book": None,
        "regular_close": close,
    }
    lower, upper, put = (
        leg("call", 100, 6, 6.5, 0.5),
        leg("call", 110, 2, 2.5, 0.3),
        leg("put", 95, 2, 2.5, -0.3),
    )
    return {
        "assets": {s: asset for s in ("QQQ", "TQQQ", "SQQQ")},
        "session": "after_regular_close",
        "options": {
            "QQQ": {
                "legs": {"call": lower, "higher_call": upper, "put": put},
                "days_to_expiry": 30,
                "combo": {"ask": 4.1},
            }
        },
        "margins": {},
        "limits": {},
        "issues": {},
        "auth_status": "authenticated",
        "sample_started_at": AT,
        "completed_at": AT,
    }


def account(units, status="fresh", at=AT):
    return {
        "as_of": at,
        "status": status,
        "nav": 20_000,
        "deployable_cash": 3000,
        "holdings": [{"symbol": "QQQ", "units": units, "market_value": 100 * units}],
    }


class PayoffTests(unittest.TestCase):
    def test_independent_lifecycle_cashflows(self):
        # Value a physically delivered lot via strike cash and sales/purchases at terminal spot.
        for ending in (0, 50, 90, 95, 100, 105, 110, 150):
            call_flow = (ending * 100 - 10000) if ending > 100 else 0
            short_call_flow = (11000 - ending * 100) if ending > 110 else 0
            put_flow = (9500 - ending * 100) if ending < 95 else 0
            self.assertAlmostEqual(
                payoff(ending, [("call", 100, 1)], 6, 100), call_flow - 600
            )
            self.assertAlmostEqual(
                payoff(ending, [("put", 95, 1)], 2, 100), put_flow - 200
            )
            self.assertAlmostEqual(
                payoff(ending, [("call", 100, 1), ("call", 110, -1)], 4, 100, 2),
                2 * (call_flow + short_call_flow - 400),
            )
            self.assertAlmostEqual(
                payoff(ending, [("put", 95, 1)], 2, 100) + (ending - 100) * 100,
                max(ending * 100, 9500) - 10200,
            )
        with self.assertRaises(ValueError):
            payoff(90, [("call", float("nan"), 1)], 3, 100)
        with self.assertRaises(ValueError):
            payoff(90, [("call", 90, 1)], 3, 100, 0.5)

    def test_spread_bounds_costs_and_sensitivity(self):
        q = market()["options"]["QQQ"]["legs"]
        legs = [(q["call"], 1), (q["higher_call"], -1)]
        r = option_package("defined_risk_spread", legs, 4.10, 100, 10_000, 30)
        cost = 410 + r["modeled_entry_fee_plus_slippage_usd"]
        self.assertAlmostEqual(r["maximum_theoretical_loss_usd"], cost, places=3)
        self.assertAlmostEqual(r["maximum_theoretical_gain_usd"], 1000 - cost, places=3)
        self.assertAlmostEqual(r["break_even_underlying"], 100 + cost / 100, places=3)
        self.assertEqual(
            r["scenario_pnl_usd"]["0.5"], r["maximum_theoretical_gain_usd"]
        )
        self.assertIn("plus_10_vol_points_usd", r["sensitivity"])
        self.assertFalse(r["execution_verified"])
        self.assertEqual(
            option_package("spread", legs, 10.5, 100, 1000, 30)["status"], "blocked"
        )
        self.assertEqual(
            option_package(
                "spread",
                [(q["call"], 1), (q["higher_call"] | {"multiplier": 10}, -1)],
                4,
                100,
                1000,
                30,
            )["status"],
            "blocked",
        )
        lone = option_package("long_options", [(q["call"], 1)], 6.5, 100, 1_000, 30)
        self.assertEqual(lone["quantity"], 0)
        self.assertGreater(lone["capital_per_package_usd"], 0)
        self.assertEqual(lone["research_sized_capital_required_usd"], 0)
        self.assertLess(lone["sensitivity"]["one_day_time_change_usd"], 0)
        self.assertGreater(lone["sensitivity"]["plus_10_vol_points_usd"], 0)

    def test_margin_squeeze_and_reset(self):
        asset = market()["assets"]["QQQ"]
        r = equity_route(
            "direct_short",
            "QQQ",
            asset,
            1,
            10_000,
            {
                "im_short_ratio": "120%",
                "mm_short_ratio": "110%",
                "short_fee_rate": "3.00%",
            },
        )
        f = r["funding"]
        self.assertIsNone(f["initial_ratio_modeled_if_missing"])
        self.assertGreater(r["capital_required_usd"], 11000)
        self.assertGreater(f["stress_margin_deficit_usd"], 0)
        self.assertLess(r["scenario_pnl_usd"]["0.5"], -5000)
        self.assertLess(reset_return(3, [0.1, 1 / 1.1 - 1]), 0)
        self.assertLess(reset_return(-3, [0.1, 1 / 1.1 - 1]), 0)
        self.assertAlmostEqual(recovery(0.6), 1.5)
        self.assertIsNone(recovery(1.1))


class ReportTests(unittest.TestCase):
    def test_coverage_is_per_account_and_requires_prior_receipt(self):
        for units, status, at in (
            (25, "fresh", AT),
            (100, "stale", AT),
            (101, "fresh", "2026-12-03T20:00:00Z"),
        ):
            rows = analyze(
                "QQQ",
                market(),
                {
                    "accounts": {
                        "chase": account(units, status, at),
                        "moomoo": account(75),
                    }
                },
                AT,
            )
            protective = rows["routes"][7]
            self.assertEqual(
                protective["owned_lot_feasibility"], "no_verified_covered_lot"
            )
            self.assertIsNone(protective["post_gap_issuer_pnl_by_account"]["chase"])
        r = analyze("QQQ", market(), {"accounts": {"chase": account(101)}}, AT)
        row = r["routes"][7]
        self.assertEqual(
            row["account_feasibility"]["chase"][
                "covered_contracts_verified_from_fresh_lots"
            ],
            1,
        )
        original_minus30 = -3030
        # Only the put's repricing is incremental to the entire 101-share baseline.
        hedge_effect = row["overnight_gap"]["one_package_iv_unchanged_usd"] + 3000
        self.assertNotEqual(
            row["overnight_gap"]["one_package_iv_unchanged_usd"],
            row["scenario_pnl_usd"]["-0.3"],
        )
        self.assertAlmostEqual(
            row["post_gap_issuer_pnl_by_account"]["chase"],
            original_minus30 + hedge_effect,
            places=3,
        )

    def test_public_indication_requires_matched_symbol_and_receipt_cutoff(self):
        url = "https://query1.finance.yahoo.com/v8/finance/chart/QQQ?interval=1d"
        ref = {
            "price": 100,
            "as_of": "2026-12-02T16:00:00-05:00",
            "source": url,
            "symbol": "QQQ",
            "currency": "USD",
            "retrieved_at": AT,
        }
        self.assertIsNone(public_example("QQQ", "2026-12-02T21:15:00Z", {"QQQ": ref}))
        self.assertIsNone(
            public_example(
                "QQQ", AT, {"QQQ": ref | {"source": url.replace("QQQ", "CRM")}}
            )
        )
        self.assertIsNone(
            public_example(
                "QQQ", AT, {"QQQ": ref | {"source": "https://www.moomoo.com/private"}}
            )
        )
        self.assertGreater(
            public_example("QQQ", AT, {"QQQ": ref})["long_call_premium_usd"], 0
        )

    def test_all_ten_and_persistence_whitelist(self):
        with (
            patch("experiments.investment_intelligence.instruments.CodexMCP") as conn,
            patch(
                "experiments.investment_intelligence.instruments.collect",
                return_value=market(),
            ),
        ):
            conn.return_value.__enter__.return_value.auth_status = "authenticated"
            report = build(
                datetime.now(UTC), ["QQQ"], {"accounts": {"chase": account(100)}}
            )
        actual = report["symbols"][0]
        self.assertEqual([r["id"] for r in actual["routes"]], list(IDS))
        self.assertEqual(
            {r["status"] for r in actual["routes"]}, {"indicative", "control"}
        )
        self.assertEqual(actual["routes"][4]["quantity"], -100)
        self.assertIn("private-call", render(report))
        kept = persistable(report)
        serialized = json.dumps(kept, allow_nan=False)
        for banned in [
            "private-call",
            "private-put",
            "actual_quote_dump",
            "execution_unit_price_model",
            "observed_initial_ratio",
            "provider_reference_short_rate",
        ]:
            self.assertNotIn(banned, serialized)
        self.assertEqual(
            kept["symbols"][0]["option_coverage"][
                "standard_listed_contracts_with_terms"
            ],
            3,
        )
        self.assertIn("Historical profile", render(kept))
        self.assertEqual(len(kept["risk_profiles"]), 14)
        self.assertEqual(persistable(kept), kept)
        self.assertFalse(any(r["execution_verified"] for r in actual["routes"]))

    def test_unavailable_clock_and_market_calendar(self):
        with patch("experiments.investment_intelligence.instruments.CodexMCP") as conn:
            report = build("2025-01-01T12:00:00Z", ["QQQ"])
            conn.assert_not_called()
        self.assertEqual(report["effective_as_of"], "2025-01-01T12:00:00+00:00")
        self.assertIsNone(report["symbols"][0]["public_illustration"])
        self.assertFalse(report["risk_profiles"])
        self.assertEqual(
            [r["status"] for r in report["symbols"][0]["routes"]].count("control"), 2
        )
        self.assertEqual(session_label("2026-11-27T18:00:01Z"), "after_regular_close")
        self.assertEqual(session_label("2026-12-02T15:00:00Z"), "regular_session")
        with self.assertRaises(ValueError):
            build(datetime.now(UTC), ["XX", "YY", "ZZ", "QQQ"])


if __name__ == "__main__":
    unittest.main()
