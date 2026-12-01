"""Public history admission and independent issuer spot checks."""

import csv
import gzip
import json
import unittest
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory

import market_data as md


class MarketDataTests(unittest.TestCase):
    def test_pinned_rebuild_and_inception(self):
        files, manifest = md.build(md.BASE)
        self.assertEqual(manifest, json.loads((md.BASE / "manifest.json").read_text()))
        for name, payload in files.items():
            self.assertEqual(payload, gzip.decompress((md.BASE / name).read_bytes()))
        prices = list(csv.DictReader(StringIO(files["prices.csv.gz"].decode())))
        self.assertEqual(len(prices), 5283)
        self.assertEqual(next(r["date"] for r in prices if r["TQQQ"]), "2010-02-11")
        self.assertEqual(next(r["date"] for r in prices if r["SH"]), "2006-06-21")
        self.assertTrue(
            all(row["TQQQ"] == "" for row in prices if row["date"] < "2010-02-11")
        )

    def test_calendar_year_agrees_with_issuer_market_price_returns(self):
        # Issuer-reported 2025 market price total returns, in percent. See DATA.md.
        with gzip.open(md.BASE / "prices.csv.gz", "rt") as source:
            rows = {row["date"]: row for row in csv.DictReader(source)}
        for symbol, issuer_pct in {"IWD": 15.68, "IWF": 18.33, "IEF": 8.03}.items():
            observed = 100 * (
                float(rows["2025-12-31"][symbol]) / float(rows["2024-12-31"][symbol])
                - 1
            )
            self.assertAlmostEqual(observed, issuer_pct, delta=0.01)

    def test_invalid_calendar_and_action_data(self):
        raw = gzip.decompress((md.BASE / "raw/SPY.json.gz").read_bytes())

        def parse_mutation(mutate):
            doc = json.loads(raw)
            mutate(doc["chart"]["result"][0])
            md.parse_etf(json.dumps(doc).encode(), "SPY")

        with self.assertRaisesRegex(ValueError, "duplicate"):
            parse_mutation(
                lambda chart: chart["timestamp"].__setitem__(1, chart["timestamp"][0])
            )
        with self.assertRaisesRegex(ValueError, "zero volume"):
            parse_mutation(
                lambda chart: chart["indicators"]["quote"][0]["volume"].__setitem__(
                    1, 0
                )
            )
        with self.assertRaisesRegex(ValueError, "invalid close"):
            parse_mutation(
                lambda chart: chart["indicators"]["adjclose"][0][
                    "adjclose"
                ].__setitem__(1, None)
            )
        with self.assertRaisesRegex(ValueError, "reconciliation"):
            parse_mutation(lambda chart: chart["events"]["dividends"].clear())

    def test_modified_raw_response_rejected(self):
        with TemporaryDirectory() as temp:
            folder = Path(temp)
            (folder / "raw").mkdir()
            (folder / "receipts.json").write_bytes(
                (md.BASE / "receipts.json").read_bytes()
            )
            (folder / "raw/SPY.json.gz").write_bytes(gzip.compress(b"{}"))
            with self.assertRaisesRegex(ValueError, "receipt mismatch"):
                md.build(folder)


if __name__ == "__main__":
    unittest.main()
