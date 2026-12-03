import copy
from datetime import date, datetime
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from experiments.phase_vi.shadow.common import NY, close, stamp
from . import counterfactual as cf
from . import counterfactual_marks as marks

INITIAL = "2026-12-02T22:11:00+00:00"
ENROLL = "2026-12-03T00:10:00+00:00"
ANCHOR = "2026-12-03T23:05:00+00:00"
END = "2026-12-04T23:05:00+00:00"
NEXT = "2026-12-05T00:05:00+00:00"


def packet(at, slot, *, kind="monitor", v2=False):
    choices = [
        ("NVDA", "fundamental_compounder", "deferred"),
        ("QQQ", "tactical_directional_short", "no_action"),
        ("SH", "portfolio_hedge", "no_action"),
        ("BRBR", "fundamental_compounder", "rejected"),
        ("SPY", "strategic_beta", "no_action"),
    ]
    cases = []
    obs = []
    vs = []
    for sym, f, status in choices:
        c = dict(
            symbol=sym,
            case_family=f,
            horizon="1–20 sessions",
            status=status,
            decision_key=sym + "-key",
            uncertainty="No validated entry condition",
            source_cutoff=at,
        )
        cases.append(c)
        o = dict(
            symbol=sym, subject=sym, observation=kind, decision_id=sym + "-original"
        )
        obs.append(o)
        vs.append(
            dict(
                symbol=sym,
                opportunity_id=sym,
                new_decision=False,
                decision_id=o["decision_id"],
                version_id="v" + sym,
            )
        )
    p = dict(
        slot="intelligence/" + slot,
        started_at=at,
        sealed_at=at,
        research={"opportunities": cases},
        observations=obs,
        allocation={"alternatives": []},
    )
    if v2:
        p["resolution_registry"] = {"events": vs}
    return p


def store(db, p):
    b = json.dumps(p, sort_keys=True).encode()
    db.execute(
        "INSERT INTO bundles VALUES(?,?,?,?)",
        (p["slot"], p["sealed_at"], b, sha256(b).hexdigest()),
    )


def completed(db, p, prep=None):
    with db:
        p["counterfactual"] = cf.update(db, p, p["sealed_at"], prep)
        store(db, p)
    cf.verify(db, p)
    return p["counterfactual"]


def fake_quote(sym, first, last):
    prices = {
        "NVDA": 110,
        "SPY": 102,
        "XLK": 101,
        "QQQ": 90,
        "SH": 104,
        "BRBR": 90,
    }.get(sym, 100)
    day1 = date(2026, 12, 3)
    day2 = date(2026, 12, 4)
    data = [(day1, 100), (day2, prices)]
    selected = [(d, px) for d, px in data if first <= str(d) <= last]
    meta = {
        "symbol": sym,
        "currency": "USD",
        "instrumentType": "ETF" if sym in ("SPY", "SH", "QQQ", "XLK") else "EQUITY",
        "dataGranularity": "1d",
        "exchangeTimezoneName": "America/New_York",
        "regularMarketTime": int(close(selected[-1][0]).timestamp()),
    }
    c = [v for d, v in selected]
    r = {
        "meta": meta,
        "timestamp": [
            int(datetime.combine(d, datetime.min.time(), NY).timestamp())
            for d, v in selected
        ],
        "indicators": {"quote": [{"close": c}], "adjclose": [{"adjclose": c}]},
    }
    return json.dumps({"chart": {"error": None, "result": [r]}}).encode(), (
        ANCHOR if last == "2026-12-03" else END
    )


