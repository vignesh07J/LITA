"""Regression tests for scoped Python test execution in Lita.

Verifies:
1. Command construction and execution through validation engine, registry, and safe_terminal.
2. Scoped execution runs only the target file's tests, not unrelated workspace tests.
3. Reports include target, number of tests executed, exit code, and result.
4. Full project test suite passing is not mistaken for a requested file test passing.
5. Zero discovered tests when tests are required reports validation failure.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from agent.actions import ActionKind, AgentAction
from agent.contracts import ToolResult
from agent.registry import build_default_registry
from agent.runtime_v3 import CodingAgentRuntimeV3
from agent.task_state_v3 import TaskState, TaskStatus
from project.discovery import ProjectDiscovery, ProjectProfile
from security.approval import ApprovalRequest, set_approval_resolver
from security.audit import AuditLogger
from tools.safe_terminal import run_safe_terminal
from validation.engine import ValidationEngine
from validation.models import ValidationKind


class ScopedPythonTestExecutionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.mkdtemp()
        self.workspace_path = Path(self.temp_dir)
        self.audit_log_path = self.workspace_path / "test_audit.jsonl"
        self.audit_logger = AuditLogger(self.audit_log_path)

    def tearDown(self) -> None:
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_scoped_probe_file_executes_only_its_own_tests(self) -> None:
        """When validating lita_approval_final_probe.py, only its 1 test runs, not unrelated workspace tests."""
        unrelated_1 = self.workspace_path / "test_unrelated_a.py"
        unrelated_1.write_text(
            "import unittest\n\nclass TestUnrelatedA(unittest.TestCase):\n"
            "    def test_a1(self): pass\n"
            "    def test_a2(self): pass\n"
            "    def test_a3(self): pass\n",
            encoding="utf-8",
        )
        unrelated_2 = self.workspace_path / "test_unrelated_b.py"
        unrelated_2.write_text(
            "import unittest\n\nclass TestUnrelatedB(unittest.TestCase):\n"
            "    def test_b1(self): pass\n"
            "    def test_b2(self): pass\n",
            encoding="utf-8",
        )
        probe_file = self.workspace_path / "lita_approval_final_probe.py"
        probe_file.write_text(
            "import unittest\n\ndef add(a, b):\n    return a + b\n\n"
            "class TestAddFunction(unittest.TestCase):\n"
            "    def test_add(self):\n"
            "        self.assertEqual(add(2, 3), 5)\n",
            encoding="utf-8",
        )

        with patch("validation.engine.safe_path", side_effect=lambda p: self.workspace_path / p), \
             patch("tools.safe_terminal.WORKSPACE", self.workspace_path), \
             patch("tools.safe_terminal.request_approval", return_value=True):
            discovery = ProjectDiscovery()
            profile = discovery.discover(root=self.workspace_path)
            engine = ValidationEngine(discovery=discovery)

            plan = engine.plan(
                changed_paths=["lita_approval_final_probe.py"],
                profile=profile,
                test_targets=["lita_approval_final_probe.py"],
            )

            test_checks = [c for c in plan.checks if c.kind is ValidationKind.PROJECT_TEST]
            self.assertEqual(len(test_checks), 1)
            self.assertEqual(test_checks[0].target, "lita_approval_final_probe.py")
            self.assertEqual(
                test_checks[0].command,
                ("python", "-m", "unittest", "-v", "lita_approval_final_probe"),
            )

            registry = build_default_registry()
            report = engine.execute(plan, registry)

            self.assertTrue(report.passed)
            scoped_result = next(
                r for r in report.results if r.check.target == "lita_approval_final_probe.py"
            )
            self.assertEqual(scoped_result.result.data.get("tests_run"), 1)
            self.assertEqual(scoped_result.result.data.get("exit_code"), 0)
            self.assertEqual(scoped_result.result.data.get("result"), "PASSED")
            self.assertEqual(scoped_result.result.data.get("target"), "lita_approval_final_probe.py")
            self.assertIn("Scoped unittest passed for lita_approval_final_probe.py", scoped_result.result.summary)
            self.assertIn("1 test(s) executed (exit code: 0). Result: PASSED", scoped_result.result.summary)

    def test_safe_terminal_uses_sys_executable_and_workspace_cwd(self) -> None:
        """run_safe_terminal executes using sys.executable with cwd=WORKSPACE."""
        with patch("tools.safe_terminal.WORKSPACE", self.workspace_path), \
             patch("tools.safe_terminal.request_approval", return_value=True), \
             patch("tools.safe_terminal.subprocess.run") as mock_run:
            mock_run.return_value = subprocess.CompletedProcess(
                args=[sys.executable, "-m", "unittest", "dummy"],
                returncode=0,
                stdout="Ran 1 test in 0.001s\n\nOK\n",
                stderr="",
            )

            result = run_safe_terminal("python -m unittest dummy")

            self.assertTrue(mock_run.called)
            called_args = mock_run.call_args[0][0]
            self.assertEqual(called_args[0], sys.executable)
            self.assertEqual(mock_run.call_args.kwargs["cwd"], self.workspace_path)
            self.assertIn(str(self.workspace_path), mock_run.call_args.kwargs["env"]["PYTHONPATH"])

    def test_zero_tests_discovered_reports_validation_failure(self) -> None:
        """When a target file discovers 0 tests, validation reports failure with target, count, exit code, and result."""
        empty_test_file = self.workspace_path / "empty_probe.py"
        empty_test_file.write_text(
            "class NotATestCase:\n    def helper(self):\n        pass\n",
            encoding="utf-8",
        )

        with patch("validation.engine.safe_path", side_effect=lambda p: self.workspace_path / p), \
             patch("tools.safe_terminal.WORKSPACE", self.workspace_path), \
             patch("tools.safe_terminal.request_approval", return_value=True):
            discovery = ProjectDiscovery()
            profile = discovery.discover(root=self.workspace_path)
            engine = ValidationEngine(discovery=discovery)

            fake_terminal_result = ToolResult(
                True,
                "Exit code: 0\n\n----------------------------------------------------------------------\nRan 0 tests in 0.000s\n\nOK\n",
                data={"exit_code": 0},
            )
            verified = engine._verify_scoped_unittest_result(
                fake_terminal_result,
                "empty_probe.py",
            )

            self.assertFalse(verified.success)
            self.assertEqual(verified.error_code, "scoped_test_zero_tests")
            self.assertEqual(verified.data.get("target"), "empty_probe.py")
            self.assertEqual(verified.data.get("tests_run"), 0)
            self.assertEqual(verified.data.get("exit_code"), 0)
            self.assertEqual(verified.data.get("result"), "FAILED")
            self.assertIn("0 tests were executed", verified.summary)

    def test_failed_unittest_reports_exit_code_and_result_failed(self) -> None:
        """When a scoped unittest fails, the report includes exit code, target, tests executed, and result: FAILED."""
        fake_terminal_result = ToolResult(
            False,
            "Exit code: 1\n\n======================================================================\n"
            "FAIL: test_add (probe.TestAddFunction)\n"
            "----------------------------------------------------------------------\n"
            "AssertionError: 5 != 6\n\n"
            "----------------------------------------------------------------------\n"
            "Ran 1 test in 0.001s\n\nFAILED (failures=1)\n",
            error_code="exit_code_1",
            data={"exit_code": 1},
        )
        verified = ValidationEngine._verify_scoped_unittest_result(
            fake_terminal_result,
            "probe.py",
        )

        self.assertFalse(verified.success)
        self.assertEqual(verified.data.get("target"), "probe.py")
        self.assertEqual(verified.data.get("tests_run"), 1)
        self.assertEqual(verified.data.get("exit_code"), 1)
        self.assertEqual(verified.data.get("result"), "FAILED")
        self.assertIn("exit code: 1", verified.summary)
        self.assertIn("Result: FAILED", verified.summary)

    def test_project_test_suite_passing_cannot_satisfy_requested_file_test(self) -> None:
        """A full project test suite passing does not satisfy 'tests pass' if the requested file test did not run."""
        provider = Mock()
        provider.decide_next_action.side_effect = [
            AgentAction(
                ActionKind.COMPLETE,
                "Done",
                answer="Completed",
                evidence_step_ids=(1,),
            )
        ]

        probe_file = self.workspace_path / "lita_approval_final_probe.py"
        probe_file.write_text(
            "import unittest\n\nclass TestProbe(unittest.TestCase):\n    def test_one(self): pass\n",
            encoding="utf-8",
        )

        with patch("tools.safe_terminal.WORKSPACE", self.workspace_path), \
             patch("validation.engine.safe_path", side_effect=lambda p: self.workspace_path / p):
            runtime = CodingAgentRuntimeV3(
                provider=provider,
                approval_resolver=lambda r: True,
            )

            task = "Create lita_approval_final_probe.py and run tests"
            state = TaskState(task)
            state.requirements = runtime.requirement_parser.parse(task)
            state.changed_paths.add("lita_approval_final_probe.py")

            project_test_result = ToolResult(
                True,
                "Ran 13 tests\n\nOK",
                data={"target": "project", "tests_run": 13, "exit_code": 0, "result": "PASSED"},
            )
            state.add_step(
                AgentAction(ActionKind.TOOL, "Run project tests", tool="run_terminal", arguments={}),
                project_test_result,
                TaskStatus.VALIDATED,
            )
            state.mark_validated()

            runtime._sync_outcome_requirements(state)

            tests_pass_req = next(r for r in state.requirements.requirements if r.description == "tests pass")
            self.assertFalse(
                tests_pass_req.satisfied,
                "Project test suite passing must NOT satisfy the requested file-specific test requirement!",
            )

    def test_end_to_end_runtime_creates_and_validates_scoped_probe(self) -> None:
        """Full runtime execution creates lita_approval_final_probe.py, approves it, and runs scoped validation."""
        target_filename = "lita_approval_final_probe.py"
        target_path = self.workspace_path / target_filename

        unrelated = self.workspace_path / "test_other.py"
        unrelated.write_text(
            "import unittest\nclass TestOther(unittest.TestCase):\n    def test_o(self): pass\n",
            encoding="utf-8",
        )

        probe_content = (
            "import unittest\n\ndef add(a, b):\n    return a + b\n\n"
            "class TestAddFunction(unittest.TestCase):\n"
            "    def test_add(self):\n"
            "        self.assertEqual(add(2, 3), 5)\n"
        )

        provider = Mock()
        provider.decide_next_action.side_effect = [
            AgentAction(
                ActionKind.TOOL,
                "Create file",
                tool="create_file",
                arguments={"path": target_filename, "content": probe_content},
            ),
            AgentAction(
                ActionKind.COMPLETE,
                "Complete task",
                answer="File created and tested successfully.",
                evidence_step_ids=(1,),
            ),
        ]

        captured_requests = []

        def resolver(req: ApprovalRequest) -> bool:
            captured_requests.append(req)
            req.decision = "approved"
            return True

        events = []
        with patch("agent.runtime_v3.safe_path", side_effect=lambda p: self.workspace_path / p), \
             patch("tools.files.safe_path", side_effect=lambda p: self.workspace_path / p), \
             patch("validation.engine.safe_path", side_effect=lambda p: self.workspace_path / p), \
             patch("tools.safe_terminal.WORKSPACE", self.workspace_path), \
             patch("project.discovery.WORKSPACE", self.workspace_path):
            runtime = CodingAgentRuntimeV3(
                provider=provider,
                approval_resolver=resolver,
                audit=self.audit_logger,
            )

            report = runtime.run(
                f"Create a new file named {target_filename} in the workspace containing add(a, b) plus a small unit test",
                on_event=events.append,
            )

        self.assertEqual(report.status, TaskStatus.COMPLETED)
        self.assertTrue(target_path.exists())

        val_completed_events = [e for e in events if e.get("type") == "validation_completed"]
        self.assertTrue(len(val_completed_events) >= 1)
        scoped_events = [e for e in val_completed_events if e.get("target") == target_filename]
        self.assertEqual(len(scoped_events), 1)
        self.assertIn("Scoped unittest passed for lita_approval_final_probe.py: 1 test(s) executed", scoped_events[0].get("summary", ""))
        self.assertIn("Result: PASSED", scoped_events[0].get("summary", ""))


if __name__ == "__main__":
    unittest.main()
