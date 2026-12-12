"""Check the operating entrypoints against the same inputs as analyst work."""
import json
from pathlib import Path
import re
import unittest

from _support import PROJECT_ROOT
from assignment_policy import ASSIGNMENTS
from effective_policy import allocation


CONTROL = PROJECT_ROOT / "00_project_control"


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def obsolete_allocation(text: str, prior: dict, current: dict) -> set[str]:
    """Match the old whole percentages, without mistaking 0.30% for 30%."""
    previous = {prior["core_minimum_pct"], prior["active_stock_hard_cap_pct"]}
    effective = {current["core_minimum_pct"], current["stock_maximum_pct"]}
    numbers = set(re.findall(r"(?<![\d.])(\d+)\s*[%％]", text))
    return {f"{value:g}" for value in previous - effective} & numbers


class OperatingGuidanceTests(unittest.TestCase):
    def test_current_allocation_is_distinct_from_historical_replay(self):
        policy = allocation(json.loads(read(CONTROL / "active_production_config.json")))
        prior = json.loads(read(PROJECT_ROOT / "01_policies/index_core_migration.json"))["prior"]
        for path in (PROJECT_ROOT / "README.md", CONTROL / "current_documents.md",
                     CONTROL / "allocation_policy.md", CONTROL / "core_allocation_policy.md"):
            with self.subTest(path=path.name):
                text = read(path)
                for symbol in policy["core_tickers"]:
                    self.assertIn(symbol, text)
                for key in ("core_minimum_pct", "stock_maximum_pct"):
                    self.assertIn(f"{policy[key]:g}%", text)
        for name in ("allocation_policy", "core_allocation_policy", "account_state_policy",
                     "dynamic_weight_policy", "current_documents", "analyst_followthrough",
                     "owner_review_preferences", "long_horizon_research_policy"):
            with self.subTest(name=name):
                self.assertFalse(obsolete_allocation(read(CONTROL / f"{name}.md"), prior, policy))
        # Migration evidence, current risk triggers and price guidance have different meanings.
        self.assertFalse(obsolete_allocation("0.30% movement", prior, policy))
        self.assertTrue(obsolete_allocation("30% core and 70% stocks",
                                            {"core_minimum_pct": 30, "active_stock_hard_cap_pct": 70},
                                            {"core_minimum_pct": 15, "stock_maximum_pct": 85}))

    def test_analyst_scope_and_retirement(self):
        operating = read(CONTROL / "ai_operating_decision.md")
        for assignment in ASSIGNMENTS:
            self.assertIn(f"`{assignment}`", operating)
        self.assertIn("ChatGPT", operating)
        self.assertIn("API", operating)
        for path in (PROJECT_ROOT / "README.md", PROJECT_ROOT / "AGENTS.md",
                     CONTROL / "ai_operating_decision.md", CONTROL / "repository_layout.md"):
            with self.subTest(path=path.name):
                text = " ".join(read(path).split())
                for concept in ("Codex", "Moomoo", "Pilot", "Advanced Trading"):
                    self.assertIn(concept, text)
                self.assertNotRegex(text, r"(?i)AI is excluded from active production|"
                                          r"run_shadow_llm_evaluation|shadow_llm_evaluation_policy|"
                                          r"08_reviews/shadow_llm/README|shadoweval\.plist")
        self.assertTrue((PROJECT_ROOT / "11_archive/shadow_llm_20261212/recovery_manifest.csv").is_file())
        scheduler = PROJECT_ROOT / "07_automation/scheduler"
        for pattern in ("*shadow_llm*", "*.shadoweval.plist*"):
            self.assertFalse(list(scheduler.glob(pattern)))
        # The independent comparisons and CLI transport still have consumers.
        for name in ("shadow_llm_provider.py", "replacement_shadow.py", "workflow_evaluation.py"):
            self.assertTrue((PROJECT_ROOT / "09_scripts/equity_research" / name).is_file())

    def test_writer_elapsed_time_excludes_deferrals_rewrites_and_early_reviews(self):
        from research_progress import _history, aware
        def record(version, day, state, value):
            return dict(version=version, ticker="AAA", record_sha256=str(version),
                        reviewed_at=f"2026-12-{day:02d}T10:00:00-05:00",
                        next_review_at=f"2026-12-{day+1:02d}T10:00:00-05:00",
                        financial_period_end="2026-09-30", review_state=state,
                        business_case=dict(status=value), per_share_economics=dict(status="ok"),
                        valuation=dict(status="ok"))
        records = [record(1, 1, "reviewed", "a"), record(2, 3, "reviewed", "a"),
                   record(3, 4, "evidence_incomplete", "b"), record(4, 5, "reviewed", "b"),
                   record(5, 5, "reviewed", "c")]
        changes = _history("thesis", records, aware("2026-12-06T12:00:00-05:00"))[2]
        self.assertEqual([r["hours_due_to_structured_change"] for r in changes], [None, None, None, 72, None])
