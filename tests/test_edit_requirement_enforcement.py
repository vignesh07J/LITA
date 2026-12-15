"""Regression tests for edit requirement enforcement and false-completion prevention.

Verifies:
1. An edit request cannot complete after only list_files.
2. An edit request cannot complete after only read_file.
3. A required edit triggers an approval proposal before mutation.
4. A rejected edit cannot satisfy the change requirement and leaves file unapplied.
5. An approved edit must be verified against the saved file contents on disk.
6. An unrelated successful test or file listing cannot satisfy the edit requirement.
7. Informational questions can still complete without unnecessary mutations.
"""

from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from agent.actions import ActionKind, AgentAction
from agent.contracts import ToolResult
from agent.requirements import ReqKind
from agent.runtime_v3 import CodingAgentRuntimeV3
from agent.task_state_v3 import TaskStatus
from project.discovery import ProjectDiscovery
from security.approval import ApprovalRequest
from security.audit import AuditLogger
from tools.safe_terminal import run_safe_terminal
from validation.engine import ValidationEngine
from validation.models import (
    ValidationCheck,
    ValidationKind,
    ValidationPlan,
    ValidationReport,
    ValidationResult,
)


LIVE_MULTIPLY_PROMPT = (
    "In `lita_approval_final_probe.py`, ensure that `multiply(a, b)` "
    "returns `a * b` and that its unit test verifies "
    "`multiply(4, 3) == 12`. If both requirements are already satisfied, "
    "do not modify the file unnecessarily. Run the relevant unit tests, "
    "confirm they pass, and report the result. If either requirement is "
    "missing or incorrect, make only the necessary change and run the tests "
    "again."
)


class EditRequirementEnforcementTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.mkdtemp()
        self.workspace_path = Path(self.temp_dir)
        self.audit_log_path = self.workspace_path / "test_audit.jsonl"
        self.audit_logger = AuditLogger(self.audit_log_path)

        # Existing probe file
        self.probe_filename = "lita_approval_final_probe.py"
        self.probe_path = self.workspace_path / self.probe_filename
        self.initial_probe_content = (
            "import unittest\n\n"
            "def add(a, b):\n"
            "    return a + b\n\n"
            "class TestAddFunction(unittest.TestCase):\n"
            "    def test_add(self):\n"
            "        self.assertEqual(add(2, 3), 5)\n"
        )
        self.probe_path.write_text(self.initial_probe_content, encoding="utf-8")

        self.fixed_probe_content = (
            "import unittest\n\n"
            "def add(a, b):\n"
            "    return a + b\n\n"
            "def subtract(a, b):\n"
            "    return a - b\n\n"
            "class TestAddFunction(unittest.TestCase):\n"
            "    def test_add(self):\n"
            "        self.assertEqual(add(2, 3), 5)\n\n"
            "    def test_subtract(self):\n"
            "        self.assertEqual(subtract(5, 3), 2)\n"
        )

    def tearDown(self) -> None:
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_edit_request_cannot_complete_after_only_list_files(self) -> None:
        """An edit request cannot complete after only list_files."""
        task = f"edit the existing file {self.probe_filename} by adding a subtract(a, b) function and a corresponding unit test."

        provider = Mock()
        provider.decide_next_action.side_effect = [
            AgentAction(
                ActionKind.TOOL,
                "List files",
                tool="list_files",
                arguments={"path": "."},
            ),
            AgentAction(
                ActionKind.COMPLETE,
                "Premature completion after list_files",
                answer=f"Verified: {self.probe_filename} exists.",
                evidence_step_ids=(1,),
            ),
        ]

        with patch("agent.runtime_v3.safe_path", side_effect=lambda p: self.workspace_path / p), \
             patch("tools.files.safe_path", side_effect=lambda p: self.workspace_path / p), \
             patch("tools.safe_terminal.WORKSPACE", self.workspace_path):

            runtime = CodingAgentRuntimeV3(
                provider=provider,
                approval_resolver=lambda req: True,
                audit=self.audit_logger,
            )

            report = runtime.run(task)

            # Task must NOT be marked COMPLETED!
            self.assertNotEqual(report.status, TaskStatus.COMPLETED)
            self.assertEqual(self.probe_path.read_text(encoding="utf-8"), self.initial_probe_content)

            # Verify requirements are not satisfied
            mod_req = next(
                r for r in report.state.requirements.requirements
                if r.description.endswith(" is modified")
            )
            self.assertFalse(mod_req.satisfied)

    def test_edit_request_cannot_complete_after_only_read_file(self) -> None:
        """An edit request cannot complete after only read_file."""
        task = f"edit the existing file {self.probe_filename} by adding a subtract(a, b) function and a corresponding unit test."

        provider = Mock()
        provider.decide_next_action.side_effect = [
            AgentAction(
                ActionKind.TOOL,
                "Read file",
                tool="read_file",
                arguments={"path": self.probe_filename},
            ),
            AgentAction(
                ActionKind.COMPLETE,
                "Premature completion after read_file",
                answer="Read file contents.",
                evidence_step_ids=(1,),
            ),
        ]

        with patch("agent.runtime_v3.safe_path", side_effect=lambda p: self.workspace_path / p), \
             patch("tools.files.safe_path", side_effect=lambda p: self.workspace_path / p), \
             patch("tools.safe_terminal.WORKSPACE", self.workspace_path):

            runtime = CodingAgentRuntimeV3(
                provider=provider,
                approval_resolver=lambda req: True,
                audit=self.audit_logger,
            )

            report = runtime.run(task)

            # Task must NOT be marked COMPLETED!
            self.assertNotEqual(report.status, TaskStatus.COMPLETED)
            self.assertEqual(self.probe_path.read_text(encoding="utf-8"), self.initial_probe_content)

            mod_req = next(
                r for r in report.state.requirements.requirements
                if r.description.endswith(" is modified")
            )
            self.assertFalse(mod_req.satisfied)

    def test_required_edit_triggers_approval_proposal_before_mutation(self) -> None:
        """A required edit triggers an explicit approval request before mutation."""
        task = f"edit the existing file {self.probe_filename} by adding a subtract(a, b) function and a corresponding unit test."

        provider = Mock()
        provider.decide_next_action.side_effect = [
            AgentAction(
                ActionKind.TOOL,
                "Read file",
                tool="read_file",
                arguments={"path": self.probe_filename},
            ),
            AgentAction(
                ActionKind.TOOL,
                "Edit file",
                tool="edit_file",
                arguments={"path": self.probe_filename, "new_content": self.fixed_probe_content},
            ),
            AgentAction(
                ActionKind.COMPLETE,
                "Complete",
                answer="Completed",
                evidence_step_ids=(1, 2),
            ),
        ]

        approval_called = {"count": 0}

        def resolver(req: ApprovalRequest) -> bool:
            approval_called["count"] += 1
            # File must NOT be modified yet when approval is requested
            self.assertEqual(self.probe_path.read_text(encoding="utf-8"), self.initial_probe_content)
            self.assertIn("def subtract", req.new_content)
            return True

        mock_validator = Mock()
        test_check = ValidationCheck(
            ValidationKind.PROJECT_TEST,
            f"Run requested test: {self.probe_filename}",
            command=("python", "-m", "unittest", "-v", self.probe_filename[:-3]),
            target=self.probe_filename,
        )
        mock_validator.plan.return_value = ValidationPlan((test_check,))
        mock_validator.execute.return_value = ValidationReport(
            [
                ValidationResult(
                    test_check,
                    ToolResult(
                        True,
                        "Ran 2 tests in 0.01s\nOK",
                        data={
                            "target": self.probe_filename,
                            "tests_run": 2,
                            "tests_passed": 2,
                            "exit_code": 0,
                        },
                        validation_performed=True,
                    ),
                )
            ]
        )

        with patch("agent.runtime_v3.safe_path", side_effect=lambda p: self.workspace_path / p), \
             patch("tools.files.safe_path", side_effect=lambda p: self.workspace_path / p), \
             patch("tools.safe_terminal.WORKSPACE", self.workspace_path):

            runtime = CodingAgentRuntimeV3(
                provider=provider,
                validator=mock_validator,
                approval_resolver=resolver,
                audit=self.audit_logger,
            )

            report = runtime.run(task)

            self.assertEqual(approval_called["count"], 1)
            self.assertEqual(report.status, TaskStatus.COMPLETED)
            self.assertEqual(self.probe_path.read_text(encoding="utf-8"), self.fixed_probe_content)

    def test_rejected_edit_cannot_satisfy_change_requirement(self) -> None:
        """A rejected edit leaves the file unapplied and blocks task completion."""
        task = f"edit the existing file {self.probe_filename} by adding a subtract(a, b) function and a corresponding unit test."

        provider = Mock()
        provider.decide_next_action.side_effect = [
            AgentAction(
                ActionKind.TOOL,
                "Read file",
                tool="read_file",
                arguments={"path": self.probe_filename},
            ),
            AgentAction(
                ActionKind.TOOL,
                "Edit file",
                tool="edit_file",
                arguments={"path": self.probe_filename, "new_content": self.fixed_probe_content},
            ),
        ]

        def reject_resolver(req: ApprovalRequest) -> bool:
            return False

        with patch("agent.runtime_v3.safe_path", side_effect=lambda p: self.workspace_path / p), \
             patch("tools.files.safe_path", side_effect=lambda p: self.workspace_path / p), \
             patch("tools.safe_terminal.WORKSPACE", self.workspace_path):

            runtime = CodingAgentRuntimeV3(
                provider=provider,
                approval_resolver=reject_resolver,
                audit=self.audit_logger,
            )

            report = runtime.run(task)

            # Task must be BLOCKED, not COMPLETED
            self.assertEqual(report.status, TaskStatus.BLOCKED)
            # File must remain untouched
            self.assertEqual(self.probe_path.read_text(encoding="utf-8"), self.initial_probe_content)

            mod_req = next(
                r for r in report.state.requirements.requirements
                if r.description.endswith(" is modified")
            )
            self.assertFalse(mod_req.satisfied)

    def test_approved_edit_verified_against_saved_file_contents(self) -> None:
        """An approved edit is verified against the saved file contents on disk."""
        task = f"edit the existing file {self.probe_filename} by adding a subtract(a, b) function and a corresponding unit test."

        provider = Mock()
        provider.decide_next_action.side_effect = [
            AgentAction(
                ActionKind.TOOL,
                "Read file",
                tool="read_file",
                arguments={"path": self.probe_filename},
            ),
            AgentAction(
                ActionKind.TOOL,
                "Edit file",
                tool="edit_file",
                arguments={"path": self.probe_filename, "new_content": self.fixed_probe_content},
            ),
            AgentAction(
                ActionKind.COMPLETE,
                "Complete task",
                answer="Edit applied and verified.",
                evidence_step_ids=(1, 2),
            ),
        ]

        mock_validator = Mock()
        test_check = ValidationCheck(
            ValidationKind.PROJECT_TEST,
            f"Run requested test: {self.probe_filename}",
            command=("python", "-m", "unittest", "-v", self.probe_filename[:-3]),
            target=self.probe_filename,
        )
        mock_validator.plan.return_value = ValidationPlan((test_check,))
        mock_validator.execute.return_value = ValidationReport(
            [
                ValidationResult(
                    test_check,
                    ToolResult(
                        True,
                        "Ran 2 tests in 0.01s\nOK",
                        data={
                            "target": self.probe_filename,
                            "tests_run": 2,
                            "tests_passed": 2,
                            "exit_code": 0,
                        },
                        validation_performed=True,
                    ),
                )
            ]
        )

        with patch("agent.runtime_v3.safe_path", side_effect=lambda p: self.workspace_path / p), \
             patch("tools.files.safe_path", side_effect=lambda p: self.workspace_path / p), \
             patch("tools.safe_terminal.WORKSPACE", self.workspace_path):

            runtime = CodingAgentRuntimeV3(
                provider=provider,
                validator=mock_validator,
                approval_resolver=lambda req: True,
                audit=self.audit_logger,
            )

            report = runtime.run(task)

            self.assertEqual(report.status, TaskStatus.COMPLETED)
            self.assertIn("subtract", self.probe_path.read_text(encoding="utf-8"))
            self.assertIn(f"{self.probe_filename} is modified", report.answer)

            mod_req = next(
                r for r in report.state.requirements.requirements
                if r.description.endswith(" is modified")
            )
            self.assertTrue(mod_req.satisfied)

    def test_unrelated_successful_test_or_listing_cannot_satisfy_edit(self) -> None:
        """An unrelated successful test or file listing cannot satisfy the edit requirement."""
        task = f"edit the existing file {self.probe_filename} by adding a subtract(a, b) function and a corresponding unit test."

        provider = Mock()
        provider.decide_next_action.side_effect = [
            AgentAction(
                ActionKind.TOOL,
                "List files",
                tool="list_files",
                arguments={"path": "."},
            ),
            AgentAction(
                ActionKind.COMPLETE,
                "Attempt complete after listing",
                answer="Files listed.",
                evidence_step_ids=(1,),
            ),
        ]

        with patch("agent.runtime_v3.safe_path", side_effect=lambda p: self.workspace_path / p), \
             patch("tools.files.safe_path", side_effect=lambda p: self.workspace_path / p), \
             patch("tools.safe_terminal.WORKSPACE", self.workspace_path):

            runtime = CodingAgentRuntimeV3(
                provider=provider,
                approval_resolver=lambda req: True,
                audit=self.audit_logger,
            )

            report = runtime.run(task)

            self.assertNotEqual(report.status, TaskStatus.COMPLETED)
            self.assertEqual(self.probe_path.read_text(encoding="utf-8"), self.initial_probe_content)

    def test_informational_question_completes_without_mutation(self) -> None:
        """Informational questions can still complete without unnecessary mutations."""
        task = "What files are in the repository and how is the project structured?"

        provider = Mock()
        provider.decide_next_action.side_effect = [
            AgentAction(
                ActionKind.TOOL,
                "List files",
                tool="list_files",
                arguments={"path": "."},
            ),
            AgentAction(
                ActionKind.TOOL,
                "Read candidate file",
                tool="read_file",
                arguments={"path": self.probe_filename},
            ),
            AgentAction(
                ActionKind.RESPOND,
                "Report inspection findings",
                answer=f"Verified: {self.probe_filename} contains math functions.",
                evidence_step_ids=(1, 2),
            ),
        ]

        with patch("agent.runtime_v3.safe_path", side_effect=lambda p: self.workspace_path / p), \
             patch("tools.files.safe_path", side_effect=lambda p: self.workspace_path / p), \
             patch("tools.safe_terminal.WORKSPACE", self.workspace_path):

            runtime = CodingAgentRuntimeV3(
                provider=provider,
                approval_resolver=lambda req: True,
                audit=self.audit_logger,
            )

            report = runtime.run(task)
            self.assertEqual(report.status, TaskStatus.COMPLETED)
            self.assertEqual(len(report.state.changed_paths), 0)
            self.assertEqual(
                self.probe_path.read_text(encoding="utf-8"),
                self.initial_probe_content,
            )

    def test_existing_requested_outcome_runs_approved_tests_without_modification(self) -> None:
        """A correct no-op outcome is read, verified, and validated through the trusted path."""
        original_content = (
            "import unittest\n\n"
            "def multiply(a, b):\n"
            "    return a * b\n\n"
            "class TestMultiply(unittest.TestCase):\n"
            "    def test_multiply(self):\n"
            "        self.assertEqual(multiply(4, 3), 12)\n"
        )
        self.probe_path.write_text(original_content, encoding="utf-8")
        provider = Mock()
        provider.decide_next_action.side_effect = [
            AgentAction(
                ActionKind.TOOL,
                "Read requested file",
                tool="read_file",
                arguments={"path": self.probe_filename},
            ),
            AgentAction(
                ActionKind.COMPLETE,
                "Claim verified result before validation",
                answer="The requested outcome is correct and tests passed.",
                evidence_step_ids=(1,),
            ),
            AgentAction(
                ActionKind.COMPLETE,
                "Report validated result",
                answer="The requested outcome is correct and tests passed.",
                evidence_step_ids=(1,),
            ),
        ]
        approvals: list[ApprovalRequest] = []

        def approve(request: ApprovalRequest) -> bool:
            approvals.append(request)
            return True

        discovery = ProjectDiscovery()
        validator = ValidationEngine(discovery)

        with patch("agent.runtime_v3.safe_path", side_effect=lambda p: self.workspace_path / p), \
             patch("tools.files.safe_path", side_effect=lambda p: self.workspace_path / p), \
             patch("validation.engine.safe_path", side_effect=lambda p: self.workspace_path / p), \
             patch("project.discovery.WORKSPACE", self.workspace_path), \
             patch("tools.safe_terminal.WORKSPACE", self.workspace_path), \
             patch.object(validator, "execute", wraps=validator.execute) as execute:
            runtime = CodingAgentRuntimeV3(
                provider=provider,
                discovery=discovery,
                validator=validator,
                approval_resolver=approve,
                audit=self.audit_logger,
            )
            report = runtime.run(LIVE_MULTIPLY_PROMPT)

        self.assertEqual(
            report.status,
            TaskStatus.COMPLETED,
            f"{report.answer}; steps={[(step.action.tool, step.result.summary) for step in report.state.steps]}; "
            f"requirements={report.state.requirements.pending()}",
        )
        self.assertEqual(self.probe_path.read_text(encoding="utf-8"), original_content)
        self.assertTrue(
            any(step.succeeded and step.action.tool == "read_file" for step in report.state.steps)
        )
        outcome = next(
            requirement
            for requirement in report.state.requirements.requirements
            if requirement.kind is ReqKind.OUTCOME_HOLDS
        )
        self.assertTrue(outcome.satisfied)
        self.assertTrue(execute.called)
        self.assertTrue(any(request.kind == "command" for request in approvals))
        test_results = [
            step.result
            for step in report.state.steps
            if step.result.validation_performed
            and isinstance(step.result.data, dict)
            and step.result.data.get("tests_run", 0) > 0
        ]
        self.assertTrue(test_results)
        self.assertEqual(test_results[0].data.get("exit_code"), 0)
        self.assertTrue(
            any(
                requirement.kind is not None
                and requirement.kind is ReqKind.TESTS_PASS
                and requirement.satisfied
                for requirement in report.state.requirements.requirements
            )
        )

    def test_failed_or_absent_test_evidence_cannot_complete_live_prompt(self) -> None:
        """A completion claim cannot replace failed or missing trusted test evidence."""
        original_content = (
            "import unittest\n\n"
            "def multiply(a, b):\n"
            "    return a * b\n\n"
            "class TestMultiply(unittest.TestCase):\n"
            "    def test_multiply(self):\n"
            "        self.assertEqual(multiply(4, 3), 12)\n"
        )
        self.probe_path.write_text(original_content, encoding="utf-8")
        check = ValidationCheck(
            ValidationKind.PROJECT_TEST,
            f"Run requested test: {self.probe_filename}",
            command=("python", "-m", "unittest", self.probe_filename[:-3]),
            target=self.probe_filename,
        )
        failed_report = ValidationReport(
            [
                ValidationResult(
                    check,
                    ToolResult(
                        False,
                        "Requested test failed.",
                        data={
                            "target": self.probe_filename,
                            "tests_run": 1,
                            "tests_passed": 0,
                            "exit_code": 1,
                        },
                        validation_performed=True,
                    ),
                )
            ]
        )

        for validation_report in (failed_report, ValidationReport()):
            with self.subTest(validation_report=validation_report):
                provider = Mock()
                provider.decide_next_action.side_effect = [
                    AgentAction(
                        ActionKind.TOOL,
                        "Read requested file",
                        tool="read_file",
                        arguments={"path": self.probe_filename},
                    ),
                    *[
                        AgentAction(
                            ActionKind.COMPLETE,
                            "Claim tests passed",
                            answer="The requested outcome is correct and tests passed.",
                            evidence_step_ids=(1,),
                        )
                        for _ in range(6)
                    ],
                ]
                validator = Mock()
                validator.plan.return_value = ValidationPlan((check,))
                validator.execute.return_value = validation_report

                with patch("agent.runtime_v3.safe_path", side_effect=lambda p: self.workspace_path / p), \
                     patch("tools.files.safe_path", side_effect=lambda p: self.workspace_path / p), \
                     patch("tools.safe_terminal.WORKSPACE", self.workspace_path):
                    runtime = CodingAgentRuntimeV3(
                        provider=provider,
                        validator=validator,
                        approval_resolver=lambda request: True,
                        audit=self.audit_logger,
                    )
                    report = runtime.run(LIVE_MULTIPLY_PROMPT)

                self.assertNotEqual(report.status, TaskStatus.COMPLETED)
                self.assertEqual(
                    self.probe_path.read_text(encoding="utf-8"),
                    original_content,
                )

    def test_inspection_of_satisfied_file_does_not_require_modification_or_validation(self) -> None:
        self.probe_path.write_text(self.fixed_probe_content, encoding="utf-8")
        task = (
            f"Inspect {self.probe_filename} and verify the subtract function and "
            "unit test exist. Do not modify it if already satisfied."
        )
        provider = Mock()
        provider.decide_next_action.side_effect = [
            AgentAction(
                ActionKind.TOOL,
                "Discover associated tests",
                tool="list_files",
                arguments={"path": "."},
            ),
            AgentAction(
                ActionKind.TOOL,
                "Read the requested file",
                tool="read_file",
                arguments={"path": self.probe_filename},
            ),
            AgentAction(
                ActionKind.RESPOND,
                "Report verified inspection",
                answer=(
                    "### Files Inspected\n"
                    f"- {self.probe_filename}\n\n"
                    "### Behaviors Examined\n"
                    "- The subtract function and its embedded unit test were inspected.\n\n"
                    "### Confirmed Bugs\n"
                    "- No bug was found in the subtract function or its unit test.\n\n"
                    "### Potential Risks\n"
                    "- The tested input range is limited to the cases in the current file.\n\n"
                    "### Missing Test Coverage\n"
                    "- No separately associated test file was discovered; the unit test is embedded in the source.\n\n"
                    "### Recommendations\n"
                    "- Add boundary cases for negative values and zero."
                ),
                evidence_step_ids=(1, 2),
            ),
        ]
        validator = Mock()

        with patch("agent.runtime_v3.safe_path", side_effect=lambda p: self.workspace_path / p), \
             patch("tools.files.safe_path", side_effect=lambda p: self.workspace_path / p), \
             patch("tools.safe_terminal.WORKSPACE", self.workspace_path):
            report = CodingAgentRuntimeV3(
                provider=provider,
                validator=validator,
                audit=self.audit_logger,
            ).run(task)

        self.assertEqual(report.status, TaskStatus.COMPLETED)
        self.assertEqual(report.state.changed_paths, set())
        self.assertFalse(report.state.validation_required)
        self.assertFalse(
            any(
                requirement.description.endswith(" is modified")
                for requirement in report.state.requirements.requirements
            )
        )
        validator.execute.assert_not_called()
        self.assertEqual(self.probe_path.read_text(encoding="utf-8"), self.fixed_probe_content)


if __name__ == "__main__":
    unittest.main()
