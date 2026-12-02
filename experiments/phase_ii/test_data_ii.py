import csv
import gzip
import json
import unittest
from io import StringIO
from unittest.mock import patch

import data_io as data


class PhaseIIDataTests(unittest.TestCase):
    def test_rebuild_bounds_and_phase_i_overlap(self):
        root = data.HERE / "data"
        files, audit = data.build(root)
        for name, value in files.items():
            self.assertEqual(gzip.decompress((root / name).read_bytes()), value)
        self.assertEqual(audit, json.loads((root / "manifest.json").read_text()))
        rows = list(csv.DictReader(StringIO(files["prices.csv.gz"].decode())))
        self.assertEqual(
            (len(rows), rows[0]["date"], rows[-1]["date"]),
            (5512, "2005-01-03", "2026-11-30"),
        )
        self.assertEqual(sum(r["date"] > "2025-12-31" for r in rows), 229)
        self.assertEqual(audit["phase_i_overlap"]["matching_rates"], 5275)
        self.assertTrue(all(r["SQQQ"] == "" for r in rows if r["date"] < "2010-02-11"))
        self.assertTrue(all(r["SQQQ"] for r in rows if r["date"] >= "2010-02-11"))

    def test_splits_issuers_coverage_and_volume(self):
        _, audit = data.build(data.HERE / "data")
        for sym in data.GEARED:
            self.assertTrue(audit["prices"][sym]["issuer_split_log_verified"])
        s = audit["prices"]["SQQQ"]
        self.assertEqual(s["split_ratios"]["2025-11-20"], 0.2)
        self.assertEqual(len(s["split_ratios"]), 8)
        self.assertEqual(
            (len(s["zero_volume_dates"]), max(s["zero_volume_dates"])),
            (29, "2010-04-12"),
        )
        # iShares Form 8937 confirms a 4:1 IWF split effective April 29, 2026.
        self.assertEqual(audit["prices"]["IWF"]["split_ratios"]["2026-04-29"], 4)
        for stats in audit["prices"].values():
            self.assertEqual(stats["nasdaq_2025_11_sessions"], 19)
            self.assertLess(stats["max_nasdaq_close_delta_bps"], 1)

    def test_wrong_market_days_split_ratios_and_stale_bars_fail(self):
        root = data.HERE / "data"

        def run_change(callback):
            src = data.read_extracts(root)
            callback(src)
            with patch.object(data, "read_extracts", return_value=src):
                data.build(root)

        with self.assertRaisesRegex(ValueError, "missing or extra"):
            run_change(lambda s: s["EFA"]["bars"].pop(120))
        with self.assertRaisesRegex(ValueError, "split dates or ratios"):
            run_change(lambda s: s["ProShares"][0].update({"Ratio": "10"}))
        with self.assertRaisesRegex(ValueError, "unexpected zero-volume"):
            run_change(lambda s: s["EFA"]["bars"][120].__setitem__(3, 0))
        with self.assertRaisesRegex(ValueError, "payout reconciliation"):
            run_change(
                lambda s: s["SH"].__setitem__(
                    "actions", [r for r in s["SH"]["actions"] if r[1] != "dividends"]
                )
            )
        with self.assertRaisesRegex(ValueError, "spot-check date"):
            run_change(lambda s: s["Nasdaq-QQQ"].pop("2025-11-20"))


if __name__ == "__main__":
    unittest.main()
