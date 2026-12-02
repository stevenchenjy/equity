import json, os, tempfile, unittest
from pathlib import Path
from datetime import date, datetime, timedelta
from . import live_source as live
from . import native, prices, registry
from experiments.phase_vi.engines.fixtures import (
    sample_registry,
    GENDIGEST,
    INTRADAY,
    EXPIRY,
)
from experiments.phase_v.registry.evaluate import markout
from experiments.phase_vi.shadow.common import close, stamp


class SourceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.dir = Path(self.temp.name).resolve()
        self.now = stamp("2026-12-02T22:30:00Z")
        self.day = date(2026, 12, 2)

    def bar(self, sym="EXM", value=30, day=None):
        day = day or self.day
        return json.dumps(
            {
                "chart": {
                    "error": None,
                    "result": [
                        {
                            "meta": {
                                "currency": "USD",
                                "symbol": sym,
                                "exchangeTimezoneName": "America/New_York",
                                "instrumentType": "EQUITY",
                                "dataGranularity": "1d",
                                "regularMarketTime": int(close(day).timestamp()),
                            },
                            "timestamp": [int(close(day).timestamp()) - 3600],
                            "indicators": {
                                "quote": [{"close": [value]}],
                                "adjclose": [{"adjclose": [23]}],
                            },
                        }
                    ],
                }
            }
        ).encode()

    def source_row(self):
        return {
            "symbol": "EXM",
            "status": "deferred",
            "decision_key": "test",
            "source_cutoff": INTRADAY,
            "citations": [],
            "eligible_for_simulated_entry": False,
            "valuation": {"financial_period": "2026-09-30"},
            "scenarios": {k: {} for k in ("bear", "base", "bull")},
            "price": {"value": 50, "at": close(self.day).isoformat()},
        }

    def test_public_close_nominal_receipt_and_session(self):
        close_row = prices.parse_close(self.bar(), "EXM", self.day, self.now)
        prices.custody.publish(
            self.dir / "2026-12-02.EXM.json",
            json.dumps(close_row).encode(),
            private=True,
        )
        self.assertEqual(
            prices.load_public_closes(self.now, ["EXM"], cache=self.dir)["EXM"][
                "price"
            ],
            30,
        )
        self.assertFalse(
            prices.load_public_closes(
                self.now - timedelta(seconds=1), ["EXM"], cache=self.dir
            )
        )
        self.assertFalse(
            prices.load_public_closes(self.now, ["../../EXM"], cache=self.dir)
        )
        for bad in ("XX", None, float("nan"), -1):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                prices.parse_close(self.bar(value=bad), "EXM", self.day, self.now)
        with self.assertRaises(ValueError):
            prices.parse_close(self.bar(), "AAA", self.day, self.now)
        wrong = json.loads(self.bar())
        wrong["chart"]["result"][0]["meta"]["dataGranularity"] = "1m"
        with self.assertRaises(ValueError):
            prices.parse_close(json.dumps(wrong).encode(), "EXM", self.day, self.now)
        with self.assertRaises(ValueError):
            prices.parse_close(
                self.bar(), "EXM", self.day, close(self.day) - timedelta(seconds=1)
            )
        with self.assertRaises(ValueError):
            prices.load_public_closes(
                self.now, [], cache=self.dir, for_day=date(2026, 12, 3)
            )

    def test_market_pair_cutoff_and_breadth(self):
        for d, v in ((self.day, 30), (date(2026, 12, 1), 20)):
            row = prices.parse_close(self.bar("QQQ", v, d), "QQQ", d, self.now)
            prices.custody.publish(
                self.dir / f"{d}.QQQ.json", json.dumps(row).encode(), private=True
            )
        m = {
            "coverage": {"breadth_names": 0},
            "regime": "unknown",
            "regime_status": "insufficient",
            "calendar": [],
            "sectors": [],
        }
        self.assertEqual(
            live.refresh_market(m, self.now, cache=self.dir)["sectors"][0][
                "close_change_pct"
            ],
            50,
        )
        self.assertEqual(
            live.refresh_market(m, self.now, cache=self.dir)["regime"], "unknown"
        )
        self.assertEqual(
            live.refresh_market(m, self.now - timedelta(seconds=1), cache=self.dir), m
        )

    def test_native_proposal_is_clock_bound_and_signed(self):
        snapshot = sample_registry()
        for action, side in (("ACTIONABLE_BUY", "buy"), ("EXIT_REVIEW", "sell")):
            snapshot = sample_registry(action)
            current = native.canonical_events(snapshot, GENDIGEST, stamp(INTRADAY))
            row = self.source_row()
            native.apply_native(row, current["EXM"], stamp(INTRADAY))
            self.assertEqual(row["native_terms"]["side"], side)
            self.assertEqual(row["eligible_for_simulated_entry"], side == "buy")
            self.assertEqual(row["eligible_for_simulated_reduction"], side == "sell")
            self.assertTrue(all(c["available_at"] for c in row["citations"]))
            closed = native.canonical_events(snapshot, GENDIGEST, stamp(EXPIRY))
            late = self.source_row()
            native.apply_native(late, closed["EXM"], stamp(EXPIRY))
            self.assertEqual(late["status"], "no_action")
        self.assertNotIn("EXR", current)
        self.assertFalse(
            native.canonical_events(snapshot, "mismatched", stamp(INTRADAY))
        )

    def test_independent_qqq_context_cannot_hide_a_native_etf_instruction(self):
        from unittest.mock import patch

        actual = native.canonical_events(sample_registry(), GENDIGEST, stamp(INTRADAY))[
            "EXM"
        ]
        actual["underlying"] = "QQQ"
        actual["implementation"]["symbol"] = "QQQ"
        with patch.object(
            registry, "audit", return_value=({"status": "unverified"}, {"QQQ": actual})
        ):
            got = live.build(
                stamp(INTRADAY),
                runtime=self.dir,
                cache=self.dir,
                registry_home=self.dir,
            )
        q = [q for q in got["opportunities"] if q["symbol"] == "QQQ"]
        self.assertEqual(
            {e["case_family"] for e in q},
            {"native_capital_review", "tactical_directional_short", "market_swing"},
        )
        self.assertEqual(
            [e["case_family"] for e in q if e["eligible_for_simulated_entry"]],
            ["native_capital_review"],
        )
        self.assertIn(
            "long term",
            next(
                e["horizon"] for e in q if e["case_family"] == "native_capital_review"
            ),
        )

    def test_original_held_observation_keeps_its_identity_across_release(self):
        at = stamp(INTRADAY)
        event = native.canonical_events(sample_registry("HOLD"), GENDIGEST, at)["EXM"]
        row = self.source_row()
        row["horizon"] = "1–3 years"
        original = row["decision_key"]
        native.apply_native(row, event, at)
        self.assertEqual(
            row["decision_key"],
            registry.digest(
                [original, "HOLD", event["reason"], None, row["status"], "EXM"]
            ),
        )

    def test_native_negative_missing_data_and_pending_filing(self):
        for action, expect in (
            ("REJECTED", "rejected"),
            ("THESIS_INVALIDATED", "rejected"),
            ("BLOCKED", "deferred"),
            ("HOLD", "no_action"),
        ):
            row = self.source_row()
            event = native.canonical_events(
                sample_registry(action), GENDIGEST, stamp(INTRADAY)
            )["EXM"]
            native.apply_native(row, event, stamp(INTRADAY))
            self.assertEqual(row["status"], expect)
            self.assertFalse(row["eligible_for_simulated_entry"])
        missing = sample_registry()
        del missing["events"][1]["raw"]["order_draft"]["trigger_rule"]
        row = self.source_row()
        native.apply_native(
            row,
            native.canonical_events(missing, GENDIGEST, stamp(INTRADAY))["EXM"],
            stamp(INTRADAY),
        )
        self.assertFalse(row["eligible_for_simulated_entry"])
        row = self.source_row()
        native.apply_native(
            row,
            native.canonical_events(sample_registry(), GENDIGEST, stamp(INTRADAY))[
                "EXM"
            ],
            stamp(INTRADAY),
            pending=True,
        )
        self.assertFalse(row["eligible_for_simulated_entry"])

    def test_adopted_grid_requires_authenticated_current_issuer_model(self):
        r = {
            "ticker": "EXM",
            "method": "FCF multiple",
            "horizon": "four quarters",
            "review_record_sha256": "a" * 64,
            "model_sha256": "b" * 64,
            "case_citations": {"base": {"source_id": "fixture"}},
            "scenario_prices": {"bear": 40, "base": 50, "bull": 61},
            "reviewed_at": "2026-12-01T22:00:00Z",
            "next_review_at": "2026-12-20T22:00:00Z",
            "financial_period_end": "2026-09-30",
        }
        r["record_sha256"] = registry.digest(r)
        proof = {
            k: r[k] for k in ("record_sha256", "review_record_sha256", "model_sha256")
        }
        proof["status"] = "admitted_current"
        row = self.source_row()
        row["eligible_for_simulated_entry"] = True
        live.adopt_targets(
            row, {"company_valuation_admission": json.dumps(proof)}, self.now, [r]
        )
        self.assertTrue(row["scenarios"]["bull"]["capital_comparison_eligible"])
        self.assertAlmostEqual(
            row["scenarios"]["bull"]["return_from_source_price"], 0.22
        )
        for bad in (
            {**r, "scenario_prices": {**r["scenario_prices"], "bear": 20}},
            {**r, "reviewed_at": EXPIRY},
        ):
            row = self.source_row()
            row["eligible_for_simulated_entry"] = True
            live.adopt_targets(
                row, {"company_valuation_admission": json.dumps(proof)}, self.now, [bad]
            )
            self.assertFalse(row["scenarios"]["bull"])
        row = self.source_row()
        row["eligible_for_simulated_entry"] = True
        live.adopt_targets(
            row,
            {"company_valuation_admission": json.dumps(proof)},
            stamp("2026-12-21T22:00:00Z"),
            [r],
        )
        self.assertFalse(row["scenarios"]["bull"])

    def test_incomplete_sources_and_calendar(self):
        r = live.build(
            self.now,
            ["XYZ", "XYZ"],
            runtime=self.dir,
            registry_home=self.dir,
            cache=self.dir,
        )
        xyz = next(q for q in r["opportunities"] if q["symbol"] == "XYZ")
        self.assertEqual(xyz["status"], "unsupported")
        self.assertFalse(xyz["eligible_for_simulated_entry"])
        self.assertTrue(xyz["citations"])
        self.assertIn("could not be verified", live.render(r))
        self.assertTrue(live.calendar(self.now))
        self.assertEqual(
            live.calendar(stamp("2026-12-10T17:00:00Z"))[0]["start"], "2027-01-26"
        )
        self.assertEqual(
            live.calendar(stamp("2026-12-10T17:00:00Z"))[0]["status"], "tentative"
        )
        self.assertFalse(live.calendar(stamp("2028-01-01T17:00:00Z")))
        self.assertFalse(live.calendar(stamp("2026-12-02T17:00:00Z")))
        with self.assertRaises(ValueError):
            live.build(datetime(2026, 12, 2), runtime=self.dir, registry_home=self.dir)
        self.assertEqual(
            len(
                set(
                    (q["symbol"], q["horizon"], q["case_family"])
                    for q in r["opportunities"]
                )
            ),
            len(r["opportunities"]),
        )

    def test_case_identity_ignores_quote_and_changes_on_filing(self):
        def make(price, accession=None):
            events = (
                {
                    "EXM": [
                        {
                            "filing_date": "2026-12-02",
                            "source_url": "https://www.sec.gov/",
                            "accession_number": accession,
                            "form": "8-K",
                        }
                    ]
                }
                if accession
                else {}
            )
            context = (
                {"watch_candidates": []},
                {"EXM": {"action": "BLOCKED"}},
                {},
                {},
                {},
                {},
                {},
                {
                    "EXM": {
                        "price": price,
                        "as_of": close(self.day).isoformat(),
                        "source": "independent",
                        "basis": "nominal",
                        "retrieved_at": self.now.isoformat(),
                    }
                },
                {},
                self.now,
                self.now.isoformat(),
                events,
            )
            return live.case("EXM", "example", "1–5 sessions", context)

        self.assertEqual(make(22)["decision_key"], make(26)["decision_key"])
        self.assertNotEqual(
            make(22)["decision_key"], make(22, "test-accession")["decision_key"]
        )

    def test_publication_receipt_and_mutable_source_cutoff(self):
        root = self.dir / "08_reviews/decision_publications.local"
        members = {}
        raw = {}
        import hashlib

        for member in (live.DAILY, live.CAPITAL):
            raw[member] = json.dumps({"generated_at": self.now.isoformat()}).encode()
            members[member] = hashlib.sha256(raw[member]).hexdigest()
        m = {"provenance": {"generated_at": self.now.isoformat()}, "members": members}
        rawm = json.dumps(m).encode()
        gen = root / "generations" / hashlib.sha256(rawm).hexdigest()
        gen.mkdir(parents=True)
        (gen / "manifest.json").write_bytes(rawm)
        for member, part in raw.items():
            (gen / Path(member).name).write_bytes(part)
        for f in gen.iterdir():
            os.utime(f, (self.now.timestamp(), self.now.timestamp()))
        (root / "current").symlink_to(gen, target_is_directory=True)
        self.assertTrue(live.publication(self.dir, self.now)[2])
        self.assertFalse(live.publication(self.dir, self.now - timedelta(seconds=1))[2])
        f = gen / Path(live.DAILY).name
        f.write_bytes(b"{}")
        os.utime(f, (self.now.timestamp(), self.now.timestamp()))
        with self.assertRaisesRegex(ValueError, "member mismatch"):
            live.publication(self.dir, self.now)

    def test_outcome_recomputed_and_early_or_incomplete_links_fail(self):
        t = "2026-12-02T16:00:00+00:00"
        raw = {"created_at": t, "market_session": "2026-12-01"}
        dec = registry.digest(["snapshot", "snap", raw])
        record = {
            "origin": "snapshot",
            "source_id": "snap",
            "source_time": t,
            "raw": raw,
            "action": "WAIT",
            "capture_cohort": "timely",
            "fields": {"forecast": None, "sector_etf": None},
            "ticker": "EXM",
            "decision_group": "g",
            "origin_session": "2026-12-02",
        }
        events = [("decision", dec, t, record)]
        days = ["2026-12-03", "2026-12-04"]
        series = {}
        for sym, gross in [("EXM", 1.06), ("SPY", 1.01)]:
            series[sym] = (
                {days[0]: (1.0, 100.0), days[1]: (gross, 100 * gross)},
                [],
                "a" * 64,
            )
            for i, d in enumerate(days):
                prev = days[i - 1] if i else None
                key = sym + "/" + (prev + "/" if prev else "") + d
                events.append(
                    (
                        "market_mark",
                        key,
                        d + "T23:00:00+00:00",
                        {
                            "symbol": sym,
                            "previous": prev,
                            "date": d,
                            "gross": gross if prev else 1.0,
                            "nominal_close": series[sym][0][d][1],
                            "source_sha256": "a" * 64,
                            "known_splits": [],
                        },
                    )
                )
        m = markout(record, days, lambda s: series[s], "2026-12-02")
        m["decision_id"] = dec
        end = stamp("2026-12-04T23:01:00+00:00")
        scored = ("outcome", dec + "/1", end.isoformat(), m)
        result = registry.summarize(events + [scored], end)
        self.assertEqual((result["outcomes_due"], result["observed_outcomes"]), (1, 1))
        with self.assertRaises(ValueError):
            registry.summarize(
                events + [(*scored[:3], {**m, "security_return": 0.14})], end
            )
        with self.assertRaises(ValueError):
            registry.summarize(events[:-1] + [scored], end)
        with self.assertRaises(ValueError):
            registry.summarize(
                events + [(*scored[:2], "2026-12-04T22:00:00+00:00", m)], end
            )

    def test_receipt_identity_and_publication_only(self):
        t = "2026-12-02T16:00:00+00:00"
        raw = {"origin_clock": "publication_only"}
        record = {
            "origin": "published_opportunity",
            "source_id": "x",
            "source_time": t,
            "raw": raw,
            "action": "WAIT",
            "capture_cohort": "publication_time_only",
            "fields": {"forecast": None, "sector_etf": None},
            "ticker": "EXM",
            "decision_group": "g",
            "origin_session": "2026-12-02",
        }
        row = (
            "decision",
            registry.digest(["published_opportunity", "x", raw]),
            t,
            record,
        )
        result = registry.summarize([row], stamp(t))
        self.assertEqual(result["capture_and_forecast"]["publication_only_clocks"], 1)
        with self.assertRaisesRegex(ValueError, "identity"):
            registry.summarize([row, row], stamp(t))
        with self.assertRaisesRegex(ValueError, "identity"):
            registry.summarize([("decision", "altered", t, record)], stamp(t))


if __name__ == "__main__":
    unittest.main()
