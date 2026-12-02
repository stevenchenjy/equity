"""Independent adversarial integration cases. All security, price and ledger evidence is synthetic."""

import math
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.phase_vi.engines.fixtures import sample_registry
from experiments.phase_vi.execution import simulator
from experiments.phase_vi.shadow import books, journal, market, outcomes
from experiments.phase_vi.shadow.common import (
    ANCHOR,
    NY,
    POLICY,
    close,
    digest,
    next_session,
    previous_session,
)

REGISTERED = "2026-12-02T16:00:00+00:00"
D1 = next_session(ANCHOR)
D2 = next_session(D1)


def market_for(day, names=(), shock=None):
    """Same date always has the same mark, even when it appears in another day's history."""
    days = [day]
    for _ in range(85):
        days.append(previous_session(days[-1]))
    days.reverse()
    group = set(POLICY["universe"]) | {"EXM", "EXR"} | set(names)
    output = {}
    at = (close(day) + timedelta(hours=2)).isoformat()
    for sym in group:
        trend = {"SH": -0.06, "GLD": 0.05, "IEF": 0.03}.get(sym, 0.12)

        def value(d):
            i = (d - date(2026, 8, 1)).days
            if sym == "EXM":
                return 40.0 + 0.008 * i + 0.04 * math.sin(i)
            return 100.0 + trend * i + 0.35 * math.sin(i * 0.53)

        marks = [{"date": str(d), "close": value(d)} for d in days]
        if shock and sym in shock:
            marks[-1]["close"] *= 1 + shock[sym]
        last = marks[-1]["close"]
        prior = marks[-2]["close"]
        output[sym] = dict(
            bars=marks,
            mark=last,
            mark_asof=close(day).isoformat(),
            available_at=at,
            volume=10_000_000,
            daily_return=last / prior - 1,
            actions=[],
            sha256=digest([sym, marks]),
            session=str(day),
        )
    return output


def empty(at):
    return dict(
        status="ok",
        cutoff=at,
        events=[],
        head=digest("empty"),
        registered_at=REGISTERED,
    )


def native(day, action="ACTIONABLE_BUY", cutoff=None):
    t = lambda h, m=0: datetime(
        day.year, day.month, day.day, h, m, tzinfo=NY
    ).isoformat()
    reg = sample_registry(action)
    reg["registered_at"] = REGISTERED
    reg["cutoff"] = cutoff or t(11)
    reg["head"] = digest([day.isoformat(), action])
    for e in reg["events"]:
        e["source_time"] = t(10)
        e["sealed_at"] = t(10, 5)
        if e["origin"] == "capital_opportunity":
            e["raw"]["order_draft"].update(
                entry_window={
                    "starts_at": t(9, 30),
                    "ends_at": t(16),
                    "session": str(day),
                }
            )
    return reg


def pack(day, phase="close", reg=None, **kwargs):
    at = (
        close(day) + timedelta(hours=2)
        if phase == "close"
        else close(day) - timedelta(hours=5)
    ).isoformat()
    return dict(
        mode="synthetic",
        wall=at,
        day=str(day),
        phase=phase,
        timely=True,
        registry=reg or empty(at),
        market=market_for(day if phase == "close" else previous_session(day)),
        **kwargs,
    )


def records(events, kind):
    return [v for (k, _), v in events.items() if k == kind]