class Counterfactual(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name).resolve()
        self.db = sqlite3.connect(self.home / "db")
        self.addCleanup(self.db.close)
        self.db.execute(
            "CREATE TABLE bundles(slot TEXT PRIMARY KEY,asof TEXT,body BLOB,sha TEXT)"
        )
        cf.initialize(self.db)
        with self.db:
            store(self.db, packet(INITIAL, "initial", kind="initial"))

    def prepare(self, when, fn=fake_quote):
        return cf.prepare(
            self.db,
            self.home,
            when,
            registry_home=self.home / "missing",
            quote_loader=fn,
        )

    def test_retro_enrollment_then_immutable_directional_outcomes(self):
        p = packet(ENROLL, "v2", v2=True)
        before = completed(self.db, p, self.prepare(ENROLL))
        self.assertEqual(before["cohorts"], {"pre_registration": 5})
        self.assertEqual(before["next_unresolved_endpoint"], "2026-12-04")
        self.assertEqual(before["outcome_checkpoints"], 0)
        first = completed(
            self.db, packet(ANCHOR, "anchor", v2=True), self.prepare(ANCHOR)
        )
        self.assertEqual(first["outcome_checkpoints"], 0)
        self.assertEqual(self.prepare("2026-12-04T22:59:59Z")["marks"], {})
        final = completed(self.db, packet(END, "end", v2=True), self.prepare(END))
        self.assertEqual(final["outcome_checkpoints"], 5)
        rows = {r["symbol"]: r for r in final["completed"]}
        self.assertAlmostEqual(rows["NVDA"]["missed_upside"], 0.10)
        self.assertAlmostEqual(rows["QQQ"]["missed_upside"], 0.10)
        self.assertAlmostEqual(rows["QQQ"]["directional_excess"], 0.12)
        self.assertAlmostEqual(rows["BRBR"]["avoided_loss"], 0.10)
        self.assertAlmostEqual(rows["NVDA"]["sector_excess"], 0.09)
        self.assertIsNone(rows["SH"]["missed_upside"])
        self.assertAlmostEqual(rows["SH"]["security_return"], 0.04)
        self.assertIsNone(rows["SPY"]["actual_portfolio_impact"])
        self.assertEqual(
            final["by_horizon"]["1"]["pre_registration"]["directional_comparisons"], 3
        )
        self.assertEqual(
            final["by_horizon"]["5"]["pre_registration"]["calendar_matured"], 0
        )
        custody = cf.verify_sources(
            self.db, self.home, END, registry_home=self.home / "missing"
        )
        self.assertGreater(custody["public_links_verified"], 0)
        self.assertGreater(custody["public_payloads_verified"], 0)
        cf.verify(self.db, p)
        cf.initialize(self.db)
        self.assertEqual(cf.summary(self.db, ENROLL), before)
        self.assertEqual(
            self.prepare(NEXT, lambda *a: self.fail("already captured"))["marks"], {}
        )

    def test_partial_source_late_recovery_and_no_rolling_dates(self):
        early = packet(ENROLL, "initial-measure", v2=True)
        completed(self.db, early, self.prepare(ENROLL))

        def without_sector(s, *args):
            if s == "XLK":
                raise ValueError("source unavailable")
            return fake_quote(s, *args)

        e = packet(END, "partial", v2=True)
        out = completed(self.db, e, self.prepare(END, without_sector))
        self.assertEqual(out["outcome_checkpoints"], 5)
        self.assertIn("XLK", out["capture_status"]["source_errors"])
        n = next(x for x in out["completed"] if x["symbol"] == "NVDA")
        self.assertEqual(n["sector_status"], "awaiting_bars")
        self.assertIsNone(n["sector_excess"])
        new = completed(self.db, packet(NEXT, "recovery", v2=True), self.prepare(NEXT))
        nv = next(x for x in new["completed"] if x["symbol"] == "NVDA")
        self.assertEqual(nv["sector_status"], "observed")
        self.assertEqual(nv["origin_close"], "2026-12-03")
        self.assertEqual(nv["end_close"], "2026-12-04")
        cf.verify(self.db, e)

    def test_new_decision_while_revised_unchanged_not_enrolled(self):
        p = packet(ENROLL, "true-revision", v2=True)
        v = p["resolution_registry"]["events"][0]
        v.update(new_decision=True, decision_id="new-nvda")
        p["research"]["opportunities"][0]["status"] = "rejected"
        result = completed(self.db, p, self.prepare(ENROLL))
        self.assertEqual(result["cohorts"], {"pre_registration": 5, "prospective": 1})
        later = packet("2026-12-03T00:30:00Z", "revised-thesis", v2=True)
        later["resolution_registry"]["events"][0].update(
            version_id="revised-only", decision_id="new-nvda", new_decision=False
        )
        self.assertEqual(completed(self.db, later)["unique_decisions"], 6)
        bad = copy.deepcopy(p)
        bad["counterfactual"]["unique_decisions"] = 0
        with self.assertRaises(ValueError):
            cf.verify(self.db, bad)

    def test_frozen_mark_preference_hash_and_cutoff(self):
        reg = self.home / "frozen"
        reg.mkdir()
        db = sqlite3.connect(reg / "ledger.sqlite3")
        self.addCleanup(db.close)
        db.execute(
            "CREATE TABLE ledger(seq INTEGER,kind TEXT,id TEXT,sealed TEXT,body TEXT,prev TEXT,hash TEXT)"
        )
        d = "2026-12-03"
        m = {
            "symbol": "QQQ",
            "date": d,
            "previous": None,
            "gross": 1,
            "nominal_close": 100,
            "source_sha256": "a" * 64,
        }
        k = "QQQ/" + d
        raw = json.dumps(m)
        h = cf.key(["0" * 64, "market_mark", k, ANCHOR, raw])
        with db:
            db.execute(
                "INSERT INTO ledger VALUES(?,?,?,?,?,?,?)",
                (1, "market_mark", k, ANCHOR, raw, "0" * 64, h),
            )
        self.assertEqual(marks.read_frozen(reg, {k: None}, stamp(ENROLL)), {})
        got = marks.stage(
            {k: (k, "QQQ", None, d)},
            reg,
            self.home,
            stamp(ANCHOR),
            loader=lambda *a: self.fail("should use sealed mark"),
        )
        self.assertEqual(got["marks"][k]["source"], "frozen_phase_v")
        with db:
            db.execute("UPDATE ledger SET hash='wrong'")
        with self.assertRaises(ValueError):
            marks.read_frozen(reg, {k: None}, stamp(ANCHOR))

    def test_crash_before_bundle_uses_saved_same_vintage_data(self):
        completed(self.db, packet(ENROLL, "enroll", v2=True), self.prepare(ENROLL))
        initial = self.prepare(ANCHOR)
        retry = self.prepare(
            "2026-12-03T23:40:00+00:00",
            lambda *a: self.fail("must reuse first receipt after restart"),
        )
        self.assertEqual(initial["marks"], retry["marks"])
        p = packet(END, "end", v2=True)
        delayed = self.prepare(END)
        for r in delayed["marks"].values():
            if r["previous"] is None:
                self.assertEqual(r["source_available_at"], ANCHOR)
        done = completed(self.db, p, delayed)
        self.assertEqual(done["outcome_checkpoints"], 5)


if __name__ == "__main__":
    unittest.main()
