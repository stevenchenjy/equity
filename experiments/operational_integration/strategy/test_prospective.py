import hashlib
import json
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from experiments.operational_integration.broker.adapter import canonical
from experiments.phase_vi.execution.calendar_clock import stamp

from .prospective import (
    REGISTERED,
    _attempt,
    _run,
    bounds,
    economic_result,
    retention_verified,
)

AT = stamp("2026-12-03T15:46:00-05:00")
SIGNAL = {"id": "synthetic_decision", "sealed": "2026-12-02T18:05:00-05:00"}


def synthetic_record(at=AT, venue="NASDAQ", provenance="authenticated_mcp"):
    # Exercise the post-transport calculation only, using a completely synthetic book.
    level = {
        "exchange": venue,
        "exchange_data_time_ms": int(at.timestamp() * 1000),
        "order_volume_precision": 0,
        "bid_flag": 1,
        "ask_flag": 1,
        "bid_list": [{"price": 99.9, "volume": 10}],
        "ask_list": [{"price": 100.1, "volume": 10}],
    }
    data = [{"code": "US.QQQ", "books": [level]}]
    return {
        "data": data,
        "provenance": provenance,
        "tool": "quote_order_book",
        "received_at": at.isoformat(),
        "payload_sha256": "a" * 64,
        "data_sha256": hashlib.sha256(canonical(data)).hexdigest(),
    }


def eligible(_):
    return "eligible", SIGNAL


class RegisteredQuoteCost(unittest.TestCase):
    def test_registration_precedes_slot_and_early_close(self):
        self.assertLess(REGISTERED, AT)
        start, end = bounds(date(2026, 12, 24))
        self.assertEqual(start, stamp("2026-12-24T12:45:00-05:00"))
        self.assertEqual(end - start, timedelta(minutes=5))
        self.assertFalse(retention_verified(AT))

    def test_rights_refusal_and_no_signal_do_not_read_quotes(self):
        def unexpected():
            self.fail("should not call market data")

        for src, rights, label in (
            (eligible, lambda _: False, "numeric_retention_rights_unverified"),
            (
                lambda _: ("no_positive_signal", None),
                lambda _: True,
                "no_positive_signal",
            ),
        ):
            res = _attempt(AT, lambda: AT, src, rights, unexpected)
            self.assertEqual(res["status"], label)
            self.assertEqual(res["economic_observations"], 0)
            self.assertNotIn("private_derived", res)

    def test_same_midpoint_price_fees_sign_and_in_memory(self):
        got = economic_result(synthetic_record(), SIGNAL, AT)
        # Both research commissions are over the minimum for these entry prices.
        expected = (100.1 - 100.05) * 1.0002 * 1.0001
        self.assertAlmostEqual(got["observed_minus_modeled_usd"], expected)
        self.assertAlmostEqual(got["difference_bps_of_midpoint"], 100 * expected)

    def test_wrong_venue_future_stale_unauthenticated_and_wrong_window(self):
        for args in (
            (synthetic_record(venue="ARCA"), SIGNAL, AT),
            (synthetic_record(provenance="fixture"), SIGNAL, AT),
            (synthetic_record(AT + timedelta(seconds=1)), SIGNAL, AT),
            (synthetic_record(AT - timedelta(seconds=6)), SIGNAL, AT),
            (synthetic_record(), {"sealed": AT.isoformat()}, AT),
            (synthetic_record(), SIGNAL, AT + timedelta(minutes=5)),
        ):
            with self.assertRaises(Exception) as e:
                economic_result(*args)
            self.assertIn(type(e.exception).__name__, {"ValueError", "BrokerError"})

    def test_once_even_on_concurrent_runs_and_public_redaction(self):
        reads = []

        def broker():
            reads.append(1)
            return synthetic_record()

        with TemporaryDirectory() as tmp:
            home = Path(tmp).resolve()
            with ThreadPoolExecutor(max_workers=2) as pool:
                rows = list(
                    pool.map(
                        lambda _: _run(
                            home, lambda: AT, eligible, lambda _: True, broker
                        ),
                        range(2),
                    )
                )
            self.assertEqual(len(reads), 1)
            self.assertEqual(rows[0], rows[1])
            self.assertEqual(rows[0]["economic_observations"], 1)
            self.assertNotIn("private_derived", rows[0])
            raw = json.loads((home / "2026-12-03.json").read_text())
            self.assertIn("private_derived", raw)
            self.assertNotIn("ask", raw)
            self.assertEqual((home / "2026-12-03.json").stat().st_mode & 0o077, 0)

    def test_process_crash_reservation_never_retries_or_backfills(self):
        class Crash(BaseException):
            pass

        def die(_):
            raise Crash()

        with TemporaryDirectory() as tmp:
            home = Path(tmp).resolve()
            with self.assertRaises(Crash):
                _run(home, lambda: AT, die, lambda _: True, lambda: None)
            result = _run(
                home,
                lambda: AT,
                eligible,
                lambda _: True,
                lambda: self.fail("read after uncertainty"),
            )
            self.assertEqual(result["status"], "interrupted_attempt_no_backfill")
            self.assertEqual(result["economic_observations"], 0)
        with TemporaryDirectory() as tmp:
            result = _run(
                Path(tmp).resolve(),
                lambda: AT + timedelta(hours=1),
                die,
                lambda _: True,
                lambda: None,
            )
            self.assertEqual(result["status"], "missed_slot")

    def test_rights_expire_between_admission_and_receipt(self):
        times = iter([AT, AT + timedelta(seconds=2)])
        res = _attempt(
            AT, lambda: next(times), eligible, lambda now: now == AT, synthetic_record
        )
        self.assertEqual(res["status"], "rights_expired")
        self.assertEqual(res["economic_observations"], 0)
