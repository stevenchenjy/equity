import json
import unittest
from dataclasses import replace
from datetime import timedelta

from .fixtures import AT, BASE, EXAMPLES, observations
from .readiness import MockEvidence, assess, stamp
from .source import top_of_book


class Readiness(unittest.TestCase):
    def grade(self, request, subject, field, **changes):
        rows = observations(request)
        matches = [
            i for i, r in enumerate(rows) if (r.subject, r.field) == (subject, field)
        ]
        self.assertEqual(len(matches), 1)
        idx = matches[0]
        if changes:
            rows[idx] = replace(rows[idx], **changes)
        else:
            rows.pop(idx)
        return assess(request, MockEvidence(rows))

    def test_complete_mock_and_removing_each_consumed_field(self):
        for request in EXAMPLES:
            rows = observations(request)
            grade = assess(request, MockEvidence(rows))
            self.assertEqual(grade["classification"], "modeled_feasible")
            self.assertFalse(grade["verified_executable_preflight"])
            self.assertFalse(grade["filled"])
            self.assertEqual(grade["decision_id"], request.decision_id)
            for record in rows:
                if record.receipt not in grade["used_receipts"]:
                    continue
                with self.subTest(
                    route=request.route, field=record.field, subject=record.subject
                ):
                    reduced = assess(
                        request, MockEvidence(x for x in rows if x != record)
                    )
                    self.assertEqual(reduced["classification"], "unavailable")

    def test_timing_context_receipt_and_venue(self):
        before = (stamp(AT) - timedelta(seconds=3)).isoformat()
        for change in (
            {"available_at": (stamp(AT) + timedelta(seconds=1)).isoformat()},
            {"asof": before, "available_at": before},
            {"valid_until": AT},
            {"context": "wrong"},
            {"receipt": "bad"},
            {"status": "throttled"},
            {"value": 0},
            {"value": float("nan")},
        ):
            self.assertEqual(
                self.grade(BASE, "QQQ", "ask", **change)["classification"],
                "unavailable",
            )
        for subject, field in [
            ("QQQ", "real_time_data_entitled"),
            ("account", "research_use_and_retention"),
            ("account", "read_only_grant"),
        ]:
            self.assertEqual(
                self.grade(BASE, subject, field, value=False)["classification"],
                "unavailable",
            )
        self.assertEqual(
            self.grade(BASE, "QQQ", "quote_basis", value="delayed")["classification"],
            "unavailable",
        )

    def test_claims_are_not_authenticated_by_mock(self):
        rows = [replace(o, origin="authorized") for o in observations(BASE)]
        with self.assertRaisesRegex(ValueError, "duplicate"):
            MockEvidence([rows[0], rows[0]])
        self.assertEqual(
            assess(BASE, MockEvidence(rows))["classification"], "modeled_feasible"
        )

        class Untrusted:
            def read(self, context, subject, field):
                return next(
                    (
                        r
                        for r in rows
                        if (r.context, r.subject, r.field) == (context, subject, field)
                    ),
                    None,
                )

            def authenticated_receipt(self, observation):
                return False

        self.assertEqual(assess(BASE, Untrusted())["classification"], "unavailable")

    def test_margin_locate_rules_and_sizing(self):
        for r, subject, field, v in [
            (BASE, "account", "debit_apr", -1),
            (BASE, "account", "available_margin_collateral_usd", 1),
            (EXAMPLES[3], "QQQ", "confirmed_locate_units", 0),
            (EXAMPLES[3], "QQQ", "recall_status", "recalled"),
            (EXAMPLES[1], "TQQQ", "ask_size", 1),
            (EXAMPLES[2], "SQQQ", "signed_multiple", 1),
            (replace(BASE, quantity=1.5), "QQQ", "fractional_eligible", False),
        ]:
            self.assertEqual(
                self.grade(r, subject, field, value=v)["classification"], "unavailable"
            )

    def test_two_leg_integrity_and_protection(self):
        opt = EXAMPLES[4]
        from experiments.phase_vi.execution.simulator import fingerprint

        for subject, field, v in [
            (fingerprint(opt.legs), "combo_source", "synthetic_sum"),
            (fingerprint(opt.legs), "combo_ask_debit", 12),
            ("C110", "expiry", "2027-01-15"),
            ("C100", "delta", -0.3),
            ("C110", "deliverable", "other"),
            ("C100", "ask_size", 0),
        ]:
            self.assertEqual(
                self.grade(opt, subject, field, value=v)["classification"],
                "unavailable",
            )
        self.assertEqual(
            self.grade(EXAMPLES[5], "QQQ", "held_shares", value=99)["classification"],
            "unavailable",
        )
        inverse = replace(EXAMPLES[5], quantity=5, symbol="SQQQ", legs=())
        self.assertEqual(
            assess(inverse, MockEvidence(observations(inverse)))["classification"],
            "modeled_feasible",
        )
        self.assertEqual(
            self.grade(inverse, "QQQ", "portfolio_beta_exposure_usd", value=10)[
                "classification"
            ],
            "unavailable",
        )
        with self.assertRaises(ValueError):
            assess(replace(opt, quantity=0.5), MockEvidence([]))
        with self.assertRaises(ValueError):
            assess(replace(opt, legs=(("C100", -1),)), MockEvidence([]))

    def test_transport_outages_defer(self):
        class Down:
            def read(self, *args):
                raise TimeoutError

        g = assess(BASE, Down())
        self.assertEqual(g["classification"], "unavailable")
        self.assertTrue(any("source unavailable" in b for b in g["blockers"]))


class Source(unittest.TestCase):
    def test_webapi_sizes_clock_venue_and_response_failures(self):
        event = int(stamp(AT).timestamp() * 1000)
        book = {
            "exchange": "NASDAQ",
            "bid_flag": 1,
            "ask_flag": 1,
            "exchange_data_time_ms": event,
            "order_volume_precision": 2,
            "bid_list": [{"price": 99, "volume": 150}],
            "ask_list": [{"price": 100, "volume": 250}],
        }
        payload = {"ret_code": 0, "data": [{"code": "US.QQQ", "books": [book]}]}

        def get(data=payload, http=200):
            return top_of_book(
                http,
                json.dumps(data).encode(),
                symbol="US.QQQ",
                exchange="NASDAQ",
                received_at=AT,
            )

        quote = get()
        self.assertEqual((quote["bid_size"], quote["ask_size"]), (1.5, 2.5))
        self.assertEqual(quote["asof"], stamp(AT).isoformat())
        for status, p in [
            (429, payload),
            (403, payload),
            (200, {**payload, "code": -11}),
            (200, {**payload, "skipped": [{"code": "US.QQQ"}]}),
            (200, {**payload, "data": []}),
        ]:
            with self.assertRaises(ValueError):
                get(p, status)
        for override in (
            {"exchange_data_time_ms": 0},
            {"exchange": "ARCA"},
            {"bid_flag": 0},
            {"bid_list": [{"price": 101, "volume": 50}]},
            {"ask_list": []},
            {"exchange_data_time_ms": event + 1},
        ):
            with self.assertRaises(ValueError):
                get(
                    {
                        **payload,
                        "data": [{"code": "US.QQQ", "books": [{**book, **override}]}],
                    }
                )