class IndependentShadow(unittest.TestCase):
    def test_no_entry_on_own_close_and_same_day_cash_alternative(self):
        base = books.initial()
        anchor, events, summ = books.step(base, pack(ANCHOR), {})
        self.assertEqual(anchor["sessions"], 0)
        self.assertFalse(records(events, "fill"))
        self.assertEqual(summ["performance"]["A"]["nav"], POLICY["capital"])
        state, events, _ = books.step(anchor, pack(D1), {})
        fill = next(f for f in records(events, "fill") if f["book"] == "A")
        o = anchor["books"]["A"]["orders"][fill["order_id"]]["request"]
        self.assertLess(
            datetime.fromisoformat(o["created_at"]), datetime.fromisoformat(fill["at"])
        )
        self.assertEqual(fill["decision_id"], o["decision_id"])
        self.assertEqual(fill["opportunity_id"], o["opportunity_id"])
        self.assertGreater(state["books"]["A"]["positions"]["SPY"], 0)
        for attrib in records(events, "valuation")[0]["attribution"].values():
            self.assertAlmostEqual(
                sum(attrib["dollars"].values()), attrib["net_change"]
            )

    def test_native_intraday_submission_canceled_by_preclose_hold(self):
        anchor, _, _ = books.step(books.initial(), pack(ANCHOR), {})
        intraday = pack(D1, "intraday", native(D1))
        intrast, events, summary = books.step(anchor, intraday, {})
        self.assertIsNone(summary)
        self.assertFalse(records(events, "fill"))
        self.assertTrue(intrast["books"]["B"]["orders"])
        self.assertFalse(any(row["book"] != "B" for row in records(events, "order")))
        until = (close(D1) - timedelta(microseconds=1)).isoformat()
        held = native(D1, "HOLD", until)
        closed, events, _ = books.step(
            intrast, pack(D1, reg=held, preclose_registry=held), {}
        )
        self.assertTrue(records(events, "cancellation"))
        self.assertFalse(any(f["book"] == "B" for f in records(events, "fill")))
        self.assertFalse(closed["books"]["B"]["positions"].get("EXM", 0))

    def test_native_timed_limit_closes_only_on_unchanged_original_terms(self):
        anchor, _, _ = books.step(books.initial(), pack(ANCHOR), {})
        intrast, _, _ = books.step(anchor, pack(D1, "intraday", native(D1)), {})
        until = (close(D1) - timedelta(microseconds=1)).isoformat()
        original = native(D1, cutoff=until)
        closed, events, _ = books.step(
            intrast, pack(D1, reg=original, preclose_registry=original), {}
        )
        found = [f for f in records(events, "fill") if f["book"] == "B"]
        self.assertEqual(len(found), 1)
        self.assertLessEqual(found[0]["quantity"], 2.0)
        self.assertEqual(closed["books"]["B"]["positions"]["EXM"], 2.0)
        self.assertFalse(closed["books"]["B"]["orders"])

    def test_future_decision_receipt_survives_quote_translation(self):
        q = market_for(ANCHOR)
        q["EXM"]["available_at"] = (close(D1) + timedelta(hours=1)).isoformat()
        quote = market.quote_map(q)["EXM"]
        self.assertEqual(quote.get("available_at"), q["EXM"]["available_at"])
        anchor, _, _ = books.step(books.initial(), pack(ANCHOR), {})
        p = pack(D1, "intraday", native(D1))
        p["market"] = q
        with self.assertRaisesRegex(ValueError, "future|receipt|cutoff"):
            books.step(anchor, p, {})

    def test_projection_of_regime_exit_cannot_open_a_short(self):
        from experiments.phase_vi.engines.daily import evaluate_day
        from experiments.phase_vi.engines.fixtures import (
            market as engine_market,
        )
        from experiments.phase_vi.engines.fixtures import (
            profile,
        )

        quote_source = market_for(ANCHOR)
        quotes = market.quote_map(quote_source)
        wall = (close(ANCHOR) + timedelta(hours=2)).isoformat()
        engine_source = engine_market(-1)
        for q in engine_source.values():
            q["available_at"] = wall
        p = profile()
        p["beta_available_at"] = wall
        op = next(
            r
            for r in evaluate_day(str(ANCHOR), wall, wall, engine_source, None, p)
            if r["engine"] == "C"
        )
        state = books.initial()
        calls = []
        books.process_book(
            "D",
            state,
            [op],
            pack(ANCHOR),
            quote_source,
            quotes,
            0.15,
            lambda k, i, r: calls.append((k, r)) or digest([k, i]),
        )
        self.assertFalse(state["books"]["D"]["orders"])
        self.assertTrue(
            any(k == "allocation" and row["units"] == 0 for k, row in calls)
        )

    def test_existing_inverse_and_geared_longs_can_liquidate_without_short_authority(
        self,
    ):
        from experiments.phase_vi.engines.daily import evaluate_day

        opening = market.quote_map(market_for(ANCHOR))
        ending = market_for(D1, shock={"QQQ": -0.10})
        q1 = market.quote_map(ending)
        q2 = market.quote_map(market_for(D2))
        at = (close(ANCHOR) + timedelta(hours=2)).isoformat()
        wall = (close(D1) + timedelta(hours=2)).isoformat()
        package = pack(D1)
        package["market"] = ending
        p = dict(
            allow_hedge=True,
            portfolio_beta=0.5,
            beta_sha256=digest("synthetic held book"),
            beta_available_at=wall,
        )
        opportunities = evaluate_day(str(D1), wall, wall, ending, None, p)
        for sym, b, eng in [("SH", "E", "D"), ("TQQQ", "D", "C")]:
            state = books.initial()
            seed = simulator.advance(
                state["books"][b], at=close(ANCHOR).isoformat(), quotes=opening
            )
            enter = dict(
                id="seed/" + sym,
                decision_id="fixture",
                opportunity_id="fixture",
                created_at=at,
                information_cutoff=at,
                eligible_at=close(D1).isoformat(),
                expires_at=close(D1).isoformat(),
                legs=[dict(symbol=sym, quantity=2)],
                type="market",
                tif="DAY",
                partial=True,
            )
            seed = simulator.submit(seed, enter, quotes=opening)
            state["books"][b] = simulator.advance(
                seed, at=close(D1).isoformat(), quotes=q1
            )
            self.assertEqual(state["books"][b]["positions"][sym], 2.0)
            state["inventory"][b][eng] = {sym: 2.0}
            op = next(r for r in opportunities if r["engine"] == eng)
            self.assertEqual(op["implementation"]["target_weight"], 0.0)
            events = []
            books.process_book(
                b,
                state,
                [op],
                package,
                ending,
                q1,
                0.15,
                lambda k, i, r: events.append((k, r)) or digest([k, i]),
            )
            ordered = [
                r for k, r in events if k == "order" and r["status"] == "accepted"
            ]
            details = [
                (k, r.get("reason"), r.get("chosen_method"), r.get("status"))
                for k, r in events
            ]
            self.assertEqual(len(ordered), 1, (sym, details))
            self.assertEqual(
                ordered[0]["request"]["legs"], [{"symbol": sym, "quantity": -2.0}]
            )
            settled = simulator.advance(
                state["books"][b], at=close(D2).isoformat(), quotes=q2
            )
            self.assertFalse(settled["positions"].get(sym, 0))

    def test_source_cursor_keeps_rejections_sealed_during_prior_fetch(self):
        from unittest.mock import MagicMock, patch

        from experiments.phase_vi.shadow import collector

        start = (close(ANCHOR) - timedelta(hours=2)).isoformat()
        source_clock = (close(ANCHOR) + timedelta(hours=1)).isoformat()
        finish = (close(ANCHOR) + timedelta(hours=1, minutes=6)).isoformat()
        prev = {
            "wall": finish,
            "registry": {"cutoff": source_clock, "head": digest("prior")},
        }
        # A source event could arrive at 17:03 while previous market retrieval ended at 17:06.
        stamp = (close(ANCHOR) + timedelta(hours=1, minutes=3)).isoformat()
        event = native(D1)["events"][-1]
        event["source_time"] = event["sealed_at"] = stamp
        state = {"last_day": str(ANCHOR), "sessions": 0, "books": {}}
        for when in [close(D1) + timedelta(hours=2), close(D1) - timedelta(hours=2)]:

            def seen(db, cutoff, registered, previous):
                snapshot = {"events": [event], "status": "ok"}
                retained = journal.compact_registry(snapshot, previous)["events"]
                self.assertEqual([item["id"] for item in retained], [event["id"]])
                raise StopIteration

            with (
                patch.object(
                    collector.journal,
                    "start",
                    return_value=(MagicMock(), {"registered_at": start}),
                ),
                patch.object(collector.journal, "head"),
                patch.object(
                    collector.journal,
                    "latest",
                    side_effect=lambda db, k: state if k == "state" else prev,
                ),
                patch.object(collector, "source", side_effect=seen),
                self.assertRaises(StopIteration),
            ):
                collector.capture_locked(None, None, when, None, lambda: when)

    def test_shared_symbol_remains_within_its_own_engine_budget(self):
        # Two B candidates share a 20% sleeve. A also uses SPY, which has a separate 60% budget.
        from copy import deepcopy

        from experiments.phase_vi.engines.daily import evaluate_day

        wall = (close(ANCHOR) + timedelta(hours=2)).isoformat()
        mkt = market_for(ANCHOR)
        reg = native(ANCHOR, cutoff=wall)
        for source_event in reg["events"]:
            source_event["source_time"] = (
                close(ANCHOR) - timedelta(hours=1)
            ).isoformat()
            source_event["sealed_at"] = (
                close(ANCHOR) - timedelta(minutes=55)
            ).isoformat()
        source = next(e for e in reg["events"] if e["origin"] == "capital_opportunity")
        source["raw"]["shares"] = 1000
        # Both DAY windows open in the next session so these sources are still eligible after the close.
        beg = (close(D1) - timedelta(hours=6)).isoformat()
        end = close(D1).isoformat()
        source["raw"]["order_draft"]["entry_window"] = dict(
            starts_at=beg, ends_at=end, session=str(D1)
        )
        source["raw"]["order_draft"]["entry_limit"] = 150
        second = deepcopy(source)
        second.update(
            ticker="SPY",
            id=digest("other native id"),
            source_id=source["source_id"].rsplit("/", 1)[0] + "/1",
            sha256=digest("second receipt"),
        )
        second["raw"]["ticker"] = "SPY"
        reg["events"].append(second)
        ops = evaluate_day(str(ANCHOR), wall, wall, mkt, reg, {})
        native_buys = [
            o for o in ops if o["engine"] == "B" and o["status"] == "PROPOSED"
        ]
        self.assertEqual({o["underlying"] for o in native_buys}, {"EXM", "SPY"})
        # Put the overlap first so aggregate B capital cannot disguise wrongly assigning the second name's budget.
        rows = sorted(ops, key=lambda o: o["underlying"] != "SPY")
        events = []
        books.process_book(
            "C",
            books.initial(),
            rows,
            pack(ANCHOR),
            mkt,
            market.quote_map(mkt),
            0.10,
            lambda k, i, v: events.append((k, v)) or digest([k, i]),
        )
        allocated = {v["opportunity_id"]: v for k, v in events if k == "allocation"}
        for o in native_buys:
            row = allocated[o["opportunity_id"]]
            self.assertAlmostEqual(row["weight"], 0.10)
            marked = mkt[o["underlying"]]["mark"]
            self.assertEqual(
                row["units"], math.floor(POLICY["capital"] * 0.10 / marked)
            )

    def test_signed_beta_benchmark_and_incomplete_primary(self):
        from experiments.phase_vi.shadow.attribution import benchmarks, checkpoint

        markets = {
            s: {"daily_return": 0.02} for s in ("SPY", "QQQ", "TQQQ", "IEF", "GLD")
        }
        betas = dict(A=1.0, B=-0.25, C=None, D=2.0, E=0.0)
        controls = benchmarks({}, markets, 3, betas)
        self.assertAlmostEqual(
            controls["matched_B"]["daily"], -0.25 * 0.02 + 1.25 * 0.03 * 3 / 365
        )
        self.assertAlmostEqual(
            controls["matched_D"]["daily"], 1.5 * 0.02 - 0.5 * 0.065 * 3 / 365
        )
        self.assertIsNone(controls["matched_C"]["nav"])
        betas["C"] = 0.5
        self.assertIsNone(benchmarks(controls, markets, 1, betas)["matched_C"]["nav"])
        sample = {
            "timely": True,
            "performance": {b: {"daily": 0.02} for b in "ABCDE"},
            "benchmarks": {"QQQ": {"daily": 0.01}},
        }
        rows = [sample] * 755 + [{**sample, "timely": False}]
        outcome = checkpoint(rows)
        self.assertEqual(outcome["late_sessions"], 1)
        for hypothesis in outcome["comparisons"]:
            self.assertEqual(hypothesis["status"], "incomplete_or_late")
            self.assertIsNone(hypothesis["p"])
            self.assertIsNone(hypothesis["holm_p"])

    def test_transaction_rollback_and_identical_retry(self):
        with TemporaryDirectory() as raw:
            db, _ = journal.start(Path(raw), REGISTERED, "synthetic", "test-only")
            try:
                p = pack(ANCHOR)
                key = "close/" + str(ANCHOR)

                def crash():
                    raise RuntimeError("synthetic crash")

                with self.assertRaises(RuntimeError):
                    journal.take(db, key, p, crash=crash)
                self.assertIsNone(journal.latest(db, "input"))
                self.assertEqual(
                    db.execute("SELECT count(*) FROM marks").fetchone()[0], 0
                )
                self.assertTrue(journal.take(db, key, p))
                first = journal.audit_replay(db)
                self.assertFalse(journal.take(db, key, p))
                with self.assertRaisesRegex(ValueError, "conflict"):
                    journal.take(db, key, dict(p, timely=False))
                self.assertEqual(first, journal.audit_replay(db))
            finally:
                db.close()

    def test_intraday_and_after_close_watch_origins(self):
        import sqlite3

        db = sqlite3.connect(":memory:")
        try:
            outcomes.schema(db)
            native_sale = dict(
                engine="B",
                source_link={"registry_decision_id": "x"},
                underlying="EXM",
                holding_period={"checkpoints": [1]},
                version_id="source_version",
                status="PROPOSED",
            )
            after_close = {
                **native_sale,
                "source_link": {"registry_decision_id": "y"},
                "version_id": "later_version",
            }
            # At 11 a.m. the last recorded regular close has session number 5.
            outcomes.watches(
                db,
                {("opportunity", "a"): native_sale},
                {"sessions": 5},
                {"phase": "intraday"},
                {},
            )
            # At 6 p.m. this evening's close has already been recorded as number 6.
            outcomes.watches(
                db,
                {("opportunity", "b"): after_close},
                {"sessions": 6},
                {"phase": "close"},
                {},
            )
            observed = dict(db.execute("SELECT version, origin FROM watches"))
            self.assertEqual(observed, {"source_version": 6, "later_version": 7})
        finally:
            db.close()

    def test_gap_never_becomes_zero_markout_even_if_ending_mark_exists(self):
        with TemporaryDirectory() as raw:
            db, _ = journal.start(Path(raw), REGISTERED, "synthetic", "test-only")
            try:
                db.execute(
                    "INSERT INTO watches VALUES (?,?,?,?,?,?)",
                    ("synthetic", "v", "EXM", 1, "[2]", "XLK"),
                )
                for n, d in [(1, ANCHOR), (2, D1), (3, D2)]:
                    m = {
                        s: {"mark": 50, "daily_return": r, "sha256": digest([s, n])}
                        for s, r in [("EXM", 0.03), ("SPY", 0.01), ("XLK", 0.02)]
                    }
                    if n == 2:
                        del m["EXM"]
                    outcomes.update(
                        db,
                        {"sessions": n},
                        {"phase": "close", "market": m, "wall": close(d).isoformat()},
                        {},
                    )
                item = journal.latest(db, "opportunity_outcome")
                self.assertEqual(item["status"], "coverage_gap")
                self.assertIsNone(item["return_absolute"])
                self.assertIsNone(item["excess_spy"])
                self.assertIsNone(item["mfe_close"])
                self.assertIsNone(item["mae_close"])
            finally:
                db.close()

    def test_derived_marks_detected_by_independent_replay(self):
        with TemporaryDirectory() as raw:
            db, _ = journal.start(Path(raw), REGISTERED, "synthetic", "test-only")
            try:
                journal.take(db, "close/" + str(ANCHOR), pack(ANCHOR))
                try:
                    db.execute("UPDATE marks SET ret=0.90 WHERE symbol='SPY'")
                    db.commit()
                except Exception:
                    return  # An immutable derived table can reject the damaging write itself.
                with self.assertRaises(ValueError):
                    journal.audit_replay(db)
            finally:
                db.close()
