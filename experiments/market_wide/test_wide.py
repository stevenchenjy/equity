import sqlite3
import unittest
from datetime import UTC, date, datetime
from experiments.market_wide.runtime import (
    advance,
    choices,
    normalize,
    rank,
    setup,
    previous,
)
from experiments.market_wide.common import ordinary


class BroadMarketTests(unittest.TestCase):
    def test_equity_directory(self):
        self.assertTrue(ordinary("BRK.B", "Berkshire Hathaway Class B"))
        self.assertFalse(ordinary("ABCD", "Acquisition Corp Warrants"))
        self.assertFalse(ordinary("ETF", "Example ETF"))

    def test_ranking_independent_of_symbol(self):
        vals = {
            f"X{i:02}": dict(
                symbol=f"X{i:02}", rvol=i, vol=0.5, price=10, move=0.01, adv=1e8
            )
            for i in range(15)
        }
        n, q, rv = rank(vals)
        self.assertEqual(n, 15)
        self.assertEqual(rv[0]["symbol"], "X14")
        self.assertEqual(len({a["symbol"] for a in q}), len(q))

    def test_stale_timestamp_can_never_execute(self):
        today = date(2026, 12, 3)
        now = datetime(2026, 12, 3, 17, tzinfo=UTC)
        raw = dict(
            data_date=str(today),
            equity_valid=True,
            last_price=10,
            prev_close_price=10,
            open_price=10,
            volume=200,
            bid_price=9.99,
            ask_price=10.01,
            bid_vol=20,
            ask_vol=20,
        )
        baseline = dict(volumes=[100] * 20, prices=[10] * 20, returns=[0] * 20)
        for age, live, fresh in [
            (10, True, True),
            (500, True, False),
            (10, False, False),
        ]:
            v = normalize(
                {"ABC": (raw, now, now.timestamp() - age)},
                {"ABC": baseline},
                "2026-12-02",
                today,
                live,
                {},
            )["ABC"]
            self.assertEqual(v["fresh"], fresh)
            self.assertEqual(v["rvol"], 2)
        self.assertIsNone(
            normalize(
                {"ABC": (raw, now, now.timestamp())},
                {"ABC": baseline},
                "2026-11-30",
                today,
                True,
                {},
            )["ABC"]["rvol"]
        )

    def test_adaptive_abstention_and_executable_decision(self):
        q = dict(symbol="ABC", rvol=3, vol=0.06, gap=0.04, move=0.05, price=11, open=10)
        d = choices(
            [q],
            {
                "columns": ["rule"],
                "cells": {"relative_volume": dict(lower=-0.1, mean=0.1)},
            },
            "up",
        )
        self.assertIsNone(d["adaptive_cash"])
        self.assertEqual(d["relative_volume"]["symbol"], "ABC")

    def test_decision_then_later_quote_then_exit(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        spec = setup(db)
        profiles = {}
        day = date(2026, 12, 3)
        advance(
            db,
            profiles,
            "a",
            day,
            False,
            True,
            {},
            dict(relative_volume=dict(symbol="ABC", rule="relative_volume")),
            spec,
        )
        pending = profiles["relative_volume"]["pending"]
        self.assertTrue(pending)
        quote = dict(
            fresh=True,
            asof="2026-12-04T20:00:00+00:00",
            ask=10.0,
            bid=9.98,
            ask_size=100,
            bid_size=100,
        )
        # Control the fixture seal to precede the next day's observed quote.
        pending["sealed"] = "2026-12-04T01:00:00+00:00"
        advance(
            db, profiles, "b", date(2026, 12, 4), True, False, {"ABC": quote}, {}, spec
        )
        pos = profiles["relative_volume"]["position"]
        self.assertEqual(pos["quantity"], 28)
        advance(
            db, profiles, "c", date(2026, 12, 4), True, False, {"ABC": quote}, {}, spec
        )
        self.assertEqual(
            db.execute("SELECT count(*) FROM ledger WHERE event='entry'").fetchone()[0],
            1,
        )
        quote.update(bid=11, asof="2026-12-08T19:00:00+00:00")
        advance(
            db, profiles, "d", date(2026, 12, 8), True, False, {"ABC": quote}, {}, spec
        )
        state = profiles["relative_volume"]
        self.assertIsNone(state["position"])
        self.assertEqual(state["settles"], "2026-12-09")
        self.assertAlmostEqual(state["cash"] - 290, state["exits"][0])

    def test_exchange_calendar(self):
        self.assertEqual(previous(date(2026, 11, 27)), date(2026, 11, 25))


class ObservationTests(unittest.TestCase):
    def test_history_request_preserves_completed_broker_bar_clock(self):
        from experiments.market_wide.depth import read_bars
        from unittest.mock import Mock

        reader = Mock()
        t = datetime(2026, 12, 3, 15, 0, tzinfo=UTC)

        def bar(at):
            return {
                "date": 20261203,
                "time_key": int(at.timestamp() * 1000),
                "open": 10,
                "high": 11,
                "low": 9,
                "close": 10,
                "volume": 1,
            }

        from datetime import timedelta

        reader.read.return_value = dict(
            received_at=t.isoformat(),
            payload_sha256="test",
            data={"kline_list": [bar(t), bar(t + timedelta(minutes=5))]},
        )
        r = read_bars(reader, ["ABC"], t.date())
        self.assertEqual(reader.read.call_args.args[1]["end"], "2026-12-04")
        self.assertEqual(len(r["ABC"]["bars"]), 1)
        self.assertEqual(r["ABC"]["bars"][0]["time_key"], int(t.timestamp() * 1000))

    def test_research_gate_uses_accession_once(self):
        import tempfile
        from pathlib import Path
        from experiments.market_wide.performance import summary
        from experiments.investment_intelligence.resolution.cases import lead

        at = datetime(2026, 12, 3, 20, tzinfo=UTC)
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "market-wide"
            root.mkdir()
            db = sqlite3.connect(root / "research.sqlite3")
            self.addCleanup(db.close)
            setup(db)
            filing = dict(
                form="8-K",
                items="2.02",
                accepted=at.isoformat(),
                source="https://www.sec.gov/test",
                accession="x",
            )
            import json

            for slot in ["a", "b"]:
                db.execute(
                    "INSERT INTO records VALUES(?,?)",
                    (slot, json.dumps(dict(deep={"filings": {"ABC": [filing]}}))),
                )
            db.commit()
            found = summary(Path(folder), at)["material_filings"]
            self.assertEqual(len(found), 1)
            self.assertEqual(
                found[0]["evidence_key"],
                lead("material_filing", "ABC", "x", "original source")["evidence_key"],
            )


class ReplayCutoffTests(unittest.TestCase):
    def test_sample_end_cannot_report_an_exit_from_future_bars(self):
        import sys
        from pathlib import Path
        import numpy as np
        import pandas as pd
        from types import SimpleNamespace

        from unittest.mock import patch

        # The historical scripts execute in their own interpreter. Keep old, same-named
        # registry modules from the publisher tests out of this isolated fixture.
        with (
            patch.dict(sys.modules),
            patch.object(sys, "path", [str(Path(__file__).parent), *sys.path]),
        ):
            for name in (
                "engine",
                "study",
                "signals",
                "market",
                "filings",
                "replay",
                "signals_wide",
            ):
                sys.modules.pop(name, None)
            from replay import Event, Leg, simulate
        days = pd.bdate_range("2026-11-23", periods=5)
        tape = SimpleNamespace(
            days=days,
            spy=pd.DataFrame({"open": [10.0] * 5, "close": [10.0] * 5}, index=days),
            data=lambda s: np.ones((5, 6)) * 1e8,
        )
        event = Event(
            1,
            4,
            "momentum",
            "ABC",
            "",
            "Technology",
            0.02,
            1e8,
            1,
            [Leg("ABC", 1, 10.0, (1.0, 1.02, 1.01, 0.0), (1.0, 1.0, 1.0, 1.0))],
            "missing held mark stress",
            False,
        )
        stats, legs, _, _ = simulate(
            tape, {1: [event]}, 290, days[1], days[2], collect=True
        )
        self.assertEqual(legs[0]["reason"], "sample end")
        self.assertAlmostEqual(legs[0]["pnl"], stats["pnl"])


if __name__ == "__main__":
    unittest.main()
