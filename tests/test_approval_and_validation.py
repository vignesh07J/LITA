from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from agent.actions import ActionKind, AgentAction
from agent.contracts import RiskLevel, ToolDefinition, ToolResult
from agent.registry import ArgumentSpec, ToolRegistry, build_default_registry
from agent.runtime_v3 import CodingAgentRuntimeV3
from agent.task_state_v3 import TaskState, TaskStatus
from project.discovery import ProjectProfile
from security.approval import ApprovalRequest
from security.permissions import WORKSPACE, safe_path
from validation.engine import ValidationEngine
from validation.models import ValidationCheck, ValidationKind, ValidationPlan


class ApprovalAndValidationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.test_filename = "test_artifact_temp.py"
        self.test_path = WORKSPACE / self.test_filename
        if self.test_path.exists():
            self.test_path.unlink()

    def tearDown(self) -> None:
        if self.test_path.exists():
            self.test_path.unlink()

    def test_approval_rejection_blocks_mutation_and_no_file_created(self) -> None:
        """When approval is denied, create_file must never run and file must not exist."""
        provider = Mock()
        provider.decide_next_action.return_value = AgentAction(
            ActionKind.TOOL,
            "Create a new file.",
            tool="create_file",
            arguments={"path": self.test_filename, "content": "x = 1\n"},
        )

        def reject_all(request: ApprovalRequest) -> bool:
            return False

        runtime = CodingAgentRuntimeV3(
            provider=provider,
            approval_resolver=reject_all,
        )

        events: list[dict] = []
        report = runtime.run(
            f"Create {self.test_filename} with approval before writing",
            on_event=events.append,
        )

        self.assertEqual(report.status, TaskStatus.BLOCKED)
        self.assertFalse(self.test_path.exists())
        self.assertTrue(any(e.get("type") == "approval_required" for e in events))
        self.assertTrue(any(e.get("type") == "approval_rejected" for e in events))

    def test_approval_granted_creates_file_and_satisfies_requirement(self) -> None:
        """When approval is granted, create_file executes and requirement is marked satisfied."""
        actions = [
            AgentAction(
                ActionKind.TOOL,
                "Create a new file.",
                tool="create_file",
                arguments={"path": self.test_filename, "content": "def add(a, b):\n    return a + b\n"},
            ),
            AgentAction(
                ActionKind.RESPOND,
                "Done.",
                answer="File created successfully.",
            ),
        ]

        provider = Mock()
        provider.decide_next_action.side_effect = actions

        def approve_all(request: ApprovalRequest) -> bool:
            return True

        runtime = CodingAgentRuntimeV3(
            provider=provider,
            approval_resolver=approve_all,
        )

        events: list[dict] = []
        report = runtime.run(
            f"Create {self.test_filename} and ask for approval before writing",
            on_event=events.append,
        )

        self.assertTrue(self.test_path.exists())
        self.assertEqual(self.test_path.read_text(encoding="utf-8"), "def add(a, b):\n    return a + b\n")
        self.assertTrue(any(e.get("type") == "approval_required" for e in events))
        # Approval requirement satisfied
        self.assertTrue(report.state.requirements.all_satisfied() or not any(
            r.description == "approval granted before mutation" and not r.satisfied
            for r in report.state.requirements.requirements
        ))

    def test_detect_python_test_structure_differentiates_script_vs_unittest(self) -> None:
        """Standalone script with __main__ is detected differently from unittest.TestCase."""
        engine = ValidationEngine()

        script_code = "def test_foo():\n    assert True\n\nif __name__ == '__main__':\n    test_foo()\n"
        unittest_code = "import unittest\n\nclass FooTest(unittest.TestCase):\n    def test_foo(self):\n        pass\n"

        self.test_path.write_text(script_code, encoding="utf-8")
        struct_script = engine._detect_python_test_structure(self.test_filename)
        self.assertTrue(struct_script["has_main"])
        self.assertTrue(struct_script["has_test_functions"])
        self.assertFalse(struct_script["has_unittest_classes"])

        self.test_path.write_text(unittest_code, encoding="utf-8")
        struct_unittest = engine._detect_python_test_structure(self.test_filename)
        self.assertTrue(struct_unittest["has_unittest_classes"])

    def test_plan_uses_python_script_command_for_standalone_main(self) -> None:
        """Standalone test script with __main__ is planned as ('python', target)."""
        engine = ValidationEngine()
        script_code = "def test_add():\n    assert 1 + 1 == 2\n\nif __name__ == '__main__':\n    test_add()\n"
        self.test_path.write_text(script_code, encoding="utf-8")

        profile = ProjectProfile(root=WORKSPACE, languages=["python"], test_frameworks=["unittest"])
        plan = engine.plan([self.test_filename], profile, test_targets=[self.test_filename])

        test_checks = [c for c in plan.checks if c.kind is ValidationKind.PROJECT_TEST]
        self.assertTrue(len(test_checks) >= 1)
        self.assertEqual(test_checks[0].command, ("python", self.test_filename))

    def test_scoped_unittest_zero_tests_fails(self) -> None:
        """Unittest runner reporting 0 tests executed fails with scoped_test_zero_tests."""
        engine = ValidationEngine()
        mock_result = ToolResult(True, "Ran 0 tests in 0.000s\nOK")
        verified = engine._verify_scoped_unittest_result(mock_result, "dummy_test.py")
        self.assertFalse(verified.success)
        self.assertEqual(verified.error_code, "scoped_test_zero_tests")

    def test_repeated_validation_failure_halts_immediately_without_exhausting_limit(self) -> None:
        """Identical recurring validation failure stops after first recurrence without code changes."""
        actions = [
            AgentAction(
                ActionKind.TOOL,
                "Create file",
                tool="create_file",
                arguments={"path": self.test_filename, "content": "x = 1\n"},
            ),
            AgentAction(
                ActionKind.COMPLETE,
                "Try to complete.",
                answer="Done.",
                evidence_step_ids=(1,),
            ),
            AgentAction(
                ActionKind.COMPLETE,
                "Try to complete again.",
                answer="Done.",
                evidence_step_ids=(1,),
            ),
        ]
        provider = Mock()
        provider.decide_next_action.side_effect = actions

        mock_validator = Mock()
        mock_validator.plan.return_value = ValidationPlan(
            (
                ValidationCheck(
                    ValidationKind.PROJECT_TEST,
                    "Run requested test: dummy_test.py",
                    command=("python", "-m", "unittest", "dummy_test"),
                    target="dummy_test.py",
                ),
            )
        )
        failed_report = Mock()
        failed_report.passed = False
        failed_check = ValidationCheck(
            ValidationKind.PROJECT_TEST,
            "Run requested test: dummy_test.py",
            command=("python", "-m", "unittest", "dummy_test"),
            target="dummy_test.py",
        )
        failed_result = ToolResult(
            False,
            "Scoped test verification failed for dummy_test.py: 0 tests were executed.",
            error_code="scoped_test_zero_tests",
        )
        failed_item = Mock()
        failed_item.check = failed_check
        failed_item.result = failed_result
        failed_report.results = [failed_item]
        mock_validator.execute.return_value = failed_report

        events: list[dict] = []
        runtime = CodingAgentRuntimeV3(
            provider=provider,
            validator=mock_validator,
            approval_resolver=lambda req: True,
        )

        report = runtime.run(f"Create {self.test_filename} and run validation", on_event=events.append)

        # Must fail promptly
        self.assertEqual(report.status, TaskStatus.FAILED)
        self.assertIn("Validation failure repeated without workspace modifications", report.answer)
        self.assertIn("0 tests were found by the test runner", report.answer)
        # Should NOT have reached recovery limit 6
        self.assertNotIn("Recovery limit (6) exhausted", report.answer)
        # Provider should only have been called 3 times (action 1, action 2 attempt 1, action 3 attempt 2 which halts)
        self.assertLessEqual(provider.decide_next_action.call_count, 3)

    def test_file_does_not_exist_before_approval_and_exists_only_after_approval(self) -> None:
        """Assert file does not exist prior to / during approval, and exists only after approval is granted."""
        actions = [
            AgentAction(
                ActionKind.TOOL,
                "Create file",
                tool="create_file",
                arguments={"path": self.test_filename, "content": "print('hello')\n"},
            ),
            AgentAction(
                ActionKind.RESPOND,
                "Done.",
                answer="Created file.",
            ),
        ]
        provider = Mock()
        provider.decide_next_action.side_effect = actions

        checked_non_existence = False

        def resolving_checker(request: ApprovalRequest) -> bool:
            nonlocal checked_non_existence
            # Pre-condition check: file must NOT exist when approval is requested
            self.assertFalse(
                self.test_path.exists(),
                "File MUST NOT exist before or during approval request!"
            )
            checked_non_existence = True
            return True

        runtime = CodingAgentRuntimeV3(
            provider=provider,
            approval_resolver=resolving_checker,
        )

        self.assertFalse(self.test_path.exists())
        report = runtime.run(f"Create {self.test_filename} with approval before writing")

        self.assertTrue(checked_non_existence, "Approval resolver must have been invoked!")
        self.assertTrue(self.test_path.exists(), "File must exist after approval is granted!")
        self.assertEqual(self.test_path.read_text(encoding="utf-8"), "print('hello')\n")

    def test_terminal_command_rejection_blocks_task(self) -> None:
        """When validation terminal command approval is rejected, task enters BLOCKED state and command is not executed."""
        provider = Mock()
        actions = [
            AgentAction(
                ActionKind.TOOL,
                "Create file",
                tool="create_file",
                arguments={"path": self.test_filename, "content": "x = 1\n"},
            ),
            AgentAction(
                ActionKind.COMPLETE,
                "Complete task",
                answer="Done.",
                evidence_step_ids=(1,),
            ),
        ]
        provider.decide_next_action.side_effect = actions

        # Approve file creation, but reject terminal command approval
        def resolver(request: ApprovalRequest) -> bool:
            if request.kind == "command" or request.title == "Terminal command":
                return False
            return True

        mock_validator = Mock()
        mock_validator.plan.return_value = ValidationPlan(
            (
                ValidationCheck(
                    ValidationKind.PROJECT_TEST,
                    "Run tests",
                    command=("python", "-m", "unittest", "discover", "-v"),
                ),
            )
        )
        rejected_report = Mock()
        rejected_report.passed = False
        rejected_item = Mock()
        rejected_item.check = mock_validator.plan.return_value.checks[0]
        rejected_item.result = ToolResult(
            False,
            "The user rejected the terminal command. Nothing was executed.",
            error_code="user_rejected",
        )
        rejected_report.results = [rejected_item]
        mock_validator.execute.return_value = rejected_report

        runtime = CodingAgentRuntimeV3(
            provider=provider,
            validator=mock_validator,
            approval_resolver=resolver,
        )

        report = runtime.run(f"Create {self.test_filename} and run tests")
        self.assertEqual(report.status, TaskStatus.BLOCKED)
        self.assertIn("Blocked: required validation command approval was rejected", report.answer)
