from datetime import date, timedelta
import hashlib, json, os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from experiments.phase_vi.shadow.common import close, previous_session
from .breadth import evaluate, grouped_view
from .cases import discovery, resolve


class GroupedTrigger(unittest.TestCase):
    def test_future_source_is_excluded_and_repeats_keep_economic_identity(self):
        day = date(2026, 12, 3)
        seal = close(day) + timedelta(minutes=5)
        cohort = ("A", "B", "C")
        dates = [day]
        for _ in range(20):
            dates.insert(0, previous_session(dates[0]))
        case = {
            "symbol": "QQQ",
            "case_family": "market_swing",
            "horizon": "5–20 sessions",
            "status": "deferred",
        }
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            directory = root / "03_source_data/equity_research/market_discovery.local"
            directory.mkdir(parents=True)
            for i, d in enumerate(dates):
                payload = {
                    "complete": True,
                    "adjusted": True,
                    "session": str(d),
                    "rows": {
                        s: {"c": 100 if s == "SPY" else 100 + i}
                        for s in (*cohort, "SPY", "QQQ")
                    },
                }
                raw = json.dumps(
                    payload, sort_keys=True, separators=(",", ":")
                ).encode()
                path = directory / f"grouped-{d}.local.json"
                path.write_text(
                    json.dumps(
                        {"payload": payload, "sha256": hashlib.sha256(raw).hexdigest()}
                    )
                )
                t = seal.timestamp() if d == day else close(d).timestamp() + 1
                os.utime(path, (t, t))
            self.assertIsNone(grouped_view(root, close(day), cohort=cohort))
            a = grouped_view(root, seal + timedelta(seconds=1), cohort=cohort)
            self.assertEqual(a["market_swing"], "confirmed")
            q = {"opportunities": [case]}
            base = resolve(q, seal)[0]
            q["qqq_grouped_check"] = a
            first = resolve(q, seal + timedelta(seconds=1))[0]
            self.assertNotEqual(base["evidence_key"], first["evidence_key"])
            q["qqq_grouped_check"] = {**a, "excess_5d_pp": 88}
            other = resolve(q, seal + timedelta(seconds=2))[0]
            self.assertEqual(first["evidence_key"], other["evidence_key"])
            self.assertNotEqual(first["evidence"][0], other["evidence"][0])
            q["qqq_grouped_check"] = {**a, "market_swing": "mixed"}
            self.assertEqual(
                base["evidence_key"],
                resolve(q, seal + timedelta(seconds=2))[0]["evidence_key"],
            )
            path.write_text('{"payload":{},"sha256":"incorrect"}')
            os.utime(path, (t, t))
            self.assertIsNone(
                grouped_view(root, seal + timedelta(seconds=3), cohort=cohort)
            )

    def test_majority_and_catalyst_do_not_assume_missing_evidence(self):
        series = {s: list(range(100, 121)) for s in ("SPY", "QQQ", "A")}
        self.assertIsNone(evaluate(series, ("A", "B", "C")))
        data = discovery({}, "2026-12-03T13:00:00Z")
        due = next(x for x in data["leads"] if x["symbol"] == "GEV")
        prior = next(
            x
            for x in discovery({}, "2026-12-03T12:59:59Z")["leads"]
            if x["symbol"] == "GEV"
        )
        again = next(
            x
            for x in discovery({}, "2026-12-03T13:20:00Z")["leads"]
            if x["symbol"] == "GEV"
        )
        self.assertNotEqual(due["evidence_key"], prior["evidence_key"])
        self.assertEqual(due["evidence_key"], again["evidence_key"])
        self.assertIn("check the record", due["detail"])


if __name__ == "__main__":
    unittest.main()
