"""Regression tests for preventing repeated edit_file after successful mutation.

Verifies:
1. Successful edit_file followed by verification progresses to validation rather than repeating the same edit.
2. A correctly saved change satisfies its modification requirement immediately.
3. An incomplete edit leads to a meaningful corrective edit rather than an identical repeated action.
4. Failed validation leads to correction or truthful failure, not an identical action on unchanged content.
5. Duplicate-action protection remains strictly enforced.
6. Rejected edits cause no mutation on disk and remain BLOCKED.
7. A successful edit alone does not prove requested tests passed; central completion gate enforces validation.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from agent.actions import ActionKind, AgentAction
from agent.contracts import ToolResult
from agent.requirements import ReqKind
from agent.runtime_v3 import CodingAgentRuntimeV3
from agent.task_state_v3 import TaskState, TaskStatus
from llm.ollama_provider import OllamaProvider
from security.approval import ApprovalRequest
from security.audit import AuditLogger
from validation.models import (
    ValidationCheck,
    ValidationKind,
    ValidationPlan,
    ValidationReport,
    ValidationResult,
)


PROMPT = (
    "Edit the existing file `lita_approval_final_probe.py` in my authorized workspace. "
    "Add a function named `subtract(a, b)` that returns `a - b`, and add a unit test "
    "verifying that `subtract(5, 3) == 2`. Preserve the existing function and test. "
    "Inspect the file and show me the exact proposed diff. Wait for my explicit "
    "approval before modifying anything. After approval, apply the edit, verify the "
    "saved contents, and run Python compilation. Then propose a test command targeting "
    "this specific file and wait for my approval before executing it. Report the actual "
    "number of tests executed and the exit code. Do not report success unless the "
    "requested changes are saved and the tests pass."
)


class RepeatedEditPreventionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.mkdtemp()
        self.workspace_path = Path(self.temp_dir)
        self.audit_log_path = self.workspace_path / "test_audit.jsonl"
        self.audit_logger = AuditLogger(self.audit_log_path)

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

        self.complete_probe_content = (
            "import unittest\n\n"
            "def add(a, b):\n"
            "    return a + b\n\n"
            "def subtract(a, b):\n"
            "    return a - b\n\n"
            "class TestAddFunction(unittest.TestCase):\n"
            "    def test_add(self):\n"
            "        self.assertEqual(add(2, 3), 5)\n\n"
            "class TestSubtractFunction(unittest.TestCase):\n"
            "    def test_subtract(self):\n"
            "        self.assertEqual(subtract(5, 3), 2)\n"
        )

        self.incomplete_probe_content = (
            "import unittest\n\n"
            "def add(a, b):\n"
            "    return a + b\n\n"
            "def subtract(a, b):\n"
            "    return a - b\n\n"
            "class TestAddFunction(unittest.TestCase):\n"
            "    def test_add(self):\n"
            "        self.assertEqual(add(2, 3), 5)\n"
        )

    def tearDown(self) -> None:
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_correctly_saved_change_satisfies_modification_requirement(self) -> None:
        """A correctly saved change satisfies its modification requirement immediately."""
        with (
            patch("agent.runtime_v3.safe_path", side_effect=lambda p: self.workspace_path / p),
            patch("tools.files.safe_path", side_effect=lambda p: self.workspace_path / p),
            patch("validation.engine.safe_path", side_effect=lambda p: self.workspace_path / p),
            patch("security.permissions.safe_path", side_effect=lambda p: self.workspace_path / p),
            patch("security.permissions.WORKSPACE", self.workspace_path),
            patch("tools.safe_terminal.WORKSPACE", self.workspace_path),
        ):
            runtime = CodingAgentRuntimeV3(audit=self.audit_logger)
            state = TaskState(task=PROMPT)
            state.requirements = runtime.requirement_parser.parse(PROMPT)
            runtime.task_capability = runtime.capability_router.classify(PROMPT).capability
            runtime.current_capability = runtime.task_capability

            mod_req = f"{self.probe_filename} is modified"
            self.assertIn(mod_req, state.pending_requirements())

            action = AgentAction(
                ActionKind.TOOL,
                "Apply complete edit",
                tool="edit_file",
                arguments={
                    "path": self.probe_filename,
                    "new_content": self.complete_probe_content,
                },
            )

            runtime.approval_resolver = lambda req: True
            report = runtime._run_tool_action(state, action)
            self.assertIsNone(report)

            self.assertNotIn(mod_req, state.pending_requirements())
            req_obj = next(r for r in state.requirements.requirements if r.description == mod_req)
            self.assertTrue(req_obj.satisfied)
            self.assertIn(self.probe_filename, state.changed_paths)

    def test_incomplete_edit_keeps_requirement_pending_and_enables_correction(self) -> None:
        """An incomplete edit leaves the requirement pending so a corrective edit can be made."""
        with (
            patch("agent.runtime_v3.safe_path", side_effect=lambda p: self.workspace_path / p),
            patch("tools.files.safe_path", side_effect=lambda p: self.workspace_path / p),
            patch("validation.engine.safe_path", side_effect=lambda p: self.workspace_path / p),
            patch("security.permissions.safe_path", side_effect=lambda p: self.workspace_path / p),
            patch("security.permissions.WORKSPACE", self.workspace_path),
            patch("tools.safe_terminal.WORKSPACE", self.workspace_path),
        ):
            runtime = CodingAgentRuntimeV3(audit=self.audit_logger)
            state = TaskState(task=PROMPT)
            state.requirements = runtime.requirement_parser.parse(PROMPT)
            runtime.task_capability = runtime.capability_router.classify(PROMPT).capability
            runtime.current_capability = runtime.task_capability

            mod_req = f"{self.probe_filename} is modified"

            incomplete_action = AgentAction(
                ActionKind.TOOL,
                "Incomplete edit without unit test",
                tool="edit_file",
                arguments={
                    "path": self.probe_filename,
                    "new_content": self.incomplete_probe_content,
                },
            )
            runtime.approval_resolver = lambda req: True
            report = runtime._run_tool_action(state, incomplete_action)
            self.assertIsNone(report)

            self.assertIn(mod_req, state.pending_requirements())
            req_obj = next(r for r in state.requirements.requirements if r.description == mod_req)
            self.assertFalse(req_obj.satisfied)

            from agent.context import ContextBuilder
            from project.discovery import ProjectProfile

            profile = ProjectProfile(root=self.workspace_path)
            catalog = runtime.registry.planner_catalog(
                runtime.capability_router.allowed_tools(
                    runtime.current_capability,
                    state.validation_required,
                )
            )
            ctx = ContextBuilder().build(state, profile.planner_context(), catalog)
            self.assertIn(self.probe_filename, ctx.inspected_files)
            self.assertIn("def subtract(a, b):", ctx.inspected_files[self.probe_filename])
            self.assertIn("incomplete", (ctx.guidance or "").lower())

            corrective_action = AgentAction(
                ActionKind.TOOL,
                "Corrective edit adding unit test",
                tool="edit_file",
                arguments={
                    "path": self.probe_filename,
                    "new_content": self.complete_probe_content,
                },
            )

            blocked = runtime._apply_hard_action_filter(state, corrective_action)
            self.assertIsNone(blocked)

            report = runtime._run_tool_action(state, corrective_action)
            self.assertIsNone(report)

            self.assertNotIn(mod_req, state.pending_requirements())
            self.assertTrue(req_obj.satisfied)

    def test_already_satisfied_modification_is_validated_before_completion(self) -> None:
        task = (
            f"Edit the existing file {self.probe_filename} "
            "by adding a function named subtract(a, b) that returns a - b, and add a unit test verifying that subtract(5, 3) == 2. Run the tests."
        )
        self.probe_path.write_text(self.complete_probe_content, encoding="utf-8")

        provider = Mock()
        provider.decide_next_action.side_effect = [
            AgentAction(
                ActionKind.TOOL,
                "Inspect the requested target",
                tool="read_file",
                arguments={"path": self.probe_filename},
            ),
            AgentAction(
                ActionKind.COMPLETE,
                "The requested change is already present",
                answer="The requested change is already present.",
                evidence_step_ids=(1,),
            ),
        ]

        compile_check = ValidationCheck(
            ValidationKind.PYTHON_COMPILE,
            f"Compile {self.probe_filename}",
            path=self.probe_filename,
        )
        test_check = ValidationCheck(
            ValidationKind.PROJECT_TEST,
            f"Run tests for {self.probe_filename}",
            command=("python", "-m", "unittest", "-v", self.probe_filename[:-3]),
            target=self.probe_filename,
        )
        validator = Mock()
        validator.plan.return_value = ValidationPlan((compile_check, test_check))
        validator.execute.return_value = ValidationReport(
            [
                ValidationResult(
                    compile_check,
                    ToolResult(True, "Python compilation passed."),
                ),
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
                ),
            ]
        )

        with (
            patch("agent.runtime_v3.safe_path", side_effect=lambda p: self.workspace_path / p),
            patch("tools.files.safe_path", side_effect=lambda p: self.workspace_path / p),
            patch("validation.engine.safe_path", side_effect=lambda p: self.workspace_path / p),
            patch("security.permissions.safe_path", side_effect=lambda p: self.workspace_path / p),
            patch("security.permissions.WORKSPACE", self.workspace_path),
            patch("tools.safe_terminal.WORKSPACE", self.workspace_path),
        ):
            runtime = CodingAgentRuntimeV3(
                provider=provider,
                validator=validator,
                audit=self.audit_logger,
            )
            report = runtime.run(task)

        self.assertEqual(report.status, TaskStatus.COMPLETED)
        self.assertEqual(report.state.changed_paths, set())
        self.assertTrue(
            next(
                req
                for req in report.state.requirements.requirements
                if req.description == f"{self.probe_filename} is modified"
            ).satisfied
        )
        self.assertTrue(
            next(
                req
                for req in report.state.requirements.requirements
                if req.description == "tests pass"
            ).satisfied
        )
        validator.plan.assert_called_once()
        self.assertIn(self.probe_filename, validator.plan.call_args.args[0])
        self.assertEqual(validator.plan.call_args.kwargs["test_targets"], [self.probe_filename])

    def test_verified_noop_forces_tests_before_repeated_completion(self) -> None:
        filename = "lita_noop_multiply_test.py"
        target = self.workspace_path / filename
        content = (
            "import unittest\n\n"
            "def multiply(a, b):\n"
            "    return a * b\n\n"
            "class TestMultiply(unittest.TestCase):\n"
            "    def test_multiply(self):\n"
            "        self.assertEqual(multiply(2, 3), 6)\n"
        )
        target.write_text(content, encoding="utf-8")
        initial_hash = hashlib.sha256(target.read_bytes()).hexdigest()

        task = f"Ensure multiply returns a*b in {filename}, run tests, and don't modify unnecessarily."
        provider = Mock()

        def complete_forever(context):
            successful_evidence = [
                item["step_id"]
                for item in context.evidence
                if item["success"]
            ]
            if not successful_evidence:
                return AgentAction(
                    ActionKind.TOOL,
                    "Read the requested outcome target",
                    tool="read_file",
                    arguments={"path": filename},
                )
            return AgentAction(
                ActionKind.COMPLETE,
                "Claim completion",
                answer="The requested outcome is present.",
                evidence_step_ids=(successful_evidence[-1],),
            )

        provider.decide_next_action.side_effect = complete_forever
        check = ValidationCheck(
            ValidationKind.PROJECT_TEST,
            f"Run requested test: {filename}",
            command=("python", "-m", "unittest", "-v", filename[:-3]),
            target=filename,
        )
        validator = Mock()
        validator.plan.return_value = ValidationPlan((check,))
        validator.execute.return_value = ValidationReport(
            [
                ValidationResult(
                    check,
                    ToolResult(
                        True,
                        "Ran 1 test in 0.01s\nOK",
                        data={
                            "target": filename,
                            "tests_run": 1,
                            "tests_passed": 1,
                            "exit_code": 0,
                        },
                        validation_performed=True,
                    ),
                ),
            ]
        )

        with (
            patch("agent.runtime_v3.safe_path", side_effect=lambda p: self.workspace_path / p),
            patch("tools.files.safe_path", side_effect=lambda p: self.workspace_path / p),
            patch("validation.engine.safe_path", side_effect=lambda p: self.workspace_path / p),
            patch("security.permissions.safe_path", side_effect=lambda p: self.workspace_path / p),
            patch("security.permissions.WORKSPACE", self.workspace_path),
            patch("tools.safe_terminal.WORKSPACE", self.workspace_path),
        ):
            report = CodingAgentRuntimeV3(
                provider=provider,
                validator=validator,
                audit=self.audit_logger,
            ).run(task)

        self.assertEqual(report.status, TaskStatus.COMPLETED)
        self.assertEqual(provider.decide_next_action.call_count, 3)
        validator.execute.assert_called_once()
        self.assertEqual(
            hashlib.sha256(target.read_bytes()).hexdigest(),
            initial_hash,
        )
        self.assertTrue(
            next(
                requirement
                for requirement in report.state.requirements.requirements
                if requirement.kind is ReqKind.TESTS_PASS
            ).satisfied
        )
        self.assertFalse(
            CodingAgentRuntimeV3._verify_expected_outcome(
                content,
                "multiply",
                "a + b",
                True,
            )
        )

    def test_noop_modification_cannot_complete_with_validation_outstanding(self) -> None:
        task = (
            f"Edit the existing file {self.probe_filename} "
            "by adding a function named subtract(a, b) that returns a - b, and add a unit test verifying that subtract(5, 3) == 2. Run the tests."
        )
        self.probe_path.write_text(self.complete_probe_content, encoding="utf-8")

        provider = Mock()
        completion = AgentAction(
            ActionKind.COMPLETE,
            "The requested change is already present",
            answer="The requested change is already present.",
            evidence_step_ids=(1,),
        )
        provider.decide_next_action.side_effect = [
            AgentAction(
                ActionKind.TOOL,
                "Inspect the requested target",
                tool="read_file",
                arguments={"path": self.probe_filename},
            ),
            completion,
            completion,
        ]

        check = ValidationCheck(
            ValidationKind.PROJECT_TEST,
            f"Run tests for {self.probe_filename}",
            command=("python", "-m", "unittest", "-v", self.probe_filename[:-3]),
            target=self.probe_filename,
        )
        validator = Mock()
        validator.plan.return_value = ValidationPlan((check,))
        validator.execute.return_value = ValidationReport(
            [
                ValidationResult(
                    check,
                    ToolResult(
                        False,
                        "Ran 2 tests; 1 failed.",
                        error_code="test_failed",
                        data={
                            "target": self.probe_filename,
                            "tests_run": 2,
                            "tests_passed": 1,
                            "exit_code": 1,
                        },
                        validation_performed=True,
                    ),
                ),
            ]
        )

        with (
            patch("agent.runtime_v3.safe_path", side_effect=lambda p: self.workspace_path / p),
            patch("tools.files.safe_path", side_effect=lambda p: self.workspace_path / p),
            patch("validation.engine.safe_path", side_effect=lambda p: self.workspace_path / p),
            patch("security.permissions.safe_path", side_effect=lambda p: self.workspace_path / p),
            patch("security.permissions.WORKSPACE", self.workspace_path),
            patch("tools.safe_terminal.WORKSPACE", self.workspace_path),
        ):
            report = CodingAgentRuntimeV3(
                provider=provider,
                validator=validator,
                audit=self.audit_logger,
            ).run(task)

        self.assertNotEqual(report.status, TaskStatus.COMPLETED)
        self.assertFalse(
            next(
                req
                for req in report.state.requirements.requirements
                if req.description == "tests pass"
            ).satisfied
        )
        validator.execute.assert_called_once()

    def test_noop_modification_cannot_satisfy_tests_with_compile_only_validation(self) -> None:
        task = (
            f"Edit the existing file {self.probe_filename} "
            "by adding a function named subtract(a, b) that returns a - b, and add a unit test verifying that subtract(5, 3) == 2. Run the tests."
        )
        self.probe_path.write_text(self.complete_probe_content, encoding="utf-8")

        provider = Mock()
        completion = AgentAction(
            ActionKind.COMPLETE,
            "The requested change is already present",
            answer="The requested change is already present.",
            evidence_step_ids=(1,),
        )
        provider.decide_next_action.side_effect = [
            AgentAction(
                ActionKind.TOOL,
                "Inspect the requested target",
                tool="read_file",
                arguments={"path": self.probe_filename},
            ),
            completion,
            completion,
        ]
        compile_check = ValidationCheck(
            ValidationKind.PYTHON_COMPILE,
            f"Compile {self.probe_filename}",
            path=self.probe_filename,
        )
        validator = Mock()
        validator.plan.return_value = ValidationPlan((compile_check,))
        validator.execute.return_value = ValidationReport(
            [ValidationResult(compile_check, ToolResult(True, "Python compilation passed."))]
        )

        with (
            patch("agent.runtime_v3.safe_path", side_effect=lambda p: self.workspace_path / p),
            patch("tools.files.safe_path", side_effect=lambda p: self.workspace_path / p),
            patch("validation.engine.safe_path", side_effect=lambda p: self.workspace_path / p),
            patch("security.permissions.safe_path", side_effect=lambda p: self.workspace_path / p),
            patch("security.permissions.WORKSPACE", self.workspace_path),
            patch("tools.safe_terminal.WORKSPACE", self.workspace_path),
        ):
            report = CodingAgentRuntimeV3(
                provider=provider,
                validator=validator,
                audit=self.audit_logger,
            ).run(task)

        self.assertNotEqual(report.status, TaskStatus.COMPLETED)
        self.assertFalse(
            next(
                req
                for req in report.state.requirements.requirements
                if req.description == "tests pass"
            ).satisfied
        )
        validator.execute.assert_called_once()

    def test_noop_modification_cannot_use_unrelated_test_validation(self) -> None:
        task = (
            f"Edit the existing file {self.probe_filename} "
            "by adding a function named subtract(a, b) that returns a - b, and add a unit test verifying that subtract(5, 3) == 2. Run the tests."
        )
        self.probe_path.write_text(self.complete_probe_content, encoding="utf-8")
        runtime = CodingAgentRuntimeV3(audit=self.audit_logger)
        state = TaskState(task=task)
        state.requirements = runtime.requirement_parser.parse(task)
        runtime._initial_file_snapshots = {
            self.probe_filename: self.complete_probe_content,
        }
        state.mark_validated()
        state.add_step(
            AgentAction(
                ActionKind.TOOL,
                "Inspect the requested target",
                tool="read_file",
                arguments={"path": self.probe_filename},
            ),
            ToolResult(True, self.complete_probe_content),
            TaskStatus.PROGRESS,
        )
        state.add_step(
            AgentAction(ActionKind.TOOL, "Run unrelated tests", tool="run_terminal"),
            ToolResult(
                True,
                "Ran 1 test.",
                data={"target": "unrelated_test.py", "tests_run": 1},
            ),
            TaskStatus.VALIDATED,
        )

        with (
            patch("agent.runtime_v3.safe_path", side_effect=lambda p: self.workspace_path / p),
            patch("validation.engine.safe_path", side_effect=lambda p: self.workspace_path / p),
        ):
            runtime._sync_outcome_requirements(state)

        self.assertFalse(
            next(
                req
                for req in state.requirements.requirements
                if req.description == "tests pass"
            ).satisfied
        )

    def test_noop_response_cannot_bypass_validation_that_has_not_run(self) -> None:
        task = (
            f"Edit the existing file {self.probe_filename} "
            "by adding a function named subtract(a, b) that returns a - b, and add a unit test verifying that subtract(5, 3) == 2. Run the tests."
        )
        self.probe_path.write_text(self.complete_probe_content, encoding="utf-8")

        provider = Mock()
        provider.decide_next_action.side_effect = [
            AgentAction(
                ActionKind.TOOL,
                "Inspect the requested target",
                tool="read_file",
                arguments={"path": self.probe_filename},
            ),
            AgentAction(
                ActionKind.RESPOND,
                "Respond before required validation",
                answer="The requested change is already present.",
                evidence_step_ids=(1,),
            ),
        ]
        validator = Mock()

        with (
            patch("agent.runtime_v3.safe_path", side_effect=lambda p: self.workspace_path / p),
            patch("tools.files.safe_path", side_effect=lambda p: self.workspace_path / p),
            patch("validation.engine.safe_path", side_effect=lambda p: self.workspace_path / p),
            patch("security.permissions.safe_path", side_effect=lambda p: self.workspace_path / p),
            patch("security.permissions.WORKSPACE", self.workspace_path),
            patch("tools.safe_terminal.WORKSPACE", self.workspace_path),
        ):
            report = CodingAgentRuntimeV3(
                provider=provider,
                validator=validator,
                audit=self.audit_logger,
            ).run(task)

        self.assertNotEqual(report.status, TaskStatus.COMPLETED)
        validator.execute.assert_not_called()

    def test_unrelated_evidence_cannot_support_noop_completion(self) -> None:
        task = (
            f"Edit the existing file {self.probe_filename} "
            "by adding a function named subtract(a, b) that returns a - b, and add a unit test verifying that subtract(5, 3) == 2. Run the tests."
        )
        self.probe_path.write_text(self.complete_probe_content, encoding="utf-8")
        other_file = self.workspace_path / "unrelated.py"
        other_file.write_text("value = 1\n", encoding="utf-8")
        provider = Mock()
        provider.decide_next_action.side_effect = [
            AgentAction(
                ActionKind.TOOL,
                "Inspect the requested target",
                tool="read_file",
                arguments={"path": self.probe_filename},
            ),
            AgentAction(
                ActionKind.TOOL,
                "Inspect an unrelated file",
                tool="read_file",
                arguments={"path": other_file.name},
            ),
            AgentAction(
                ActionKind.COMPLETE,
                "Complete using unrelated evidence",
                answer="The requested change is already present.",
                evidence_step_ids=(2,),
            ),
        ]
        validator = Mock()

        with (
            patch("agent.runtime_v3.safe_path", side_effect=lambda p: self.workspace_path / p),
            patch("tools.files.safe_path", side_effect=lambda p: self.workspace_path / p),
            patch("validation.engine.safe_path", side_effect=lambda p: self.workspace_path / p),
            patch("security.permissions.safe_path", side_effect=lambda p: self.workspace_path / p),
            patch("security.permissions.WORKSPACE", self.workspace_path),
            patch("tools.safe_terminal.WORKSPACE", self.workspace_path),
        ):
            report = CodingAgentRuntimeV3(
                provider=provider,
                validator=validator,
                audit=self.audit_logger,
            ).run(task)

        self.assertNotEqual(report.status, TaskStatus.COMPLETED)
        self.assertEqual(report.state.steps[-1].result.error_code, "invalid_evidence")
        validator.execute.assert_not_called()

    def test_incomplete_preexisting_change_does_not_satisfy_noop(self) -> None:
        task = (
            f"Edit the existing file {self.probe_filename} "
            "by adding a function named subtract(a, b) that returns a - b, and add a unit test verifying that subtract(5, 3) == 2."
        )
        self.probe_path.write_text(self.incomplete_probe_content, encoding="utf-8")
        provider = Mock()
        completion = AgentAction(
            ActionKind.COMPLETE,
            "The requested change is already present",
            answer="The requested change is already present.",
            evidence_step_ids=(1,),
        )
        provider.decide_next_action.side_effect = [
            AgentAction(
                ActionKind.TOOL,
                "Inspect the requested target",
                tool="read_file",
                arguments={"path": self.probe_filename},
            ),
            completion,
            completion,
        ]

        with (
            patch("agent.runtime_v3.safe_path", side_effect=lambda p: self.workspace_path / p),
            patch("tools.files.safe_path", side_effect=lambda p: self.workspace_path / p),
            patch("validation.engine.safe_path", side_effect=lambda p: self.workspace_path / p),
            patch("security.permissions.safe_path", side_effect=lambda p: self.workspace_path / p),
            patch("security.permissions.WORKSPACE", self.workspace_path),
            patch("tools.safe_terminal.WORKSPACE", self.workspace_path),
        ):
            report = CodingAgentRuntimeV3(
                provider=provider,
                audit=self.audit_logger,
            ).run(task)

        self.assertNotEqual(report.status, TaskStatus.COMPLETED)
        self.assertFalse(
            next(
                req
                for req in report.state.requirements.requirements
                if req.description == f"{self.probe_filename} is modified"
            ).satisfied
        )

    def test_preexisting_function_with_wrong_return_does_not_satisfy_noop(self) -> None:
        task = (
            f"Edit the existing file {self.probe_filename} "
            "by adding a function named subtract(a, b) that returns a - b, and add a unit test verifying that subtract(5, 3) == 2."
        )
        self.probe_path.write_text(
            "import unittest\n\n"
            "def subtract(a, b):\n"
            "    return a + b\n\n"
            "class TestSubtract(unittest.TestCase):\n"
            "    def test_subtract(self):\n"
            "        self.assertEqual(subtract(5, 3), 2)\n",
            encoding="utf-8",
        )
        provider = Mock()
        completion = AgentAction(
            ActionKind.COMPLETE,
            "The requested change is already present",
            answer="The requested change is already present.",
            evidence_step_ids=(1,),
        )
        provider.decide_next_action.side_effect = [
            AgentAction(
                ActionKind.TOOL,
                "Inspect the requested target",
                tool="read_file",
                arguments={"path": self.probe_filename},
            ),
            completion,
            completion,
        ]

        with (
            patch("agent.runtime_v3.safe_path", side_effect=lambda p: self.workspace_path / p),
            patch("tools.files.safe_path", side_effect=lambda p: self.workspace_path / p),
            patch("validation.engine.safe_path", side_effect=lambda p: self.workspace_path / p),
            patch("security.permissions.safe_path", side_effect=lambda p: self.workspace_path / p),
            patch("security.permissions.WORKSPACE", self.workspace_path),
            patch("tools.safe_terminal.WORKSPACE", self.workspace_path),
        ):
            report = CodingAgentRuntimeV3(
                provider=provider,
                audit=self.audit_logger,
            ).run(task)

        self.assertNotEqual(report.status, TaskStatus.COMPLETED)
        self.assertFalse(
            next(
                req
                for req in report.state.requirements.requirements
                if req.kind is ReqKind.MUST_CHANGE
            ).satisfied
        )

    def test_rejected_edit_remains_blocked_when_target_was_already_satisfied(self) -> None:
        task = (
            f"Edit the existing file {self.probe_filename} "
            "by adding a function named subtract(a, b) that returns a - b, and add a unit test verifying that subtract(5, 3) == 2."
        )
        self.probe_path.write_text(self.complete_probe_content, encoding="utf-8")
        provider = Mock()
        provider.decide_next_action.side_effect = [
            AgentAction(
                ActionKind.TOOL,
                "Inspect the requested target",
                tool="read_file",
                arguments={"path": self.probe_filename},
            ),
            AgentAction(
                ActionKind.TOOL,
                "Propose a different edit",
                tool="edit_file",
                arguments={
                    "path": self.probe_filename,
                    "new_content": self.initial_probe_content,
                },
            ),
        ]

        with (
            patch("agent.runtime_v3.safe_path", side_effect=lambda p: self.workspace_path / p),
            patch("tools.files.safe_path", side_effect=lambda p: self.workspace_path / p),
            patch("validation.engine.safe_path", side_effect=lambda p: self.workspace_path / p),
            patch("security.permissions.safe_path", side_effect=lambda p: self.workspace_path / p),
            patch("security.permissions.WORKSPACE", self.workspace_path),
            patch("tools.safe_terminal.WORKSPACE", self.workspace_path),
        ):
            report = CodingAgentRuntimeV3(
                provider=provider,
                approval_resolver=lambda req: False,
                audit=self.audit_logger,
            ).run(task)

        self.assertEqual(report.status, TaskStatus.BLOCKED)
        self.assertEqual(self.probe_path.read_text(encoding="utf-8"), self.complete_probe_content)

    def test_lifecycle_pseudo_tools_are_not_authorized_as_tools(self) -> None:
        task = (
            f"Edit the existing file {self.probe_filename} "
            "by adding a function named subtract(a, b) and a unit test."
        )

        for tool in ("respond", "complete"):
            with self.subTest(tool=tool):
                provider = Mock()
                provider.decide_next_action.return_value = AgentAction(
                    ActionKind.TOOL,
                    f"Try to invoke {tool} as a tool",
                    tool=tool,
                    arguments={"answer": "Done"},
                )
                with (
                    patch("agent.runtime_v3.safe_path", side_effect=lambda p: self.workspace_path / p),
                    patch("tools.files.safe_path", side_effect=lambda p: self.workspace_path / p),
                    patch("tools.safe_terminal.WORKSPACE", self.workspace_path),
                ):
                    report = CodingAgentRuntimeV3(
                        provider=provider,
                        audit=self.audit_logger,
                    ).run(task)

                self.assertEqual(report.status, TaskStatus.BLOCKED)
                self.assertEqual(report.state.steps[-1].result.error_code, "capability_denied")

    def test_lifecycle_pseudo_tools_normalize_to_schema_and_reject_ambiguity(self) -> None:
        normalized = OllamaProvider._normalize_action_payload(
            {
                "kind": "tool",
                "tool": "complete",
                "arguments": {"answer": "Already satisfied."},
                "evidence_step_ids": [1],
            },
            {
                "recent_evidence": [
                    {
                        "step_id": 1,
                        "tool": "read_file",
                        "success": True,
                    }
                ]
            },
        )
        action = AgentAction.from_dict(normalized)
        self.assertEqual(action.kind, ActionKind.COMPLETE)
        self.assertIsNone(action.tool)
        self.assertEqual(action.answer, "Already satisfied.")
        self.assertEqual(action.evidence_step_ids, (1,))

        malformed = [
            {
                "kind": "tool",
                "tool": "respond",
                "arguments": {},
            },
            {
                "kind": "tool",
                "tool": "complete",
                "arguments": {"answer": "One answer", "reason": "Another field"},
            },
            {
                "kind": "respond",
                "tool": "complete",
                "answer": "Conflicting lifecycle markers.",
            },
        ]
        for payload in malformed:
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                OllamaProvider._normalize_action_payload(payload, {})

    def test_successful_edit_progresses_to_validation_instead_of_repeating(self) -> None:
        """After a successful complete edit, provider does not repeat edit_file but advances to tests or validation."""
        provider = OllamaProvider()

        context = {
            "task": PROMPT,
            "changed_paths": [self.probe_filename],
            "pending_requirements": ["tests pass"],
            "inspected_files": {
                self.probe_filename: self.complete_probe_content,
            },
            "recent_evidence": [
                {
                    "step_id": 1,
                    "tool": "read_file",
                    "arguments": {"path": self.probe_filename},
                    "success": True,
                    "status": "progress",
                },
                {
                    "step_id": 2,
                    "tool": "edit_file",
                    "arguments": {
                        "path": self.probe_filename,
                        "new_content": self.complete_probe_content,
                    },
                    "success": True,
                    "status": "progress",
                },
            ],
            "validation_required": True,
        }

        mock_resp = Mock()
        mock_resp.message.content = json.dumps(
            {
                "kind": "tool",
                "tool": "edit_file",
                "arguments": {
                    "path": self.probe_filename,
                    "new_content": self.complete_probe_content,
                },
                "reason": "Propose the edit again",
            }
        )

        with patch("llm.ollama_provider.ollama.chat", return_value=mock_resp):
            action = provider.decide_next_action(context)

        self.assertNotEqual(action.tool, "edit_file")
        if action.kind is ActionKind.TOOL:
            self.assertEqual(action.tool, "run_terminal")
            self.assertIn("lita_approval_final_probe", action.arguments.get("command", ""))
        else:
            self.assertEqual(action.kind, ActionKind.COMPLETE)

    def test_duplicate_action_protection_remains_enforced(self) -> None:
        """Duplicate action protection remains strictly enforced for identical proposals."""
        with (
            patch("agent.runtime_v3.safe_path", side_effect=lambda p: self.workspace_path / p),
            patch("tools.files.safe_path", side_effect=lambda p: self.workspace_path / p),
            patch("validation.engine.safe_path", side_effect=lambda p: self.workspace_path / p),
            patch("security.permissions.safe_path", side_effect=lambda p: self.workspace_path / p),
            patch("security.permissions.WORKSPACE", self.workspace_path),
            patch("tools.safe_terminal.WORKSPACE", self.workspace_path),
        ):
            runtime = CodingAgentRuntimeV3(audit=self.audit_logger)
            state = TaskState(task=PROMPT)
            state.requirements = runtime.requirement_parser.parse(PROMPT)
            runtime.task_capability = runtime.capability_router.classify(PROMPT).capability
            runtime.current_capability = runtime.task_capability

            action = AgentAction(
                ActionKind.TOOL,
                "Edit probe file",
                tool="edit_file",
                arguments={
                    "path": self.probe_filename,
                    "new_content": self.complete_probe_content,
                },
            )

            runtime.approval_resolver = lambda req: True
            runtime._run_tool_action(state, action)

            blocked_msg = runtime._apply_hard_action_filter(state, action)
            self.assertIsNotNone(blocked_msg)
            self.assertIn("Duplicate action blocked", blocked_msg)
            self.assertIn("already succeeded", blocked_msg)

    def test_repetition_guard_is_scoped_to_each_run(self) -> None:
        """Repeated tool calls are blocked in one task but allowed again in the next."""
        actions = [
            AgentAction(
                ActionKind.TOOL,
                f"List project files attempt {attempt}",
                tool="list_files",
                arguments={"path": "."},
            )
            for attempt in range(1, 5)
        ]
        provider = Mock()
        provider.decide_next_action.side_effect = actions[:3] + [
            AgentAction(
                ActionKind.RESPOND,
                "Acknowledge listing failure",
                answer="Cannot inspect project structure after repeated listing failures.",
            )
        ]
        runtime = CodingAgentRuntimeV3(
            provider=provider,
            audit=self.audit_logger,
        )
        with patch.object(
            runtime.registry,
            "execute",
            side_effect=[
                ToolResult(False, "Temporary listing failure."),
                ToolResult(False, "Temporary listing failure."),
                ToolResult(True, "project.py"),
            ],
        ) as execute:
            first_report = runtime.run("Inspect project structure.")
            self.assertEqual(first_report.status, TaskStatus.FAILED)
            self.assertIn(
                "repetition_blocked",
                [step.result.error_code for step in first_report.state.steps],
                [
                    (step.action.tool, step.result.error_code, step.result.summary)
                    for step in first_report.state.steps
                ],
            )
            self.assertEqual(runtime.recovery.attempts_used, 3)

            provider.decide_next_action.side_effect = [
                actions[3],
                AgentAction(
                    ActionKind.RESPOND,
                    "Conclude inspection with findings",
                    answer="Project structure inspected successfully.",
                    evidence_step_ids=(1,),
                ),
            ]
            second_report = runtime.run("Inspect project structure.")

        self.assertEqual(second_report.status, TaskStatus.COMPLETED)
        self.assertTrue(second_report.state.steps[0].succeeded)
        self.assertEqual(execute.call_count, 3)
        self.assertEqual(runtime.recovery.attempts_used, 0)
        self.assertNotIn(
            "repetition_blocked",
            [step.result.error_code for step in second_report.state.steps],
        )

    def test_rejected_edits_cause_no_mutation(self) -> None:
        """Rejected edits cause no mutation on disk and task status becomes BLOCKED."""
        provider = Mock()
        provider.decide_next_action.side_effect = [
            AgentAction(
                ActionKind.TOOL,
                "Propose edit",
                tool="edit_file",
                arguments={
                    "path": self.probe_filename,
                    "new_content": self.complete_probe_content,
                },
            ),
        ]

        with (
            patch("agent.runtime_v3.safe_path", side_effect=lambda p: self.workspace_path / p),
            patch("tools.files.safe_path", side_effect=lambda p: self.workspace_path / p),
            patch("validation.engine.safe_path", side_effect=lambda p: self.workspace_path / p),
            patch("security.permissions.safe_path", side_effect=lambda p: self.workspace_path / p),
            patch("security.permissions.WORKSPACE", self.workspace_path),
            patch("tools.safe_terminal.WORKSPACE", self.workspace_path),
        ):
            runtime = CodingAgentRuntimeV3(
                provider=provider,
                approval_resolver=lambda req: False,
                audit=self.audit_logger,
            )
            report = runtime.run(PROMPT)

        self.assertEqual(report.status, TaskStatus.BLOCKED)
        self.assertEqual(self.probe_path.read_text(encoding="utf-8"), self.initial_probe_content)

    def test_successful_edit_alone_does_not_prove_tests_passed(self) -> None:
        """A successful edit alone cannot complete a task that requires tests to pass."""
        failing_probe_content = (
            "import unittest\n\n"
            "def add(a, b):\n"
            "    return a + b\n\n"
            "def subtract(a, b):\n"
            "    return a - b\n\n"
            "class TestAddFunction(unittest.TestCase):\n"
            "    def test_add(self):\n"
            "        self.assertEqual(add(2, 3), 5)\n\n"
            "class TestSubtractFunction(unittest.TestCase):\n"
            "    def test_subtract(self):\n"
            "        self.assertEqual(subtract(5, 3), 999)\n"
        )

        provider = Mock()
        provider.decide_next_action.side_effect = [
            AgentAction(
                ActionKind.TOOL,
                "Apply edit with failing test",
                tool="edit_file",
                arguments={
                    "path": self.probe_filename,
                    "new_content": failing_probe_content,
                },
            ),
            AgentAction(
                ActionKind.COMPLETE,
                "Try complete without test execution",
                answer="Saved changes.",
                evidence_step_ids=(1,),
            ),
            AgentAction(
                ActionKind.RESPOND,
                "Halt after rejection",
                answer="Cannot complete without tests.",
                evidence_step_ids=(1,),
            ),
        ]

        with (
            patch("agent.runtime_v3.safe_path", side_effect=lambda p: self.workspace_path / p),
            patch("tools.files.safe_path", side_effect=lambda p: self.workspace_path / p),
            patch("validation.engine.safe_path", side_effect=lambda p: self.workspace_path / p),
            patch("security.permissions.safe_path", side_effect=lambda p: self.workspace_path / p),
            patch("security.permissions.WORKSPACE", self.workspace_path),
            patch("tools.safe_terminal.WORKSPACE", self.workspace_path),
        ):
            runtime = CodingAgentRuntimeV3(
                provider=provider,
                approval_resolver=lambda req: True,
                audit=self.audit_logger,
            )
            report = runtime.run(PROMPT)

        self.assertNotEqual(report.status, TaskStatus.COMPLETED)

    def test_end_to_end_flow_with_scoped_test_execution_completes(self) -> None:
        """End-to-end: read -> edit (approved) -> runtime tests (approved) -> complete."""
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
                "Apply edit",
                tool="edit_file",
                arguments={
                    "path": self.probe_filename,
                    "new_content": self.complete_probe_content,
                },
            ),
            AgentAction(
                ActionKind.COMPLETE,
                "Task completed with verified test execution",
                answer="Ran 2 tests with exit code 0. Result: PASSED.",
                evidence_step_ids=(2, 3),
            ),
        ]

        approvals: list[ApprovalRequest] = []

        def resolver(req: ApprovalRequest) -> bool:
            approvals.append(req)
            return True

        with (
            patch("agent.runtime_v3.safe_path", side_effect=lambda p: self.workspace_path / p),
            patch("tools.files.safe_path", side_effect=lambda p: self.workspace_path / p),
            patch("validation.engine.safe_path", side_effect=lambda p: self.workspace_path / p),
            patch("security.permissions.safe_path", side_effect=lambda p: self.workspace_path / p),
            patch("security.permissions.WORKSPACE", self.workspace_path),
            patch("tools.safe_terminal.WORKSPACE", self.workspace_path),
        ):
            runtime = CodingAgentRuntimeV3(
                provider=provider,
                approval_resolver=resolver,
                audit=self.audit_logger,
            )
            report = runtime.run(PROMPT)

        self.assertEqual(report.status, TaskStatus.COMPLETED)

        approval_titles = [a.title for a in approvals]
        self.assertIn(self.probe_filename, approval_titles)
        self.assertIn("Terminal command", approval_titles)

        disk_content = self.probe_path.read_text(encoding="utf-8")
        self.assertIn("def subtract(a, b):", disk_content)
        self.assertIn("class TestSubtractFunction(unittest.TestCase):", disk_content)


if __name__ == "__main__":
    unittest.main()
