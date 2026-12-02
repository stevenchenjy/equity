import json
from datetime import date
import unittest

from .adapters import BrokerResearchInterface, MockAdapter, SimulationAdapter
from .calendar_clock import regular, settlement_date
from .comparison import compare_opportunity
from .simulator import advance, cancel, initial_state, metrics, submit

from .fixtures import D0, D1, D2, D3, D4, q, tick, order, chain, spec


class Execution(unittest.TestCase):
    def test_prior_information_intraday_timestamps_and_limit(self):
        st = tick(initial_state(10000), D0, 100)
        intra = "2026-12-02T14:30:00-05:00"
        a = order("x", [("EQ", 8)], created=intra)
        a.update(type="limit")
        a["legs"][0]["limit"] = 101
        x = submit(st, a)
        self.assertEqual(x["orders"]["x"]["status"], "accepted")
        bad = order("late", [("EQ", 1)], created=D1, eligible=D1)
        self.assertEqual(submit(st, bad)["orders"]["late"]["status"], "rejected")
        self.assertEqual(tick(x, D1, 105)["orders"]["x"]["status"], "unfilled")
        win = tick(x, D1, 100)
        self.assertEqual(win["fills"][0]["decision_id"], "decision-x")
        self.assertEqual(win["fills"][0]["quantity"], 8)
        self.assertEqual(tick(win, D1, 100), win)
        self.assertEqual(submit(win, a), win)
        with self.assertRaisesRegex(ValueError, "conflicting"):
            tick(win, D1, 101)
        with self.assertRaisesRegex(ValueError, "regular"):
            tick(st, "2026-12-25T16:00:00-05:00", 105)
        future = {"EQ": q(D1, 100)}
        with self.assertRaisesRegex(ValueError, "future"):
            submit(st, a, quotes=future)
        stale = order(
            "stale", [("EQ", 1)], created="2026-12-04T14:00:00-05:00", eligible=D3
        )
        self.assertEqual(
            submit(st, stale)["orders"]["stale"]["reason"], "stale decision quote"
        )

    def test_prenet_ceiling_denies_offsetting_funds_allows_existing_overage_trim(self):
        def market(at, mark=50):
            return {
                "QQQ": q(at, 100),
                "TQQQ": q(at, mark, spot=100, delta=3 * mark / 100),
                "SQQQ": q(at, 50, spot=100, delta=-1.5),
            }

        st = advance(initial_state(10000), at=D0, quotes=market(D0))
        combo = submit(st, order("offset", [("TQQQ", 60), ("SQQQ", 60)]))
        failed = advance(combo, at=D1, quotes=market(D1))
        self.assertEqual(failed["orders"]["offset"]["reason"], "gross exposure ceiling")
        self.assertFalse(failed["fills"])
        st = advance(submit(st, order("one", [("TQQQ", 60)])), at=D1, quotes=market(D1))
        self.assertEqual(len(st["fills"]), 1)
        st = advance(st, at=D2, quotes=market(D2, 100))
        self.assertGreater(st["metrics"]["gross_leg_delta"], 1)
        swap = submit(st, order("cross", [("TQQQ", -2), ("SQQQ", 1)], D2, D3))
        self.assertEqual(
            advance(swap, at=D3, quotes=market(D3, 100))["orders"]["cross"]["status"],
            "rejected",
        )
        trim = submit(st, order("trim", [("TQQQ", -1)], D2, D3))
        self.assertEqual(
            advance(trim, at=D3, quotes=market(D3, 100))["positions"]["TQQQ"], 59
        )

    def test_receipt_cutoff_and_exposure_provenance(self):
        created = "2026-12-02T14:30:00-05:00"
        cutoff = "2026-12-02T14:00:00-05:00"
        book = {"EQ": q(D0, 100, available_at="2026-12-02T14:15:00-05:00")}
        st = advance(initial_state(1000), at=D0, quotes=book)
        x = submit(
            st, order("after", [("EQ", 1)], created, D1, information_cutoff=cutoff)
        )
        self.assertEqual(
            x["orders"]["after"]["reason"], "decision quote after information cutoff"
        )
        opp = dict(
            underlying="EQ",
            status="PROPOSED",
            direction="bullish",
            created_at=created,
            information_cutoff=cutoff,
        )
        self.assertEqual(
            compare_opportunity(
                opp, capital=1000, spot=100, capabilities={"quotes": book}
            )[0]["status"],
            "unavailable",
        )
        with self.assertRaisesRegex(ValueError, "exposure multiple"):
            advance(
                initial_state(1000),
                at=D0,
                quotes={"TQQQ": q(D0, 50, spot=100, delta=0)},
            )
        with self.assertRaisesRegex(ValueError, "underlying mark"):
            advance(
                initial_state(1000),
                at=D0,
                quotes={"QQQ": q(D0, 99), "TQQQ": q(D0, 50, spot=100, delta=1.5)},
            )
        with self.assertRaisesRegex(ValueError, "receipt precedes"):
            advance(
                initial_state(1000), at=D1, quotes={"EQ": q(D1, 100, available_at=D0)}
            )

    def test_cash_share_minimum_and_asymmetric_spread_match_comparison(self):
        def quotes(at):
            return {"EQ": q(at, 2, bid=1.95, ask=2.10)}

        opp = dict(
            underlying="EQ", status="PROPOSED", direction="bullish", created_at=D0
        )
        row = compare_opportunity(
            opp,
            capital=100,
            spot=2,
            capabilities={"quotes": quotes(D0), "target_weight": 0.02},
        )[0]
        self.assertEqual(row["modeled_units"], 1)
        st = advance(initial_state(100), at=D0, quotes=quotes(D0))
        st = advance(submit(st, order("buy", [("EQ", 1)])), at=D1, quotes=quotes(D1))
        st = advance(
            submit(st, order("sell", [("EQ", -1)], D1, D2)), at=D2, quotes=quotes(D2)
        )
        self.assertEqual([f["fee"] for f in st["fills"]], [0.01, 0.01])
        for side, f in zip(["entry", "exit"], st["fills"]):
            self.assertAlmostEqual(
                row["costs_by_path_usd"]["flat"][side],
                f["fee"] + f["spread_cost"] + f["slippage"],
            )

    def test_same_date_split_dividend_basis_uses_opening_shares_in_any_order(self):
        st = tick(initial_state(10000, fractional=False), D0, 100)
        st = tick(submit(st, order("buy", [("EQ", 7)])), D1, 100)
        split = dict(
            id="s",
            kind="split",
            symbol="EQ",
            known_at=D1,
            effective_date="2026-12-03",
            ratio=0.5,
        )
        div = dict(
            id="d",
            kind="dividend",
            symbol="EQ",
            known_at=D1,
            effective_date="2026-12-03",
            pay_date="2026-12-07",
            amount=2,
        )
        with self.assertRaisesRegex(ValueError, "share basis"):
            tick(st, D2, 200, actions=[div, split])
        for basis, value in [("pre_split", 14), ("post_split", 7)]:
            for events in (
                [split, {**div, "share_basis": basis}],
                [{**div, "share_basis": basis}, split],
            ):
                updated = tick(st, D2, 200, actions=events)
                self.assertEqual(updated["totals"]["dividends"], value)
                self.assertEqual(updated["positions"]["EQ"], 3)

    def test_late_cancellation_cannot_remove_an_earlier_fill(self):
        st = tick(initial_state(10000), D0, 100)
        st = submit(st, order("dated", [("EQ", 3)]))
        late = cancel(st, "dated", at="2026-12-02T18:00:00-05:00")
        with self.assertRaisesRegex(ValueError, "precedes"):
            tick(late, D1, 100)
        self.assertEqual(tick(st, D1, 100)["fills"][0]["quantity"], 3)

    def test_depth_shared_and_partial_lifetime(self):
        st = tick(initial_state(10000), D0, 100)
        for i in ("one", "two"):
            st = submit(st, order(i, [("EQ", 3)], expires=D2, tif="GTC", partial=True))
        st = advance(st, at=D1, quotes={"EQ": q(D1, 100, depth=4)})
        self.assertEqual(st["positions"]["EQ"], 4)
        self.assertEqual(st["orders"]["two"]["status"], "partially_filled")
        self.assertEqual(tick(st, D2, 101)["positions"]["EQ"], 6)
        self.assertEqual(
            cancel(st, "two", at=D1)["orders"]["two"]["status"], "canceled"
        )
        st = tick(initial_state(1000), D0, 100)
        st = submit(st, order("noq", [("EQ", 1)]))
        self.assertEqual(
            advance(st, at=D1, quotes={})["orders"]["noq"]["status"], "unfilled"
        )
        st = submit(st, order("fraction", [("EQ", 0.0001)]))
        self.assertEqual(st["orders"]["fraction"]["status"], "rejected")

    def test_cash_settlement_and_missing_held_mark(self):
        qs = lambda d: {s: q(d, 100) for s in ("EQ", "EF")}
        st = advance(initial_state(1005), at=D0, quotes=qs(D0))
        st = advance(submit(st, order("buy", [("EQ", 10)])), at=D1, quotes=qs(D1))
        with self.assertRaisesRegex(ValueError, "fresh mark"):
            advance(st, at=D2, quotes={})
        st = submit(st, order("sell", [("EQ", -10)], D1, D2))
        st = submit(st, order("rotate", [("EF", 9)], D1, D2))
        st = advance(st, at=D2, quotes=qs(D2))
        self.assertEqual(st["orders"]["rotate"]["reason"], "insufficient settled cash")
        self.assertGreater(st["metrics"]["unsettled"], 990)
        st = advance(
            submit(st, order("fresh", [("EF", 9)], D2, D3)), at=D3, quotes=qs(D3)
        )
        self.assertEqual(st["positions"]["EF"], 9)
        self.assertEqual(settlement_date(date(2024, 5, 24)), "2024-05-29")
        with self.assertRaisesRegex(ValueError, "regular"):
            regular("2026-11-27T14:00:00-05:00")

    def test_short_dividends_borrow_and_recall(self):
        st = tick(initial_state(10000, margin=True, max_leverage=2), D0, 100)
        st = tick(submit(st, order("short", [("EQ", -20)])), D1, 100)
        self.assertEqual(st["positions"]["EQ"], -20)
        ex = dict(
            id="div",
            kind="dividend",
            symbol="EQ",
            known_at=D1,
            effective_date="2026-12-03",
            amount=2.0,
            pay_date="2026-12-07",
        )
        st = advance(
            st,
            at=D2,
            quotes={"EQ": q(D2, 130, borrow_rate=0.12, borrow_available=0)},
            actions=[ex],
        )
        self.assertAlmostEqual(st["totals"]["borrow"], 2000 * 0.12 / 365)
        self.assertEqual(st["totals"]["dividends"], -40)
        self.assertEqual(st["force_symbols"], ["EQ"])
        st = tick(st, D3, 150)
        self.assertEqual(st["positions"]["EQ"], 0)
        self.assertLess(st["totals"]["realized_pnl"], -1000)
        self.assertTrue(
            all(f["decision_id"] and f["opportunity_id"] for f in st["fills"])
        )

    def test_maintenance_change_debit_financing_and_default(self):
        st = tick(
            initial_state(25000, margin=True, max_leverage=2),
            D0,
            100,
            rates={"cash_rate": 0.03, "debit_spread": 0.035},
        )
        st = tick(submit(st, order("lever", [("EQ", 450)])), D1, 100)
        self.assertEqual(st["positions"]["EQ"], 450)
        ev = dict(
            id="raised",
            kind="margin_terms",
            symbol="EQ",
            effective_date="2026-12-03",
            known_at=D1,
            initial=0.8,
            maintenance=0.7,
        )
        st = tick(st, D2, 100, actions=[ev])
        self.assertGreater(st["totals"]["financing"], 3)
        self.assertEqual(st["force_symbols"], ["EQ"])
        st = tick(st, D3, 20)
        self.assertTrue(st["default"])
        self.assertIsNone(st["metrics"]["effective_leverage"])
        self.assertEqual(st["positions"]["EQ"], 0)
        self.assertEqual(st["metrics"]["buying_power_stock"], 0)

    def test_split_rounding_credit_and_no_double_dividend(self):
        st = tick(initial_state(10000, fractional=False), D0, 100)
        st = tick(submit(st, order("share", [("EQ", 7)])), D1, 100)
        act = dict(
            id="rev",
            kind="split",
            symbol="EQ",
            known_at=D1,
            effective_date="2026-12-03",
            ratio=0.5,
        )
        st = tick(st, D2, 200, actions=[act])
        self.assertEqual(st["positions"]["EQ"], 3)
        self.assertTrue(any(abs(r["amount"] - 100) < 1e-8 for r in st["receivables"]))
        tr = advance(
            initial_state(1000),
            at=D0,
            quotes={"EQ": q(D0, 100)},
            instruments={"EQ": {"price_basis": "total_return"}},
        )
        with self.assertRaisesRegex(ValueError, "double-count"):
            tick(tr, D2, 200, actions=[act])

    def test_integer_multileg_physical_expiry_and_concurrent_shares(self):
        instruments = {"C100": spec(100), "C110": spec(110), "P95": spec(95, "put")}
        st = advance(
            initial_state(25000, margin=True, max_leverage=2),
            at=D0,
            quotes=chain(D0),
            instruments=instruments,
        )
        invalid = submit(st, order("fraction", [("C100", 0.5)]))
        self.assertEqual(invalid["orders"]["fraction"]["status"], "rejected")
        st = submit(
            st, order("mixed", [("EQ", 30), ("C100", 1), ("C110", -1), ("P95", 1)])
        )
        book = chain(D1)
        book["C110"]["depth"] = 0
        missed = advance(st, at=D1, quotes=book)
        self.assertFalse(missed["fills"])
        st = advance(st, at=D1, quotes=chain(D1))
        self.assertEqual(len(st["fills"]), 4)
        st = advance(st, at=D2, quotes=chain(D2, 112))
        st = advance(st, at=D3, quotes=chain(D3, 120))
        self.assertEqual(
            st["positions"], {"EQ": 30.0, "C100": 0.0, "C110": 0.0, "P95": 0.0}
        )
        ev = [e for e in st["events"] if e["kind"] == "contract_expiry"]
        self.assertEqual(
            sorted(e["delivered_quantity"] for e in ev), [-100.0, 0.0, 100.0]
        )
        self.assertAlmostEqual(sum(e["cash"] for e in ev), 1000)

    def test_missing_option_bid_terms_and_cash_settlement_reference(self):
        inst = {"P95": spec(95, "put", "cash")}

        def tape(d, spot=100):
            return {s: q for s, q in chain(d, spot).items() if s in ("EQ", "P95")}

        st = advance(initial_state(10000), at=D0, quotes=tape(D0), instruments=inst)
        pending = submit(st, order("put", [("P95", 1)]))
        with self.assertRaisesRegex(ValueError, "pending instrument terms"):
            advance(
                pending,
                at=D1,
                quotes=tape(D1),
                instruments={"P95": spec(80, "put", "cash")},
            )
        st = advance(pending, at=D1, quotes=tape(D1))
        sell = submit(st, order("sell", [("P95", -1)], D1, D2))
        x = tape(D2)
        x["P95"]["bid"] = 0
        st = advance(sell, at=D2, quotes=x)
        self.assertEqual(
            st["orders"]["sell"]["reason"], "missing executable side price"
        )
        self.assertEqual(st["positions"]["P95"], 1)
        with self.assertRaisesRegex(ValueError, "underlying settlement mark"):
            advance(st, at=D3, quotes={"P95": tape(D3, 90)["P95"]})
        self.assertEqual(advance(st, at=D3, quotes=tape(D3, 90))["positions"]["P95"], 0)

    def test_early_assignment_and_cash_settled_expiry(self):
        inst = {"C100": spec(100), "C110": spec(110), "P95": spec(95, "put", "cash")}
        st = advance(
            initial_state(25000, margin=True, max_leverage=2),
            at=D0,
            quotes=chain(D0),
            instruments=inst,
        )
        st = advance(
            submit(st, order("spread", [("C100", 1), ("C110", -1), ("P95", 1)])),
            at=D1,
            quotes=chain(D1),
        )
        event = dict(
            id="asgn",
            kind="assignment",
            symbol="C110",
            quantity=1,
            known_at=D2,
            effective_date="2026-12-03",
        )
        st = advance(st, at=D2, quotes=chain(D2, 120), actions=[event])
        self.assertEqual(st["positions"]["EQ"], -100)
        self.assertEqual(st["positions"]["C110"], 0)
        st = advance(st, at=D3, quotes=chain(D3, 90))
        expiry = next(
            e
            for e in st["events"]
            if e["kind"] == "contract_expiry" and e["symbol"] == "P95"
        )
        self.assertAlmostEqual(expiry["cash"], 500)
        self.assertEqual(expiry["delivered_quantity"], 0)

    def test_adapters_contract_no_network_or_mutation(self):
        st = tick(initial_state(10000), D0, 100)
        o = order("a", [("EQ", 1)])
        frozen = json.dumps(st, sort_keys=True)
        for adapter in (MockAdapter(st), SimulationAdapter(st)):
            self.assertIsInstance(adapter, BrokerResearchInterface)
            self.assertEqual(adapter.balances()["nav"], 10000)
            self.assertEqual(adapter.positions(), {})
            self.assertEqual(
                adapter.buying_power()["actual_broker_eligibility"], "unknown"
            )
            self.assertTrue(adapter.eligibility("EQ")["in_model"])
            self.assertEqual(adapter.option_chain("EQ"), [])
            self.assertEqual(adapter.short_availability("EQ")["annual_fee"], 0.12)
            self.assertEqual(adapter.margin_requirements("EQ")["initial"], 1)
            self.assertEqual(adapter.preview_order(o)["status"], "modeled")
            self.assertIsNone(adapter.order_status("a"))
            self.assertTrue(adapter.reconcile([])["verified"])
            obtained = adapter.market_data("EQ")
            obtained["mark"] = 0
            self.assertEqual(adapter.market_data("EQ")["mark"], 100)
        self.assertEqual(json.dumps(st, sort_keys=True), frozen)
        a = SimulationAdapter(st)
        a.simulate_order(o)
        a.simulate_tick(at=D1, quotes={"EQ": q(D1, 100)})
        self.assertTrue(a.reconcile(a.state["fills"])["verified"])
        self.assertFalse(a.reconcile([])["verified"])
        self.assertFalse(
            a.reconcile([{**a.state["fills"][0], "price": 99}])["verified"]
        )

    def test_instrument_selection_keeps_rejections_and_no_trade(self):
        opp = dict(
            opportunity_id="hyp",
            version_id="v1",
            underlying="QQQ",
            direction="bullish",
            status="PROPOSED",
            created_at=D0,
        )
        caps = dict(
            quotes={"QQQ": q(D0, 100), "TQQQ": q(D0, 50, spot=100, delta=1.5)},
            target_weight=0.5,
        )
        out = {
            r["method"]: r
            for r in compare_opportunity(
                opp, capital=25000, spot=100, capabilities=caps
            )
        }
        self.assertEqual(out["ordinary"]["status"], "modeled_feasible")
        self.assertEqual(out["leveraged_etf"]["modeled_units"], 83)
        self.assertEqual(out["short"]["status"], "inapplicable")
        self.assertEqual(out["long_call"]["status"], "theoretical")
        self.assertEqual(out["cash"]["status"], "no_trade")
        self.assertLess(
            out["leveraged_etf"]["path_payoffs_usd"]["whipsaw"],
            out["leveraged_etf"]["path_payoffs_usd"]["flat"],
        )
        self.assertLess(
            out["long_call"]["path_payoffs_usd"]["flat"],
            out["long_call"]["path_payoffs_usd"]["vol_jump"],
        )
        reduced = compare_opportunity(
            {
                **opp,
                "direction": "reduce_long",
                "implementation": {"symbol": "TQQQ", "side": "sell"},
            },
            capital=1000,
            spot=100,
            capabilities={**caps, "target_weight": 0, "held_quantity": 4},
        )[0]
        self.assertEqual(
            (reduced["symbol"], reduced["modeled_units"], reduced["status"]),
            ("TQQQ", -4, "modeled_feasible"),
        )
