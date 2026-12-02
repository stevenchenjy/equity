import json
from datetime import timedelta
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from .ledger import account, clock, household, transfers
from . import build, compare, render
from .comparison import correlation_rows
from .sources import transfer_evidence

NOW = clock("2026-12-02T21:30:00Z")


def book(name, when=NOW, cash=40):
    return account(
        name,
        dict(
            as_of=when.isoformat(),
            cash=cash,
            nav=100 + cash,
            buying_power=1000 + cash,
            settled_cash=cash,
            available_funds=cash,
            complete_positions=True,
            valuation_cutoff_verified=True,
            settlement_status="verified",
            open_orders_status="verified_reservations_included",
            holdings=[dict(symbol="QQQ", units=1, market_value=100.0, account=name)],
        ),
        NOW,
    )


def leg(broker, value, when=NOW, key="moving", posting=None):
    return dict(
        transfer_id=key,
        broker=broker,
        posting_id=posting or broker + "-posting",
        currency="USD",
        amount=value,
        known_at=NOW.isoformat(),
        posted_at=when.isoformat(),
        state="posted",
        counterparty_scope="household",
    )


def write(dest, data):
    dest.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(data).encode()
    dest.write_bytes(raw)
    dest.chmod(0o600)
    return sha256(raw).hexdigest()


