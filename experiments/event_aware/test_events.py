"""Regression cases for as-of evidence, paper execution, and the installed schedule."""

import sqlite3
from contextlib import closing
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch
from . import classifier as cl, portfolio as port, runtime as rt
from .instruments import routes
from experiments.operational_integration.operations import deploy

AT = datetime.fromisoformat("2026-12-04T10:00:00-05:00")


def quote(at, bid=39.9, ask=40.0, **extra):
    return dict(
        symbol="LIND",
        price=ask,
        open=39.0,
        rvol=4.0,
        move=0.1,
        asof=(at - timedelta(seconds=2)).isoformat(),
        received_at=at.isoformat(),
        bid=bid,
        ask=ask,
        bid_size=100,
        ask_size=100,
        venue="US",
        capacity=7,
        **extra,
    )


def decision(at):
    return dict(
        symbol="LIND",
        ticker="LIND",
        instrument="ordinary",
        multiplier=1,
        rule="relative_volume",
        category="abnormal_volume",
        hold=1,
        forecast=None,
        sealed=at.isoformat(),
        valid_day=str(AT.date()),
    )


class EventTests(unittest.TestCase):
    def test_lind_cash_terms_asof_and_termination(self):
        filing = dict(
            source="https://www.sec.gov/Archives/test",
            accepted=AT.isoformat(),
            items="1.01",
        )
        fs = cl.facts_from_filing(
            filing,
            b"Lindblad entered into a definitive agreement to be acquired. Its shareholders will receive $41.00 per share in cash.",
        )
        self.assertEqual(cl.classify(quote(AT), fs, AT)["cash_terms"], 41)
        self.assertEqual(
            cl.classify(quote(AT), fs, AT - timedelta(seconds=1))["category"],
            "abnormal_volume",
        )
        terminated = dict(
            filing,
            kind="deal_status_changed",
            accepted=(AT + timedelta(hours=1)).isoformat(),
        )
        self.assertIsNone(
            cl.classify({}, fs + [terminated], AT + timedelta(hours=2))["cash_terms"]
        )

    def test_no_surprise_or_squeeze_from_price(self):
        facts = cl.facts_from_filing(
            dict(accepted=AT.isoformat(), source="SEC", items="2.02"),
            b"EPS increased. We plan to request FDA approval.",
        )
        e = cl.classify(quote(AT), facts, AT)
        self.assertEqual(e["category"], "earnings_release")
        self.assertNotIn("possible_short_squeeze", e["inferred"])
        self.assertNotIn("regulatory", [f["kind"] for f in facts])

    def test_cash_deal_bypasses_adaptive_but_keeps_rank_control(self):
        q = quote(AT)
        e = cl.classify(q, rt.load("evidence.json")["LIND"], AT)
        cs, choices = rt.rank([q], {"LIND": e}, rt.load("model.json"))
        self.assertEqual(choices["volume_one"]["symbol"], "LIND")
        self.assertIsNone(choices["conditional_mean"])
        matrix = routes(q, e, None, 1, {}, dict(cash_quantity_at_sampled_price=7))
        self.assertAlmostEqual(
            matrix["ordinary"]["cash_close_scenario_usd"], 6.422958, places=5
        )
        self.assertIsNone(matrix["ordinary"]["expected_net_usd"])

    def test_later_regular_quote_cash_costs_and_settlement(self):
        p = port.initial()
        p["pending"] = decision(AT)
        log = []
        run = lambda at, q: port.advance(
            p, at.date(), at, {"LIND": q}, {}, lambda k, v: log.append((k, v))
        )
        run(AT, quote(AT))
        self.assertIsNone(p["position"])
        later = AT + timedelta(minutes=10)
        run(later, quote(later))
        self.assertEqual(p["position"]["qty"], 7)
        close = AT.replace(hour=15, minute=50)
        run(close, quote(close, 40.75, 40.8))
        self.assertEqual([k for k, _ in log], ["entry", "exit"])
        self.assertIsNone(p["position"])
        self.assertEqual(p["settles"], "2026-12-07")
        self.assertAlmostEqual(port.stats(p)["pnl"], p["exits"][0])

    def test_stale_cannot_fill_and_gate_rejects_wide_spread(self):
        p = port.initial()
        p["pending"] = decision(AT - timedelta(minutes=1))
        log = []
        later = AT + timedelta(minutes=10)
        port.advance(
            p, AT.date(), later, {"LIND": quote(AT)}, {}, lambda k, v: log.append(k)
        )
        self.assertIsNotNone(p["pending"])
        port.advance(
            p,
            AT.date(),
            later,
            {"LIND": quote(later, 37.0, 40.0)},
            {},
            lambda k, v: log.append(k),
        )
        self.assertEqual(log, ["reject_entry"])
        self.assertEqual(p["cash"], 290)

    def test_afterhours_and_unknown_capacity_cannot_fill(self):
        p = port.initial()
        p["pending"] = decision(AT - timedelta(seconds=20))
        q = quote(AT)
        del q["capacity"]
        port.advance(p, AT.date(), AT, {"LIND": q}, {}, lambda *a: None)
        self.assertIsNotNone(p["pending"])
        self.assertFalse(port.fresh(quote(AT.replace(hour=20)), AT.replace(hour=20)))

    def test_schedule_legacy_and_fast(self):
        with tempfile.TemporaryDirectory() as temp:
            p = Path(temp)
            old = deploy.job(p, p)
            (p / "experiments/event_aware").mkdir(parents=True)
            (p / "experiments/event_aware/runtime.py").touch()
            new = deploy.job(p, p)
            self.assertEqual(old["Label"], new["Label"])
            self.assertEqual(len(new["StartCalendarInterval"]), 42)
            self.assertTrue(rt.fast_window(AT.replace(minute=10)))
            self.assertFalse(rt.fast_window(AT.replace(hour=12, minute=46)))

    def test_immutable_registration(self):
        with closing(sqlite3.connect(":memory:")) as db:
            rt.setup(db)
            db.execute("update registrations set hash='wrong'")
            with self.assertRaisesRegex(ValueError, "configuration changed"):
                rt.setup(db)

    def test_close_persistence_and_no_retroactive_fills(self):
        at = AT.replace(hour=20)
        q = quote(at)
        q["sector"] = "Technology"
        broad = dict(
            status="completed",
            slot=str(at.date()) + "/close",
            shortlist=[q],
            deep={"instruments": {"options": {"LIND": {}}}},
            top_relative_volume=["LIND"],
        )
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(rt, "refresh", return_value={}),
            patch.object(rt, "shortlist_quotes", return_value=({}, {}, {})),
        ):
            path = Path(tmp)
            one = rt.run(path, lambda: at, broad)
            two = rt.run(path, lambda: at, broad)
            self.assertEqual(one, two)
            self.assertEqual(one["profiles"]["volume_one"]["regular_sessions"], 0)
            self.assertEqual(
                one["profiles"]["volume_one"]["pending"]["valid_day"], "2026-12-07"
            )
            with closing(sqlite3.connect(path / "event-aware/research.sqlite3")) as db:
                self.assertEqual(
                    db.execute("SELECT COUNT(*) FROM records").fetchone()[0], 1
                )
                self.assertEqual(
                    db.execute(
                        "SELECT COUNT(*) FROM ledger WHERE event='entry'"
                    ).fetchone()[0],
                    0,
                )

    def test_unpriced_counterfactual_is_terminal(self):
        with closing(sqlite3.connect(":memory:")) as db:
            rt.setup(db)
            watch = {"a": dict(symbol="LIND", due="2026-12-03", hold=1, profile="p")}
            rt.revisit(db, "slot", AT, AT.date(), {}, {"p": port.initial()}, watch)
            self.assertEqual(watch, {})
            self.assertEqual(
                db.execute("select event from ledger").fetchone()[0],
                "unpriced_counterfactual",
            )

    def test_instrument_requires_past_matched_advantage_and_capacity(self):
        from .alternatives import paired

        p = {
            "symbol": "NVDA",
            "hold": 1,
            "rule": "gap_continue",
            "category": "price_gap",
        }
        routes = {
            "NVDA": [{"ticker": "NVDL", "kind": "leveraged_etf", "multiplier": 1}]
        }
        with closing(sqlite3.connect(":memory:")) as db:
            rt.setup(db)
            qs = {"NVDL": quote(AT)}
            pending = {}
            args = (db, "slot", AT, AT.date(), qs, routes, pending, p, "2026-12-04")
            self.assertIsNone(paired(*args))
            for m in range(1, 7):
                for d in range(1, 6):
                    body = dict(
                        symbol="NVDA",
                        kind="leveraged_etf",
                        rule="gap_continue",
                        hold=1,
                        category="price_gap",
                        due=f"2026-{m:02d}-{d:02d}",
                        increment=1,
                    )
                    rt.log(db, "prior", "instruments", "paired_exit", body)
            self.assertEqual(paired(*args), ("NVDL", 1, "leveraged_etf"))
            qs["NVDL"]["capacity"] = 0
            self.assertIsNone(paired(*args))

    def test_two_regular_slots_do_not_fill_from_signal_quote(self):
        t = AT
        q = dict(quote(t), data_date=str(t.date()), sector="Technology")
        broad = dict(
            status="completed",
            slot=str(t.date()) + "/10-0",
            shortlist=[q],
            deep={"instruments": {"options": {"LIND": {}}}},
            top_relative_volume=["LIND"],
        )

        def probe(names, cap, book):
            return (
                {"LIND": dict(quote(t), data_date=str(t.date()))},
                {"LIND": {"cash_quantity_at_sampled_price": 7}},
                {},
            )

        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(rt, "refresh", return_value={}),
            patch.object(rt, "shortlist_quotes", side_effect=probe),
        ):
            path = Path(tmp)
            one = rt.run(path, lambda: t, broad)
            self.assertIsNone(one["profiles"]["volume_one"]["position"])
            t += timedelta(minutes=10)
            two = rt.run(path, lambda: t)
            self.assertEqual(two["profiles"]["volume_one"]["position"]["qty"], 7)
            again = rt.run(path, lambda: t)
            self.assertEqual(again, two)
            with closing(sqlite3.connect(path / "event-aware/research.sqlite3")) as db:
                self.assertEqual(
                    db.execute(
                        "select count(*) from ledger where event='entry' and profile='volume_one'"
                    ).fetchone()[0],
                    1,
                )
