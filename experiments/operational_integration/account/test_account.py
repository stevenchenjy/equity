import unittest

from experiments.phase_iv.account.measurement import interval_result
from .performance import windows
from .records import digest, canonical, inspect_links, relation


def snap(day, nav, account="primary"):
    return dict(
        account=account,
        at=f"2026-01-{day:02d}T16:00:00-05:00",
        nav=nav,
        cash=nav,
        net=0,
        gross=0,
        quality="after_close",
    )


class AccountIntegration(unittest.TestCase):
    def test_returns_use_one_cash_flow_across_multiple_intervals(self):
        a, b, c, d, e = [
            snap(day, nav)
            for day, nav in [(2, 100), (5, 110), (6, 165), (7, 150), (8, 153)]
        ]
        flow = {
            "account": "primary",
            "at": b["at"].replace("05T", "06T").replace("16:00", "12:00"),
            "amount": 50,
            "kind": "external",
            "id": "deposit",
            "pre_nav": 110,
        }
        covers = [
            {"account": "primary", "start": a["at"], "end": c["at"]},
            {"account": "primary", "start": d["at"], "end": e["at"]},
        ]
        obs = [a, b, c, d, e]
        adjacent = [interval_result(x, y, [flow], covers) for x, y in zip(obs, obs[1:])]
        paths = windows(obs, adjacent, [flow], covers, lambda *args: None)
        covered = [x for x in paths if x["family"] == "flow_covered"]
        self.assertEqual([x["adjacent_intervals"] for x in covered], [2, 1])
        self.assertAlmostEqual(covered[0]["economic_pnl"], 15)
        self.assertAlmostEqual(covered[0]["twr"], 1.1 * (165 / 160) - 1)
        self.assertNotAlmostEqual(covered[0]["mwr_period"], covered[0]["twr"])
        self.assertEqual(covered[1]["start"], d["at"])

    def test_reference_requires_integrity_and_shows_chronology(self):
        when = "2026-01-07T15:00:00-05:00"
        row = {
            "execution_id": "F",
            "ticker": "DEMO",
            "fill_date": "2026-01-07",
            "order_status": "filled",
            "canonical_state_applied": "yes",
        }
        plan = {
            "plan_id": "P",
            "version": 1,
            "recorded_at": when,
            "ticker": "DEMO",
            "action": "HOLD",
        }
        plan["record_hash"] = digest(canonical(plan))
        ref = {k: plan[k] for k in ("plan_id", "version", "record_hash")}
        feedback = {
            "execution_id": "F",
            "stage": "applied",
            "production_effect": True,
            "recorded_at": when,
            "plan": ref,
        }
        _, links = inspect_links([row], [plan], [feedback], {}, None, "2026-01-07")
        self.assertEqual(links[0]["chronology"], "same_date_unknown")
        self.assertIsNone(links[0]["attributable_pnl"])
        self.assertEqual(
            relation(row, feedback, when.replace("07T", "08T")), "after_fill"
        )
        with self.assertRaises(ValueError):
            inspect_links(
                [row], [plan | {"action": "BUY"}], [feedback], {}, None, "2026-01-07"
            )
        self.assertFalse(
            inspect_links([row], [plan], [feedback], {}, None, "2026-01-06")[0]
        )