class Portfolio(unittest.TestCase):
    def test_matched_internal_legs_do_not_enter_cash_or_double_count_duplicate_symbols(
        self,
    ):
        accts = {"chase": book("chase", cash=20), "moomoo": book("moomoo", cash=80)}
        paired = leg("chase", -30), leg("moomoo", 30)
        t = transfers([*paired, paired[0]], NOW)
        self.assertEqual(t["records"][0]["status"], "matched_internal")
        view = household(accts, t, True)
        self.assertEqual(
            (view["current_cash"], view["current_nav"], view["by_symbol"]["QQQ"]),
            (100, 300, 200),
        )
        self.assertEqual(len(view["duplicate_positions"]), 1)
        with self.subTest("outbound receipt pending"):
            pending = transfers([paired[0]], NOW)
            self.assertEqual(pending["records"][0]["status"], "outbound_in_transit")
            self.assertIsNone(household(accts, pending, True)["current_cash"])
        for other in (leg("moomoo", 31), leg("chase", 30)):
            self.assertEqual(
                transfers([paired[0], other], NOW)["records"][0]["status"], "ambiguous"
            )
        for cutoff in (NOW - timedelta(days=2), NOW - timedelta(minutes=9)):
            older = {**accts, "chase": book("chase", when=cutoff)}
            self.assertIsNone(household(older, t, True)["current_nav"])
        before = {**accts, "chase": book("chase", when=NOW - timedelta(seconds=5))}
        self.assertIsNone(household(before, t, True)["current_nav"])
        self.assertIsNone(household(accts, t, False)["current_nav"])

    def test_cash_settlement_and_cutoff(self):
        a = book("chase")
        self.assertEqual(a["deployable_cash"], 40)
        self.assertEqual(a["gross_exposure_usd"], 100)
        self.assertAlmostEqual(a["gross_exposure_fraction"], 100 / 140)
        for key, value in (
            ("settled_cash", None),
            ("open_orders_status", "unverified"),
            ("settlement_status", "unverified"),
        ):
            with self.subTest(key=key):
                self.assertIsNone(
                    account("chase", {**a, key: value}, NOW)["deployable_cash"]
                )
        self.assertEqual(
            book("moomoo", when=NOW + timedelta(seconds=1))["status"], "unavailable"
        )
        self.assertEqual(book("chase", when=NOW - timedelta(days=2))["status"], "stale")
        with self.assertRaises(ValueError):
            clock("2026-12-02T09:00:00")

    def test_public_entry_realistic_partial_sources_and_rendered_exposure(self):
        with TemporaryDirectory() as temp:
            base = Path(temp).resolve()
            runtime = base / "runtime"
            support = base / "support"
            c = {"USD": 1}
            chase = {
                "recorded_at_et": NOW.isoformat(),
                "accounts": {
                    "chase": {
                        "source": {
                            "positions_and_balances_reported_asof_et": (
                                NOW - timedelta(days=3)
                            ).isoformat(),
                            "available_to_trade_capture_et": (
                                NOW - timedelta(days=3)
                            ).isoformat(),
                        },
                        "currency": "USD",
                        "balances_usd": {
                            "account_value": 80,
                            "cash_and_sweep_funds": 30,
                            "cash_available_to_trade": 40,
                        },
                        "read_only_reconciliation": {
                            "reconciles_to_displayed_account_value": True
                        },
                        "positions": [
                            {
                                "ticker": "QQQ",
                                "quantity_shares": 1,
                                "market_value_usd": 50,
                            }
                        ],
                    }
                },
            }
            d = write(runtime / "sample.json", chase)
            pointer = runtime / "05_risk_and_positions/household_planning.local.json"
            write(
                pointer,
                {
                    "broker_observation_path": "sample.json",
                    "broker_observation_sha256": d,
                    "observed_at": NOW.isoformat(),
                },
            )
            f = {
                "currency": "USD",
                "cash": 50,
                "market_val": 100,
                "total_assets": 150,
                "power": 300,
                "available_funds": 320,
                "us_avl_withdrawal_cash": 45,
            }
            row = {"acc_id": "fixture", "acc_type": "margin", "enable_market": []}
            data = {
                "source": "authenticated_mcp",
                "complete_history": True,
                "schema_version": 1,
                "history_market": "US",
                "recorded_at": NOW.isoformat(),
                "accounts": [
                    {
                        "account": row,
                        "funds": {"received_at": NOW.isoformat(), "rows": f},
                        "positions": {
                            "received_at": NOW.isoformat(),
                            "rows": [
                                {
                                    "code": "US.QQQ",
                                    "position_side": "LONG",
                                    "market_val": "100",
                                    "qty": "2",
                                    "currency": "USD",
                                }
                            ],
                        },
                        "history": {
                            "account_cash_logs": [
                                {
                                    "rows": [
                                        {
                                            "created_time": "2026-12-02",
                                            "transaction_name": "Bank Transfer Deposits",
                                        }
                                    ]
                                }
                            ]
                        },
                    }
                ],
            }
            write(support / "EquityBrokerResearch/accounts.json", data)
            v = build(NOW, support=support, runtime=runtime)
            self.assertEqual(v["accounts"]["moomoo"]["status"], "fresh")
            self.assertEqual(v["accounts"]["chase"]["status"], "stale")
            self.assertIsNone(v["household"]["current_cash"])
            self.assertIsNone(v["accounts"]["moomoo"]["deployable_cash"])
            self.assertEqual(len(v["transfers"]["unmatched_source_events"]), 1)
            a = compare(v, [], {})
            doc = render(v, a)
            self.assertIn("| Chase | 50.00 | -5.00 | -10.00 |", doc)
            self.assertIn("| Moomoo | 100.00 | -10.00 | -20.00 |", doc)
            future = build(NOW - timedelta(minutes=1), support=support, runtime=runtime)
            self.assertEqual(future["accounts"]["moomoo"]["status"], "unavailable")
            write(runtime / "sample.json", c)
            bad = build(NOW, support=support, runtime=runtime)
            self.assertIn("chase_capture", bad["source_errors"])
            self.assertEqual(bad["accounts"]["moomoo"]["status"], "fresh")

    def test_opportunity_cash_switch_scenarios_and_restricted_inputs(self):
        v = dict(
            as_of=NOW.isoformat(),
            accounts={k: book(k, cash=1500) for k in ("chase", "moomoo")},
        )
        case = {
            "decision_key": "op",
            "symbol": "QQQ",
            "source_cutoff": NOW.isoformat(),
            "status": "watch",
            "eligible_for_simulated_entry": True,
            "native_terms": {
                "side": "BUY",
                "limit_price": 25,
                "max_quantity": 50,
                "starts_at": (NOW - timedelta(hours=1)).isoformat(),
                "expires_at": (NOW + timedelta(days=2)).isoformat(),
                "trigger_rule": "Condition in original source",
                "cancel_conditions": ["source invalidation"],
            },
            "scenarios": {
                "bull": {
                    "capital_comparison_eligible": True,
                    "return_from_source_price": 0.10,
                },
                "bear": {
                    "capital_comparison_eligible": False,
                    "return_from_source_price": -0.50,
                },
            },
        }
        quotes = {
            "symbols": [
                {
                    "symbol": "QQQ",
                    "routes": [
                        {
                            "id": "ordinary_shares",
                            "status": "conditional",
                            "capital_required_usd": 123456.789,
                            "scenario_pnl_usd": 123456.789,
                            "blockers": ["entitlement_unknown"],
                        }
                    ],
                }
            ]
        }
        z = compare(
            v, [case, {**case, "decision_key": "second", "status": "rejected"}], quotes
        )
        first = z["alternatives"][0]
        self.assertEqual(first["decision"], "paper_use_cash")
        self.assertEqual(z["alternatives"][1]["decision"], "reject")
        self.assertEqual(z["controls"][2]["unique_symbols"], 1)
        self.assertEqual(set(first["scenarios"]), {"bull"})
        self.assertAlmostEqual(
            first["scenarios"]["bull"][
                "increment_vs_marginal_cash_after_exit_costs_usd"
            ],
            98.32,
        )
        self.assertAlmostEqual(
            first["modes"]["reallocate"]["modeled_switch_cost_usd"], 1.6
        )
        self.assertAlmostEqual(first["correlation"]["QQQ"]["pearson"], 1)
        self.assertTrue(z["risk"]["all_historical_profiles_breached_in_both_policies"])
        self.assertNotIn("123456.789", json.dumps(z, allow_nan=False))
        self.assertEqual(z["selection"]["funded_orders"], 0)
        case["source_cutoff"] = (NOW + timedelta(seconds=1)).isoformat()
        future = compare(v, [case], quotes)["alternatives"][0]
        self.assertEqual(future["decision"], "defer")
        self.assertFalse(future["scenarios"])

    def test_independent_paper_choices_without_live_funding(self):
        fixture = {
            name: {**book(name), "deployable_cash": None}
            for name in ("chase", "moomoo")
        }
        fixture["chase"]["holdings"] = [
            {"symbol": "INC", "units": 120, "market_value": 240, "account": "chase"}
        ]
        v = dict(as_of=NOW.isoformat(), accounts=fixture)

        def source(sym, side, role="ordinary"):
            return {
                "symbol": sym,
                "decision_key": sym + side,
                "source_cutoff": NOW.isoformat(),
                "status": "source_conditional",
                "eligible_for_simulated_entry": side == "BUY",
                "eligible_for_simulated_reduction": side == "SELL",
                "native_terms": {
                    "side": side,
                    "limit_price": 2,
                    "max_quantity": 100,
                    "trigger_rule": "original eligible event",
                    "cancel_conditions": ["breaks source support"],
                    "starts_at": (NOW - timedelta(hours=1)).isoformat(),
                    "expires_at": (NOW + timedelta(days=4)).isoformat(),
                },
                "portfolio_exposures": {"role": role},
            }

        model = {
            "symbol": "INC",
            "public_illustration": {
                "reference_available_at": NOW.isoformat(),
                "source": "retained public synthetic close",
                "reference_price": 2,
                "long_put_premium_usd": 2,
                "illustrative_bull_call_spread": {
                    "modeled_max_lot_loss_usd": 8,
                    "modeled_max_lot_gain_usd": 12,
                },
            },
        }
        other = {"symbol": "NEW", "public_illustration": model["public_illustration"]}
        z = compare(
            v,
            [
                source("INC", "SELL"),
                source("NEW", "BUY"),
                source("HEDGE", "BUY", "hedge"),
            ],
            {"symbols": [model, other]},
        )
        self.assertEqual(z["selection"]["decision"], "conditional_paper_proposals")
        self.assertLessEqual(
            z["selection"]["conditional_paper_cash_reserved_usd"], 1000.0
        )
        self.assertEqual(z["selection"]["proposed_conditional_positions"], 3)
        self.assertEqual(
            set(z["selection"]["proposed_actions"].values()),
            {
                "paper_reduce_existing_position",
                "paper_use_cash",
                "paper_add_protection",
            },
        )
        sell, buy, hedge = z["alternatives"]
        self.assertEqual(
            sell["independent_instrument_control"]["protective_put"]["choice"],
            "paper_compare_protective_put",
        )
        self.assertEqual(
            buy["independent_instrument_control"]["vertical"]["choice"],
            "paper_compare_change_instrument",
        )
        pair = z["selection"]["reallocation_comparisons"][0]
        self.assertLessEqual(
            pair["buy_cash_with_cost_usd"], pair["sale_cash_after_cost_usd"]
        )
        self.assertTrue(
            all(v is None for v in hedge["funding_feasible_by_broker"].values())
        )
        self.assertEqual(z["selection"]["simulated_fills"], 0)

    def test_time_bound_transfer_register_requires_two_physical_sources(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            home = root / "EquityInvestmentIntelligence"
            home.mkdir(mode=0o700)
            store = home / "transfer-evidence"
            store.mkdir(mode=0o700)
            (store / "sources").mkdir(mode=0o700)
            digests = []
            for content in ("first evidence", "second evidence"):
                raw = content.encode()
                digest = sha256(raw).hexdigest()
                p = store / "sources" / digest
                p.write_bytes(raw)
                p.chmod(0o600)
                digests.append(digest)
            reg = {
                "schema": "owner_verified_bilateral_transfer_register_v1",
                "known_at": NOW.isoformat(),
                "evidence_sha256": digests,
                "complete": True,
                "brokers": ["chase", "moomoo"],
                "through": NOW.isoformat(),
                "legs": [],
            }
            raw = json.dumps(reg).encode()
            p = store / (sha256(raw).hexdigest() + ".json")
            p.write_bytes(raw)
            p.chmod(0o600)
            self.assertFalse(transfer_evidence(root, NOW - timedelta(seconds=1)))
            self.assertTrue(transfer_evidence(root, NOW)["complete"])
            self.assertIsNone(
                correlation_rows("QQQ", [{"symbol": "UNKNOWN"}], {}, {})["UNKNOWN"][
                    "pearson"
                ]
            )
            (store / "sources" / digests[0]).write_bytes(b"corrupt")
            with self.assertRaisesRegex(ValueError, "mismatch"):
                transfer_evidence(root, NOW)


if __name__ == "__main__":
    unittest.main()
