import sqlite3
import unittest
from copy import deepcopy
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.phase_vi.engines.daily import evaluate_day, read_registry
from experiments.phase_vi.engines.fixtures import (
    CLOSE,
    DAY,
    INTRADAY,
    SEAL,
    market,
    profile,
    sample_registry,
)
from experiments.phase_vi.engines.schema import (
    canonical,
    close_at,
    digest,
    validate,
)


def evaluate(book, *, reg=None, prof=None, phase="close", cutoff=None):
    at = cutoff or (CLOSE if phase == "close" else INTRADAY)
    return evaluate_day(DAY, at, at, book, reg, prof, phase)


def engine(rows, k, *, primary=False):
    return next(
        r
        for r in rows
        if r["engine"] == k
        and (not primary or (r["source_link"] or {}).get("canonical_current"))
    )


class TestEngines(unittest.TestCase):
    def test_frozen_direction_and_equality(self):
        for slope, c, d in [(1, 1.0, 0.0), (-1, 0.0, 0.25), (0, 0.0, 0.0)]:
            out = evaluate(market(slope), prof=profile())
            self.assertEqual(engine(out, "A")["implementation"]["target_weight"], 1.0)
            self.assertEqual(engine(out, "C")["implementation"]["target_weight"], c)
            self.assertEqual(engine(out, "D")["implementation"]["target_weight"], d)
            self.assertEqual(
                engine(out, "C")["implementation"]["side"], "buy" if c else "sell"
            )
            for item in out:
                validate(item)

    def test_halt_on_missing_future_or_nonfinite_market_data(self):
        for problem in ("missing", "future", "nan", "dup", "wrong_basis", "unsealed"):
            q = market()
            k = q["QQQ"]
            if problem == "missing":
                k["bars"].pop(24)
            if problem == "future":
                k["available_at"] = "2026-12-03T01:00:00Z"
            if problem == "nan":
                k["bars"][-1]["close"] = float("nan")
            if problem == "dup":
                k["bars"][-1] = k["bars"][-2]
            if problem == "wrong_basis":
                k["basis"] = "raw_close"
            if problem == "unsealed":
                k["sha256"] = "wrong"
            out = engine(evaluate(q), "C")
            self.assertEqual(out["status"], "DEFERRED")
            self.assertIsNone(out["implementation"])

    def test_unknown_beta_or_mandate(self):
        p = profile()
        del p["beta_sha256"]
        self.assertEqual(
            engine(evaluate(market(-1), prof=p), "D")["status"], "DEFERRED"
        )
        self.assertEqual(
            engine(evaluate(market(-1), prof={}), "D")["status"], "NO_ACTION"
        )
        p = profile()
        p["beta_available_at"] = "2026-12-03T03:00:00Z"
        self.assertEqual(
            engine(evaluate(market(-1), prof=p), "D")["status"], "DEFERRED"
        )

    def test_intraday_native_quantities_prices_expiry(self):
        for action, side, px in [
            ("ACTIONABLE_BUY", "buy", 50),
            ("ACTIONABLE_ADD", "buy", 50),
            ("REDUCE_REVIEW", "sell", 45),
            ("EXIT_REVIEW", "sell", 45),
        ]:
            r = sample_registry(action)
            out = evaluate({}, reg=r, phase="intraday")
            rec = engine(out, "B", primary=True)
            self.assertEqual(rec["status"], "PROPOSED")
            self.assertEqual(
                (
                    rec["implementation"]["side"],
                    rec["implementation"]["max_quantity"],
                    rec["implementation"]["limit_price"],
                ),
                (side, 2, px),
            )
            self.assertEqual(
                rec["source_link"]["registry_decision_id"], r["events"][1]["id"]
            )
            self.assertTrue(all(engine(out, k)["status"] == "NO_ACTION" for k in "ACD"))
            self.assertEqual(
                engine(evaluate({}, reg=r), "B", primary=True)["reason"],
                "original_day_draft_expired",
            )

    def test_nonaction_including_auxiliary_source(self):
        for act, status in [
            ("HOLD", "NO_ACTION"),
            ("NO_ACTION", "NO_ACTION"),
            ("BLOCKED", "DEFERRED"),
            ("rejected", "REJECTED"),
        ]:
            result = evaluate({}, reg=sample_registry(act), phase="intraday")
            original = engine(result, "B", primary=True)
            self.assertEqual(original["status"], status)
            self.assertIsNone(original["implementation"])
            rejected = next(
                r
                for r in result
                if r.get("source_action") == "rejected"
                and r["source_link"]["auxiliary_only"]
            )
            self.assertIsNone(rejected["implementation"])

    def test_no_programmatic_bypass_of_native_trigger(self):
        r = sample_registry()
        r["events"][1]["raw"]["order_draft"]["trigger_rule"] = (
            "Buy only if a new drug approval is confirmed"
        )
        out = engine(evaluate({}, reg=r, phase="intraday"), "B", primary=True)
        self.assertEqual(out["reason"], "unmodeled_native_instruction_condition")
        self.assertIsNone(out["implementation"])
        r = sample_registry("EXIT_REVIEW")
        r["events"][1]["raw"]["order_draft"]["entry_order_type"] = "STOP"
        self.assertIsNone(
            engine(evaluate({}, reg=r, phase="intraday"), "B", primary=True)[
                "implementation"
            ]
        )

    def test_identity_auxiliary_and_latest_source(self):
        r = sample_registry()
        rows = evaluate({}, reg=r, phase="intraday")
        self.assertEqual(rows, evaluate({}, reg=r, phase="intraday"))
        self.assertTrue(engine(rows, "A")["related_research"])
        for k in ["A", "C"]:
            self.assertTrue(
                all(
                    x["model_effect"] == "none"
                    for x in engine(rows, k)["related_research"]
                )
            )
        replacement = deepcopy(r["events"][0])
        replacement["source_id"] = digest("new")
        replacement["source_time"] = "2026-12-02T15:31:00Z"
        r["events"].append(replacement)
        rows = evaluate({}, reg=r, phase="intraday")
        self.assertFalse(any(x["status"] == "PROPOSED" for x in rows))

    def test_registration_and_timezone_fail_closed(self):
        r = sample_registry()
        r["registered_at"] = "2026-12-02T16:00:00Z"
        self.assertEqual(
            engine(evaluate({}, reg=r, phase="intraday"), "B")["reason"],
            "no_new_canonical_generation",
        )
        with self.assertRaises(ValueError):
            evaluate({}, cutoff="2026-12-02T23:00:00")
        self.assertEqual(close_at(date(2026, 11, 27)).hour, 13)
        o = evaluate(market(), cutoff="2026-12-03T05:30:00Z")
        self.assertEqual(engine(o, "A")["status"], "PROPOSED")
        with self.assertRaises(ValueError):
            evaluate(market(), cutoff="2026-12-03T15:00:00Z")

    def test_read_only_registry_snapshot_prefix_and_corruption(self):
        with TemporaryDirectory() as td:
            p = Path(td) / "source.sqlite3"
            db = sqlite3.connect(p)
            db.execute(
                "CREATE TABLE ledger(seq INTEGER,kind TEXT,id TEXT,sealed TEXT,body TEXT,prev TEXT,hash TEXT)"
            )
            e = sample_registry()["events"][1]
            b = {
                k: e[k]
                for k in [
                    "origin",
                    "source_id",
                    "source_time",
                    "ticker",
                    "action",
                    "capture_cohort",
                    "fields",
                    "raw",
                ]
            }
            prev = "0" * 64
            body = canonical(b)
            event = digest([prev, "decision", e["id"], SEAL, body])
            db.execute(
                "INSERT INTO ledger VALUES(?,?,?,?,?,?,?)",
                (1, "decision", e["id"], SEAL, body, prev, event),
            )
            db.commit()
            db.close()
            before = p.read_bytes()
            r = read_registry(p, CLOSE, registered_at="2026-12-02T14:00:00Z")
            self.assertEqual(r["events"][0]["sha256"], event)
            self.assertEqual(before, p.read_bytes())
            self.assertEqual(
                read_registry(p, "2026-12-02T14:00:00Z")["status"], "unavailable"
            )
            db = sqlite3.connect(p)
            db.execute("UPDATE ledger SET body='{}'")
            db.commit()
            db.close()
            with self.assertRaises(ValueError):
                read_registry(p, CLOSE)
