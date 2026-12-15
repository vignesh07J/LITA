from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from agent.actions import ActionKind, AgentAction
from agent.contracts import RiskLevel, ToolDefinition, ToolResult
from agent.registry import ToolRegistry, build_default_registry
from agent.runtime_v3 import CodingAgentRuntimeV3
from agent.task_state_v3 import TaskStatus
from llm.ollama_provider import OllamaProvider
from project.discovery import ProjectProfile
from security.approval import ApprovalRequest
from security.audit import AuditLogger
from validation.engine import ValidationEngine
from validation.models import ValidationCheck, ValidationKind, ValidationPlan


class ValidationImportAndRetryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.mkdtemp()
        self.workspace_path = Path(self.temp_dir)
        self.audit_log_path = self.workspace_path / "test_audit.jsonl"
        self.audit_logger = AuditLogger(self.audit_log_path)

    def tearDown(self) -> None:
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_compile_python_catches_missing_unittest_import(self) -> None:
        """Files defining unittest.TestCase classes without importing unittest fail compilation."""
        test_file = self.workspace_path / "test_calc.py"
        test_file.write_text(
            "def add(a, b):\n"
            "    return a + b\n\n"
            "class TestAddFunction(unittest.TestCase):\n"
            "    def test_add(self):\n"
            "        self.assertEqual(add(2, 3), 5)\n",
            encoding="utf-8",
        )
        with patch("validation.engine.safe_path", return_value=test_file):
            result = ValidationEngine._compile_python("test_calc.py")
        self.assertFalse(result.success)
        self.assertEqual(result.error_code, "python_compile_failed")
        self.assertIn("Class 'TestAddFunction' references unittest.TestCase", result.summary)
        self.assertIn("Add 'import unittest' to test_calc.py", result.summary)

    def test_compile_python_passes_with_unittest_import(self) -> None:
        """Files properly importing unittest pass compilation check."""
        test_file = self.workspace_path / "test_calc_valid.py"
        test_file.write_text(
            "import unittest\n\n"
            "def add(a, b):\n"
            "    return a + b\n\n"
            "class TestAddFunction(unittest.TestCase):\n"
            "    def test_add(self):\n"
            "        self.assertEqual(add(2, 3), 5)\n",
            encoding="utf-8",
        )
        with patch("validation.engine.safe_path", return_value=test_file):
            result = ValidationEngine._compile_python("test_calc_valid.py")
        self.assertTrue(result.success)
        self.assertIn("Python compilation passed", result.summary)

    def test_compile_python_catches_missing_testcase_direct_import(self) -> None:
        """Files referencing TestCase directly without importing it fail compilation."""
        test_file = self.workspace_path / "test_case_missing.py"
        test_file.write_text(
            "class MyTest(TestCase):\n"
            "    def test_something(self):\n"
            "        pass\n",
            encoding="utf-8",
        )
        with patch("validation.engine.safe_path", return_value=test_file):
            result = ValidationEngine._compile_python("test_case_missing.py")
        self.assertFalse(result.success)
        self.assertEqual(result.error_code, "python_compile_failed")
        self.assertIn("Class 'MyTest' references TestCase, but 'TestCase' is not imported", result.summary)

    def test_compile_python_catches_missing_pytest_import(self) -> None:
        """Files referencing pytest without importing it fail compilation."""
        test_file = self.workspace_path / "test_pytest_missing.py"
        test_file.write_text(
            "class MyTest(pytest.Item):\n"
            "    pass\n",
            encoding="utf-8",
        )
        with patch("validation.engine.safe_path", return_value=test_file):
            result = ValidationEngine._compile_python("test_pytest_missing.py")
        self.assertFalse(result.success)
        self.assertEqual(result.error_code, "python_compile_failed")
        self.assertIn("Class 'MyTest' references pytest.Item, but 'pytest' is not imported", result.summary)

    def test_validation_engine_aborts_early_on_compile_failure_without_running_terminal(self) -> None:
        """When local compilation fails, ValidationEngine stops immediately and does NOT execute terminal commands."""
        bad_file = self.workspace_path / "broken_test.py"
        bad_file.write_text(
            "class TestAdd(unittest.TestCase):\n"
            "    pass\n",
            encoding="utf-8",
        )
        plan = ValidationPlan(
            (
                ValidationCheck(
                    ValidationKind.PYTHON_COMPILE,
                    "Compile broken_test.py",
                    path=str(bad_file),
                ),
                ValidationCheck(
                    ValidationKind.PROJECT_TEST,
                    "Run test command",
                    command=("python", "-m", "unittest", "-v", "broken_test"),
                ),
            )
        )
        mock_registry = Mock()
        engine = ValidationEngine()
        with patch("validation.engine.safe_path", return_value=bad_file):
            report = engine.execute(plan, mock_registry)
        self.assertFalse(report.passed)
        self.assertEqual(len(report.results), 1)
        self.assertFalse(report.results[0].result.success)
        self.assertEqual(report.results[0].result.error_code, "python_compile_failed")
        mock_registry.execute.assert_not_called()

    def test_runtime_blocks_duplicate_validation_without_workspace_changes(self) -> None:
        """Runtime aborts immediately if validation fails and LLM proposes complete again without any workspace mutations."""
        target_filename = "unmodified_fail.py"
        target_path = self.workspace_path / target_filename

        provider = Mock()
        provider.decide_next_action.side_effect = [
            AgentAction(
                kind=ActionKind.TOOL,
                tool="create_file",
                arguments={
                    "path": target_filename,
                    "content": "class TestAdd(unittest.TestCase):\n    pass\n",
                },
                reason="Create failing test file",
            ),
            AgentAction(
                kind=ActionKind.COMPLETE,
                reason="Complete task",
                answer="Done.",
                evidence_step_ids=(1,),
            ),
            AgentAction(
                kind=ActionKind.COMPLETE,
                reason="Complete task repeated",
                answer="Done again.",
                evidence_step_ids=(1,),
            ),
        ]

        def approve_all(request: ApprovalRequest) -> bool:
            return True

        check1 = ValidationCheck(
            ValidationKind.PYTHON_COMPILE,
            f"Compile {target_filename}",
            path=target_filename,
        )
        fail_item = Mock()
        fail_item.check = check1
        fail_item.result = ToolResult(
            False,
            f"Python validation failed for {target_filename}: Class 'TestAdd' references unittest.TestCase, but 'unittest' is not imported.",
            error_code="python_compile_failed",
            validation_performed=True,
        )
        fail_report = Mock()
        fail_report.passed = False
        fail_report.results = [fail_item]

        mock_validator = Mock()
        mock_validator.plan.return_value = ValidationPlan((check1,))
        mock_validator.execute.return_value = fail_report

        with (
            patch("agent.runtime_v3.safe_path", return_value=target_path),
            patch("tools.files.safe_path", return_value=target_path),
        ):
            runtime = CodingAgentRuntimeV3(
                provider=provider,
                validator=mock_validator,
                approval_resolver=approve_all,
                audit=self.audit_logger,
            )
            report = runtime.run(f"Create {target_filename} with tests")

        self.assertEqual(report.status, TaskStatus.FAILED)
        self.assertIn("Validation failure repeated without workspace modifications", report.answer)
        self.assertIn("Fix the syntax, import, or compile errors", report.answer)
        self.assertEqual(mock_validator.execute.call_count, 1)

    def test_runtime_permits_revalidation_after_edit_file(self) -> None:
        """Runtime allows re-validation if the agent modifies the file using edit_file after validation failure."""
        target_filename = "fixed_test.py"
        target_path = self.workspace_path / target_filename

        provider = Mock()
        provider.decide_next_action.side_effect = [
            AgentAction(
                kind=ActionKind.TOOL,
                tool="create_file",
                arguments={
                    "path": target_filename,
                    "content": "class TestAdd(unittest.TestCase):\n    pass\n",
                },
                reason="Create failing test file",
            ),
            AgentAction(
                kind=ActionKind.COMPLETE,
                reason="Complete task",
                answer="Done.",
                evidence_step_ids=(1,),
            ),
            AgentAction(
                kind=ActionKind.TOOL,
                tool="edit_file",
                arguments={
                    "path": target_filename,
                    "new_content": "import unittest\nclass TestAdd(unittest.TestCase):\n    pass\n",
                },
                reason="Fix file with import",
            ),
            AgentAction(
                kind=ActionKind.COMPLETE,
                reason="Complete task after fix",
                answer="Fixed and complete.",
                evidence_step_ids=(1, 3),
            ),
        ]

        def approve_all(request: ApprovalRequest) -> bool:
            return True

        check1 = ValidationCheck(
            ValidationKind.PYTHON_COMPILE,
            f"Compile {target_filename}",
            path=target_filename,
        )
        fail_item = Mock()
        fail_item.check = check1
        fail_item.result = ToolResult(
            False,
            "Python validation failed: missing import",
            error_code="python_compile_failed",
            validation_performed=True,
        )
        fail_report = Mock()
        fail_report.passed = False
        fail_report.results = [fail_item]

        pass_item = Mock()
        pass_item.check = check1
        pass_item.result = ToolResult(
            True,
            "Python compilation passed",
            validation_performed=True,
        )
        pass_report = Mock()
        pass_report.passed = True
        pass_report.results = [pass_item]

        mock_validator = Mock()
        mock_validator.plan.return_value = ValidationPlan((check1,))
        mock_validator.execute.side_effect = [fail_report, pass_report]

        with (
            patch("agent.runtime_v3.safe_path", return_value=target_path),
            patch("tools.files.safe_path", return_value=target_path),
        ):
            runtime = CodingAgentRuntimeV3(
                provider=provider,
                validator=mock_validator,
                approval_resolver=approve_all,
                audit=self.audit_logger,
            )
            report = runtime.run(f"Create {target_filename} with tests")

        self.assertEqual(report.status, TaskStatus.COMPLETED)
        self.assertEqual(mock_validator.execute.call_count, 2)

    def test_ollama_provider_normalizes_repeated_create_file_to_edit_file_after_validation_failure(self) -> None:
        """When validation has failed, proposing create_file with content on a changed path is normalized to edit_file."""
        context = {
            "task": "Create calc_test.py and run tests",
            "changed_paths": ["calc_test.py"],
            "recent_evidence": [
                {
                    "step_id": 1,
                    "tool": "create_file",
                    "arguments": {"path": "calc_test.py"},
                    "success": True,
                    "status": "completed",
                },
                {
                    "step_id": 2,
                    "tool": "validation",
                    "summary": "Python validation failed for calc_test.py: Class 'TestAdd' references unittest.TestCase, but 'unittest' is not imported.",
                    "success": False,
                    "status": "failed",
                },
            ],
        }
        content = (
            "import unittest\n"
            "def add(a, b): return a + b\n"
            "class TestAdd(unittest.TestCase): pass\n"
        )
        raw_payload = {
            "kind": "tool",
            "tool": "create_file",
            "arguments": {
                "path": "calc_test.py",
                "content": content,
            },
            "reason": "Fixing the missing import",
        }
        normalized = OllamaProvider._normalize_action_payload(raw_payload, context)
        self.assertEqual(normalized["kind"], "tool")
        self.assertEqual(normalized["tool"], "edit_file")
        self.assertEqual(normalized["arguments"]["path"], "calc_test.py")
        self.assertEqual(normalized["arguments"]["new_content"], content)
        self.assertIn("Editing calc_test.py", normalized["reason"])


if __name__ == "__main__":
    unittest.main()
