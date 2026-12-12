"""Forward measurement uses only a funded review and contemporaneous matched marks."""
from unittest import TestCase

from _support import SCRIPT_DIR  # noqa: F401
import test_portfolio_comparison as fixtures
from daily_common import canonical_sha256
from replacement_shadow import freeze, matched_values


def observation(at, index):
    source = dict(at=at, basis="total_return_index", ABC=dict(price=100, index=100),
                  TEST=dict(price=100, index=index), SPY=dict(price=150, index=100),
                  QQQM=dict(price=250, index=100))
    return dict(at=at, source=source, source_sha256=canonical_sha256(source))


class ShadowTests(TestCase):
    def test_no_clock_until_sale_reviewed_and_funded(self):
        f = fixtures.ComparisonTests()
        self.addCleanup(f.doCleanups)
        f.setUp()
        f.build()
        record = freeze(f.d, "a"*64)
        start = observation("2026-09-23T10:00:00-04:00", 100)
        end = observation("2027-09-23T10:00:00-04:00", 110)
        with self.assertRaisesRegex(ValueError, "matching_full_sale"):
            matched_values(record, f.d, start, end)
        f.record_sale()
        f.confirm_cash(200)
        f.reassess()
        f.d["generated_at"] = f.now.isoformat()
        f.d["allocation_policy"]["core_weight_pct"] = "31.2345"
        f.build()
        self.assertEqual(matched_values(record, f.d, start, end)["terminal_usd"],
                         dict(retain=200, cash=200, replacement=209.5, SPY=199.25, QQQM=200))
        with self.assertRaisesRegex(ValueError, "unmatched_or_expired"):
            matched_values(record, f.d, observation("2026-09-23T15:01:00-04:00", 100), end)
        end["source"]["TEST"]["index"] = 120
        with self.assertRaisesRegex(ValueError, "shadow_source_changed"):
            matched_values(record, f.d, start, end)
