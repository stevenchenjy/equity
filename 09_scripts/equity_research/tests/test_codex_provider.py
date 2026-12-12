"""Offline checks for the shared CLI transport and the main workflow boundary."""
from __future__ import annotations

import csv
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from _support import PROJECT_ROOT, SCRIPT_DIR
from shadow_llm_provider import (
    CodexCliProvider,
    ShadowProviderError,
    classify_nonzero_exit,
    cli_reported_token_usage,
)


class CodexTransportTests(unittest.TestCase):
    def test_compatibility_settings_do_not_authorize_an_evaluator(self):
        config = json.loads((PROJECT_ROOT / "00_project_control/shadow_llm_config.json").read_bytes())
        self.assertEqual(config["provider"]["transport"], "codex_cli_external_auth")
        self.assertTrue(Path(config["provider"]["executable"]).is_absolute())
        self.assertRegex(config["provider"]["executable_sha256"], r"^[0-9a-f]{64}$")
        self.assertEqual(set(config["roles"]), {"analyst"})
        self.assertTrue(config["roles"]["analyst"]["model"])
        self.assertTrue(config["roles"]["analyst"]["reasoning_effort"])
        self.assertEqual(config["status"], "compatibility_only")
        self.assertNotIn("dedicated_evaluation_scheduler_allowed", config)
        self.assertNotIn("limits", config)

    def test_archived_evaluator_entrypoints_stay_outside_current_paths(self):
        manifest = PROJECT_ROOT / "11_archive/shadow_llm_20261212/recovery_manifest.csv"
        with manifest.open(encoding="utf-8", newline="") as stream:
            files = [row["original_path"] for row in csv.DictReader(stream) if row["role"] == "retired"]
        self.assertIn("09_scripts/equity_research/run_shadow_llm_evaluation.py", files)
        self.assertIn("07_automation/scheduler/run_shadow_llm_event.sh", files)
        self.assertEqual([path for path in files if (PROJECT_ROOT / path).exists()], [])

    def test_provider_failure_text_is_reduced_to_closed_codes(self) -> None:
        self.assertEqual(
            classify_nonzero_exit("The output schema is invalid"),
            "provider_schema_rejected",
        )
        self.assertEqual(
            classify_nonzero_exit("unrecognized feature in config"),
            "provider_config_error",
        )
        self.assertEqual(
            classify_nonzero_exit("opaque failure"), "provider_nonzero_exit"
        )

    def test_cli_usage_parser_requires_exact_completed_usage(self) -> None:
        stream = json.dumps(
            {
                "type": "turn.completed",
                "usage": {
                    "input_tokens": 100,
                    "cached_input_tokens": 25,
                    "output_tokens": 10,
                    "reasoning_output_tokens": 4,
                },
            }
        )
        self.assertEqual(cli_reported_token_usage(stream)["total_tokens"], 110)
        with self.assertRaises(ShadowProviderError):
            cli_reported_token_usage("")

    def test_production_entrypoints_do_not_reference_shadow_surface(self) -> None:
        production_files = (
            "run_daily_refresh.py",
            "run_daily_refresh_scheduler.py",
            "run_runtime_scheduler.py",
            "create_daily_decision_and_brief.py",
            "send_daily_email.py",
            "generate_current_status.py",
        )
        prohibited = (
            "run_shadow_llm_evaluation",
            "shadow_llm_provider",
            "evaluate_shadow_llm_incremental_value",
            "08_reviews/shadow_llm/",
        )
        for name in production_files:
            source = (SCRIPT_DIR / name).read_text(encoding="utf-8")
            for token in prohibited:
                self.assertNotIn(token, source)

    def test_status_skips_retired_evaluator_but_keeps_workflow_evaluation(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            control = root / "00_project_control"
            control.mkdir()
            shutil.copy(PROJECT_ROOT / "00_project_control/active_production_config.json", control)
            shutil.copytree(PROJECT_ROOT / "01_policies", root / "01_policies",
                            ignore=shutil.ignore_patterns("*.local.*"))
            scripts = root / "09_scripts/equity_research"
            scripts.mkdir(parents=True)
            for path in SCRIPT_DIR.glob("*.py"):
                shutil.copy(path, scripts)
            report = root / "08_reviews/current/workflow_evaluation.local.json"
            report.parent.mkdir(parents=True)
            report.write_text('{"operations":{"due_calendar_cycles":12}}', encoding="utf-8")
            # Private reports survive an upgrade. Their presence must not
            # reintroduce the evaluator into either current status artifact.
            retired = root / "08_reviews/shadow_llm/reviews.local/evaluation.json"
            retired.parent.mkdir(parents=True)
            archived = b'{"schema_version":"phase5r_shadow_incremental_value_evaluation_v3"}'
            retired.write_bytes(archived)
            subprocess.run([sys.executable, "-B", str(scripts / "generate_current_status.py")],
                           cwd=root, capture_output=True, check=True)
            status = json.loads((control / "current_production_status.local.json").read_bytes())
            text = (control / "current_production_status.local.md").read_text(encoding="utf-8")
            self.assertEqual(retired.read_bytes(), archived)
            self.assertNotIn("shadow_evaluation", status)
            self.assertNotIn("SHADOW", text)
            self.assertIn("ChatGPT sign-in", status["model"]["research_workflow"])
            self.assertIn("Advanced Trading requires separate qualification", text)
            self.assertIn("dedicated model evaluation is retired", text)
            self.assertEqual(status["workflow_evaluation"]["operations"]["due_calendar_cycles"], 12)
            self.assertFalse(status["model"]["calls_allowed"])
            self.assertIn("Codex", text)
            self.assertIn("Moomoo Pilot", text)

    def test_cli_provider_uses_json_usage_minimal_env_and_disabled_tools(self) -> None:
        captured: dict = {}
        with tempfile.TemporaryDirectory() as directory:
            executable = Path(directory) / "codex"
            executable.write_text("placeholder", encoding="utf-8")
            executable.chmod(0o700)

            def fake_run(command, **kwargs):
                captured["command"] = command
                captured["kwargs"] = kwargs
                output_path = Path(command[command.index("--output-last-message") + 1])
                output_path.write_text('{"ok": true}', encoding="utf-8")
                stdout = json.dumps(
                    {
                        "type": "turn.completed",
                        "usage": {
                            "input_tokens": 10,
                            "cached_input_tokens": 0,
                            "output_tokens": 2,
                            "reasoning_output_tokens": 1,
                        },
                    }
                )
                return subprocess.CompletedProcess(command, 0, stdout=stdout, stderr="")

            with (
                patch(
                    "shadow_llm_provider.executable_sha256",
                    return_value="d" * 64,
                ),
                patch(
                    "shadow_llm_provider.subprocess.run", side_effect=fake_run
                ),
            ):
                provider = CodexCliProvider(executable, expected_sha256="d" * 64)
                result = provider.generate(
                    role="analyst",
                    model="gpt-5.6-terra",
                    reasoning_effort="medium",
                    schema={"type": "object"},
                    instructions="Return a bounded result.",
                    input_payload={"material_events": []},
                )
            self.assertEqual(result.payload, {"ok": True})
            self.assertEqual(result.metadata["authoritative_token_usage"]["total_tokens"], 12)
            self.assertIsNone(result.metadata["authoritative_billing_cost_usd"])
            self.assertIsNone(captured["kwargs"]["env"].get("OPENAI_API_KEY"))
            self.assertEqual(
                captured["kwargs"]["cwd"], Path(captured["kwargs"]["env"]["TMPDIR"])
            )
            self.assertIn("--json", captured["command"])
            self.assertIn("--ignore-user-config", captured["command"])
            self.assertIn("read-only", captured["command"])
            self.assertIn("--disable", captured["command"])
            self.assertFalse(result.metadata["credential_read_by_repository"])
            self.assertFalse(result.metadata["tools_enabled"])


if __name__ == "__main__":
    unittest.main()
