import copy
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from experiments.phase_vi.shadow.common import stamp
from ..research.prices import close, market_url
from .cases import discovery, extra_candidates, resolve, source_inputs
from .case_notes import SOURCES

NOW = stamp("2026-12-02T23:50:00+00:00")


def case(sym="CRM", family="earnings_event"):
    return {
        "symbol": sym,
        "case_family": family,
        "status": "deferred",
        "horizon": "1–20 sessions",
        "uncertainty": "Issuer review outstanding",
        "thesis": "Review cash generation.",
    }


def research(*rows):
    return {"opportunities": list(rows), "as_of": NOW.isoformat()}


class Followup(unittest.TestCase):
    def test_initial_cases_and_cutoffs(self):
        pairs = (
            ("ETN", "fundamental_compounder", "1–3 years"),
            ("ETN", "operating_conversion", "1–4 quarters"),
            ("CRM", "earnings_event", "1–20 sessions"),
            ("SNOW", "earnings_event", "1–20 sessions"),
            ("RBRK", "fundamental_compounder", "1–3 years"),
            ("NVDA", "fundamental_compounder", "1–3 years"),
            ("GEV", "fundamental_compounder", "1–3 years"),
            ("ACM", "fundamental_compounder", "1–3 years"),
            ("SH", "portfolio_hedge", "1–5 sessions"),
            ("QQQ", "market_swing", "5–20 sessions"),
            ("QQQ", "tactical_directional_short", "1–5 sessions"),
            ("SPY", "strategic_beta", "1–3 years"),
        )
        r = research(*[dict(case(sym, kind), horizon=h) for sym, kind, h in pairs])
        found = resolve(r, NOW)
        self.assertEqual(len(found), 12)
        self.assertEqual(len({item["evidence_key"] for item in found}), 12)
        self.assertEqual(sum(x["has_new_evidence"] for x in found), 10)
        for x in found:
            for k in (
                "trigger",
                "confirmation",
                "invalidation",
                "evidence",
                "sources",
                "missing",
                "blockers",
                "scenarios",
            ):
                self.assertTrue(x[k], (x["symbol"], k))
            self.assertFalse(x["eligible_for_simulated_entry"])
        early = resolve(r, "2026-12-02T22:00:00+00:00")
        self.assertTrue(
            all(x["research_resolution"] == "monitoring_review_required" for x in early)
        )
        self.assertFalse(any(x["has_new_evidence"] for x in early))
        self.assertNotEqual(found[0]["scenarios"], found[1]["scenarios"])

    def test_economic_revision_not_a_quote_refresh(self):
        r = research(case())
        # Both sides of the price-only comparison include the evening issuer review.
        morning = "2026-12-03T14:59:00Z"
        a = resolve(r, morning)[0]
        r["opportunities"][0].update(price={"value": 171.99}, source_cutoff=morning)
        self.assertEqual(a["evidence_key"], resolve(r, morning)[0]["evidence_key"])
        doc = "https://www.sec.gov/Archives/edgar/data/123/000123456/quarter.htm"
        r["opportunities"][0]["citations"] = [
            {"title": "10-Q", "available_at": "2026-12-03T15:00:00Z", "url": doc}
        ]
        b = resolve(r, "2026-12-03T15:01:00Z")[0]
        self.assertNotEqual(a["evidence_key"], b["evidence_key"])
        self.assertEqual(b["research_resolution"], "new_filing_requires_reassessment")
        self.assertIn(doc, b["new_filing_urls"])
        self.assertEqual(b["scenarios"], [])
        # A new publication receipt for the already reviewed 8-K is only monitoring.
        r["opportunities"][0]["citations"][0]["url"] = (
            "https://www.sec.gov/Archives/edgar/data/1108524/000110852426000258/crm-20261202.htm"
        )
        self.assertEqual(
            a["evidence_key"], resolve(r, "2026-12-03T15:01:00Z")[0]["evidence_key"]
        )

    def test_first_post_event_close_registers_once(self):
        day = date(2026, 12, 3)
        r = research(case())
        mark = {
            "symbol": "CRM",
            "currency": "USD",
            "as_of": close(day).isoformat(),
            "source": market_url("CRM", day),
            "price": 180.0,
            "retrieved_at": "2026-12-03T21:00:59Z",
        }
        with TemporaryDirectory() as tmp:
            cache = Path(tmp).resolve() / "nonexistent"
            original = resolve(r, "2026-12-03T20:59:00Z", cache=cache)[0]
            r["opportunities"][0]["latest_independent_close"] = mark
            self.assertEqual(
                original["evidence_key"],
                resolve(r, "2026-12-03T21:00:20Z", cache=cache)[0]["evidence_key"],
            )
            later = resolve(r, "2026-12-03T21:10:00Z", cache=cache)[0]
            self.assertEqual(
                later["research_resolution"], "first_regular_reaction_observed"
            )
            self.assertNotEqual(original["evidence_key"], later["evidence_key"])
            self.assertTrue(
                any("−" in x or "-6.43%" in x for x in later["public_review_evidence"])
            )
            r["opportunities"][0]["price"] = {"value": 183}
            self.assertEqual(
                later["evidence_key"],
                resolve(r, "2026-12-04T15:00:00Z", cache=cache)[0]["evidence_key"],
            )

    def test_complete_market_rank_and_all_filings(self):
        d = {
            "independent_market_discovery": {
                "status": "complete",
                "complete": True,
                "fetched_at": NOW.isoformat(),
                "as_of_session": "2026-12-02",
                "top_stocks": [{"ticker": "AAA", "rank": 1}],
            },
            "research_opportunities": {
                "decision_candidates": [
                    {
                        "ticker": "BBB",
                        "state": "evidence_attached",
                        "instrument_kind": "stock",
                    }
                ]
            },
        }
        d["material_events"] = [
            {
                "ticker": t,
                "form": "8-K",
                "filing_date": "2026-12-02",
                "accession_number": t,
                "source_url": "https://www.sec.gov/Archives/edgar/data/123/" + t,
            }
            for t in ("AAA", "BBB", "CCC")
        ]
        i = source_inputs(d, {}, NOW, NOW.isoformat())
        self.assertEqual(extra_candidates(i, []), ["AAA"])
        self.assertEqual(len(i["filings"]), 3)
        r = {"discovery_inputs": i}
        rows = discovery(r, NOW)["leads"]
        keys = [v["evidence_key"] for v in rows]
        self.assertEqual(
            keys,
            [
                v["evidence_key"]
                for v in discovery(r, NOW + timedelta(minutes=3))["leads"]
            ],
        )
        self.assertFalse(
            any(
                x["kind"] == "material_filing"
                for x in discovery(r, NOW - timedelta(minutes=1))["leads"]
            )
        )
        d["independent_market_discovery"]["as_of_session"] = "2026-11-30"
        self.assertEqual(
            extra_candidates(source_inputs(d, {}, NOW, NOW.isoformat()), []), ["BBB"]
        )
        self.assertEqual(
            source_inputs(d, {}, NOW, (NOW + timedelta(minutes=1)).isoformat()), {}
        )

    def test_public_breadth_count_and_account_isolation(self):
        b = SOURCES["dec2_breadth"]
        self.assertEqual(len(b["raw_quote_digests"]), 101)
        self.assertEqual(sum(bool(x) for x in b["raw_quote_digests"].values()), 100)
        for field, count in (
            ("above_20_session_average", 69),
            ("advancing", 48),
            ("declining", 52),
        ):
            self.assertEqual(len(set(b[field])), count)
        r = research(case("BRBR", "fundamental_compounder"))
        private = "private broker account free text"
        r["discovery_inputs"] = {
            "as_of": NOW.isoformat(),
            "native": {"BRBR": {"blockers": [private]}},
        }
        row = resolve(r, NOW)[0]
        self.assertNotIn(private, str(row["public_review_evidence"]))
        self.assertEqual(row["native_conditions"], [private])
        self.assertIn("FY26", row["public_review_evidence"][0])

    def test_new_signed_valuation_has_own_identity(self):
        r = research(case())
        r["opportunities"][0].update(
            valuation={
                "status": "admitted_current",
                "method": "discounted cash flow",
                "horizon": "three years",
            },
            eligible_for_simulated_entry=True,
            citations=[
                {
                    "title": "Admitted issuer valuation",
                    "url": "local:company-valuation-admission/signed",
                    "available_at": NOW.isoformat(),
                }
            ],
            scenarios={
                k: {"target_price": p, "capital_comparison_eligible": True}
                for k, p in zip(("bear", "base", "bull"), (100, 150, 200))
            },
        )
        new = resolve(r, NOW)[0]
        self.assertEqual(new["research_resolution"], "admitted_valuation_reviewed")
        q = copy.deepcopy(r)
        q["opportunities"][0]["scenarios"]["base"]["target_price"] = 170
        self.assertNotEqual(resolve(q, NOW)[0]["evidence_key"], new["evidence_key"])


if __name__ == "__main__":
    unittest.main()
