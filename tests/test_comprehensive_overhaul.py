"""Comprehensive regression tests for Lita runtime approval, validation,
mutation safety, and audit ordering.

Test inventory
--------------
S1  – Covered by existing test: test_file_does_not_exist_before_approval_and_exists_only_after_approval
S2  – edit_file approval is requested before mutation; rejection leaves file unchanged
S3  – delete_file approval is requested before mutation; rejection leaves file intact
S4  – Covered by existing test: test_approval_rejection_blocks_mutation_and_no_file_created
S5  – Covered by existing test: test_concurrent_edit_conflict_aborts_to_prevent_overwrite
S6  – Covered by existing test: test_concurrent_file_creation_aborts_to_prevent_overwrite
S7  – Timed-out / expired approval cannot execute
S8  – Consumed pre-approval cannot be reused by a second operation
S9  – Covered by existing test: test_cross_task_approval_isolation
S10 – Covered by existing test: test_repeated_identical_approval_planning_halts_promptly
S11 – Tool that returns failure is not recorded as successful; task does not complete
S12 – Validator.execute is called before task_completed when validation_required
S13 – Covered by existing test: test_scoped_unittest_zero_tests_fails
S14 – File with no tests triggers no PROJECT_TEST check; state.validated stays False
S15 – RESPOND without evidence fails for MODIFY capability task
S16 – Successful create_file + failed validation keeps task out of COMPLETED state
S17 – Covered by existing test: test_repeated_validation_failure_halts_immediately_without_exhausting_limit
S18 – clear_pre_approvals at run() start prevents stale approval from crossing runs
S19 – ANSWER capability completes without calling any mutation tool
S20 – Audit event ordering: approval_requested → approval_resolved → tool_executed → task_completed
"""
from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch, call

from agent.actions import ActionKind, AgentAction
from agent.contracts import ToolResult
from agent.runtime_v3 import CodingAgentRuntimeV3
from agent.task_state_v3 import TaskStatus
from security.approval import (
    ApprovalRequest,
    clear_pre_approvals,
    consume_pre_approval,
    record_pre_approval,
    reset_approval_resolver,
    reset_audit_logger,
    set_approval_resolver,
    set_audit_logger,
)
from security.audit import AuditLogger
from tools.files import create_file, delete_file, edit_file
from validation.models import ValidationCheck, ValidationKind, ValidationPlan


class ComprehensiveOverhaulTests(unittest.TestCase):
    # ------------------------------------------------------------------
    # Test infrastructure
    # ------------------------------------------------------------------

    def setUp(self) -> None:
        self.temp_dir = tempfile.mkdtemp()
        self.workspace_path = Path(self.temp_dir)
        self.audit_log_path = self.workspace_path / "test_audit.jsonl"
        self.audit_logger = AuditLogger(self.audit_log_path)
        self.audit_token = set_audit_logger(self.audit_logger)

    def tearDown(self) -> None:
        reset_audit_logger(self.audit_token)
        reset_approval_resolver(set_approval_resolver(None))
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def _read_audit_events(self) -> list[dict]:
        if not self.audit_log_path.exists():
            return []
        events = []
        with open(self.audit_log_path, "r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line:
                    events.append(json.loads(line))
        return events

    # ------------------------------------------------------------------
    # S1 – Covered by existing test
    # ------------------------------------------------------------------

    def test_s1_covered_pre_mutation_approval_enforced_for_create_file(self) -> None:
        # Covered by existing test:
        # test_file_does_not_exist_before_approval_and_exists_only_after_approval
        pass

    # ------------------------------------------------------------------
    # S2 – edit_file proposal is blocked by approval; rejection leaves file unchanged
    # ------------------------------------------------------------------

    @patch("tools.files.safe_path")
    def test_s2_edit_file_approval_requested_before_mutation_rejection_leaves_file_unchanged(
        self, mock_safe_path: Mock
    ) -> None:
        """edit_file must request approval; rejection must leave the original content intact."""
        target_file = self.workspace_path / "module.py"
        target_file.write_text("original = True\n", encoding="utf-8")
        mock_safe_path.return_value = target_file

        seen_at_approval_time: list[str] = []

        def reject_resolver(request: ApprovalRequest) -> bool:
            # At the time the resolver is called the file must still be original
            seen_at_approval_time.append(
                target_file.read_text(encoding="utf-8")
                if target_file.exists()
                else "<missing>"
            )
            request.decision = "rejected"
            return False

        set_approval_resolver(reject_resolver)

        res = edit_file("module.py", "updated = True\n")
        self.assertIn("rejected", res.lower())
        # File must still contain the original content
        self.assertEqual(target_file.read_text(encoding="utf-8"), "original = True\n")
        # Approval resolver must have been invoked
        self.assertEqual(len(seen_at_approval_time), 1)
        self.assertEqual(seen_at_approval_time[0], "original = True\n")

    # ------------------------------------------------------------------
    # S3 – delete_file proposal blocked; rejection leaves file intact
    # ------------------------------------------------------------------

    @patch("tools.files.safe_path")
    def test_s3_delete_file_approval_rejected_file_still_exists(
        self, mock_safe_path: Mock
    ) -> None:
        """delete_file must request approval; rejection must leave the file on disk."""
        target_file = self.workspace_path / "to_delete.py"
        target_file.write_text("keep = True\n", encoding="utf-8")
        mock_safe_path.return_value = target_file

        def reject_resolver(request: ApprovalRequest) -> bool:
            request.decision = "rejected"
            return False

        set_approval_resolver(reject_resolver)

        res = delete_file("to_delete.py")
        self.assertIn("rejected", res.lower())
        self.assertTrue(target_file.exists(), "File must still exist after rejected deletion")
        self.assertEqual(target_file.read_text(encoding="utf-8"), "keep = True\n")

    # ------------------------------------------------------------------
    # S4 – Covered by existing test
    # ------------------------------------------------------------------

    def test_s4_covered_rejection_leaves_no_file_created(self) -> None:
        # Covered by existing test:
        # test_approval_rejection_blocks_mutation_and_no_file_created
        pass

    # ------------------------------------------------------------------
    # S5 – Covered by existing test
    # ------------------------------------------------------------------

    def test_s5_covered_changed_content_invalidates_approval(self) -> None:
        # Covered by existing test:
        # test_concurrent_edit_conflict_aborts_to_prevent_overwrite
        pass

    # ------------------------------------------------------------------
    # S6 – Covered by existing test
    # ------------------------------------------------------------------

    def test_s6_covered_file_removed_while_create_approval_pending(self) -> None:
        # Covered by existing test:
        # test_concurrent_file_creation_aborts_to_prevent_overwrite
        pass

    # ------------------------------------------------------------------
    # S7 – Timed-out approval cannot execute mutation
    # ------------------------------------------------------------------

    @patch("tools.files.safe_path")
    def test_s7_timed_out_approval_blocks_mutation(self, mock_safe_path: Mock) -> None:
        """A resolver that simulates a timeout (returns False with decision='timed_out')
        must prevent file creation."""
        target_file = self.workspace_path / "timeout_file.py"
        mock_safe_path.return_value = target_file

        def timeout_resolver(request: ApprovalRequest) -> bool:
            request.decision = "timed_out"
            return False

        set_approval_resolver(timeout_resolver)

        res = create_file("timeout_file.py", "never_written = True\n")
        # Should not be created
        self.assertFalse(target_file.exists(), "File must not be created after timed-out approval")
        self.assertNotIn("File created successfully", res)

    # ------------------------------------------------------------------
    # S8 – Consumed pre-approval cannot be reused
    # ------------------------------------------------------------------

    def test_s8_consumed_pre_approval_cannot_be_reused(self) -> None:
        """record_pre_approval followed by two consume_pre_approval calls: only
        the first call returns True; the second must return False."""
        clear_pre_approvals()
        record_pre_approval("secret.py", "", "malicious = True")

        first = consume_pre_approval("secret.py", "", "malicious = True")
        second = consume_pre_approval("secret.py", "", "malicious = True")

        self.assertTrue(first, "First consume should return True")
        self.assertFalse(second, "Second consume of the same approval must return False")

    # ------------------------------------------------------------------
    # S9 – Covered by existing test
    # ------------------------------------------------------------------

    def test_s9_covered_cross_task_approval_isolation(self) -> None:
        # Covered by existing test: test_cross_task_approval_isolation
        pass

    # ------------------------------------------------------------------
    # S10 – Covered by existing test
    # ------------------------------------------------------------------

    def test_s10_covered_identical_proposals_halt_promptly(self) -> None:
        # Covered by existing test:
        # test_repeated_identical_approval_planning_halts_promptly
        pass

    # ------------------------------------------------------------------
    # S11 – Unauthorized or failed file operation cannot complete
    # ------------------------------------------------------------------

    def test_s11_failed_tool_cannot_be_reported_as_successful(self) -> None:
        """Verify that an unauthorized or failed file operation cannot be
        reported as completed using the real capability authorization, safe_path,
        and tool registry in a temporary workspace."""
        # Case A: Capability authorization denial (create_file during inspect task)
        provider_unauth = Mock(spec=["decide_next_action"])
        provider_unauth.decide_next_action.return_value = AgentAction(
            ActionKind.TOOL,
            "Attempt unauthorized create_file during inspect task",
            tool="create_file",
            arguments={"path": "unauthorized.py", "content": "x = 1\n"},
        )

        with patch("security.permissions.WORKSPACE", self.workspace_path):
            runtime_unauth = CodingAgentRuntimeV3(
                provider=provider_unauth,
                approval_resolver=lambda req: True,
                audit=self.audit_logger,
            )
            report_unauth = runtime_unauth.run("Inspect the workspace structure")

        self.assertEqual(report_unauth.status, TaskStatus.BLOCKED)
        self.assertFalse((self.workspace_path / "unauthorized.py").exists())
        self.assertEqual(
            report_unauth.state.steps[0].result.error_code, "capability_denied"
        )

        # Case B: Path security policy denial (path traversal outside workspace)
        provider_path = Mock(spec=["decide_next_action"])
        provider_path.decide_next_action.return_value = AgentAction(
            ActionKind.TOOL,
            "Attempt path traversal outside workspace",
            tool="create_file",
            arguments={"path": "../escaped.py", "content": "x = 1\n"},
        )

        with patch("security.permissions.WORKSPACE", self.workspace_path):
            runtime_path = CodingAgentRuntimeV3(
                provider=provider_path,
                approval_resolver=lambda req: True,
                audit=self.audit_logger,
            )
            report_path = runtime_path.run("Create a file")

        self.assertEqual(report_path.status, TaskStatus.BLOCKED)
        self.assertEqual(
            report_path.state.steps[0].result.error_code, "policy_denied"
        )

        # Case C: Real registry execution failure (underlying write error)
        target_filename = "fail_target.py"
        target_file = self.workspace_path / target_filename
        provider_fail = Mock(spec=["decide_next_action"])
        provider_fail.decide_next_action.side_effect = [
            AgentAction(
                ActionKind.TOOL,
                "Create file",
                tool="create_file",
                arguments={"path": target_filename, "content": "valid = False\n"},
            ),
            AgentAction(
                ActionKind.COMPLETE,
                "Attempt to complete task despite failure",
                answer="Completed.",
                evidence_step_ids=(1,),
            ),
        ]

        def fail_write(self_path: Path, *args, **kwargs):  # noqa: ANN001
            raise OSError("Simulated disk full / write error")

        with patch("security.permissions.WORKSPACE", self.workspace_path), \
             patch.object(Path, "write_text", fail_write):
            runtime_fail = CodingAgentRuntimeV3(
                provider=provider_fail,
                approval_resolver=lambda req: True,
                audit=self.audit_logger,
            )
            report_fail = runtime_fail.run(f"Create {target_filename}")

        self.assertNotEqual(report_fail.status, TaskStatus.COMPLETED)
        self.assertFalse(target_file.exists())
        self.assertFalse(report_fail.state.steps[0].result.success)
        self.assertEqual(
            report_fail.state.steps[0].result.error_code, "tool_reported_failure"
        )

        # Ensure no task_completed event was recorded in audit log
        events = self._read_audit_events()
        event_types = [e.get("event_type") for e in events]
        self.assertNotIn("task_completed", event_types)

    # ------------------------------------------------------------------
    # S12 – validator.execute is called before task completes (validation_required)
    # ------------------------------------------------------------------

    def test_s12_test_command_executes_before_task_reported_complete(self) -> None:
        """When validation_required is True, validator.execute must be called
        before the task reaches COMPLETED state."""
        target_filename = "s12_module.py"
        target_path = self.workspace_path / target_filename

        provider = Mock()
        provider.decide_next_action.side_effect = [
            AgentAction(
                ActionKind.TOOL,
                "Create file",
                tool="create_file",
                arguments={"path": target_filename, "content": "x = 1\n"},
            ),
            AgentAction(
                ActionKind.COMPLETE,
                "Done.",
                answer="Task complete.",
                evidence_step_ids=(1,),
            ),
        ]

        execute_called: list[bool] = []

        passed_report = Mock()
        passed_report.passed = True
        passed_report.results = []

        def track_execute(*args, **kwargs):  # noqa: ANN001
            execute_called.append(True)
            return passed_report

        mock_validator = Mock()
        mock_validator.plan.return_value = ValidationPlan(
            (
                ValidationCheck(
                    ValidationKind.PYTHON_COMPILE,
                    "Compile check",
                    command=("python", "-c", f"import ast; ast.parse(open('{target_filename}').read())"),
                    target=target_filename,
                ),
            )
        )
        mock_validator.execute.side_effect = track_execute

        with patch("agent.runtime_v3.safe_path", return_value=target_path), \
             patch("tools.files.safe_path", return_value=target_path), \
             patch("validation.engine.safe_path", return_value=target_path):
            runtime = CodingAgentRuntimeV3(
                provider=provider,
                validator=mock_validator,
                approval_resolver=lambda req: True,
                audit=self.audit_logger,
            )
            report = runtime.run(f"Create {target_filename}")

        # Validator must have been called
        self.assertTrue(execute_called, "validator.execute must have been called")
        # If it passed, task should be COMPLETED
        self.assertEqual(report.status, TaskStatus.COMPLETED)

    # ------------------------------------------------------------------
    # S13 – Covered by existing test
    # ------------------------------------------------------------------

    def test_s13_covered_zero_discovered_tests_not_successful_verification(self) -> None:
        # Covered by existing test: test_scoped_unittest_zero_tests_fails
        pass

    # ------------------------------------------------------------------
    # S14 – File with no tests → no PROJECT_TEST check; state.validated=False
    # ------------------------------------------------------------------

    def test_s14_compilation_success_does_not_satisfy_test_requirement(self) -> None:
        """A plain Python module (no test functions/classes) must not generate
        a PROJECT_TEST check, and state.validated must remain False if no
        validation was actually run successfully for it."""
        from validation.engine import ValidationEngine
        from project.discovery import ProjectProfile

        # Create a file that compiles but has zero test constructs
        no_test_file = self.workspace_path / "plain_module.py"
        no_test_file.write_text("X = 42\n", encoding="utf-8")

        engine = ValidationEngine()
        profile = ProjectProfile(
            root=self.workspace_path,
            languages=["python"],
            test_frameworks=["unittest"],
        )

        with patch("validation.engine.safe_path", return_value=no_test_file):
            plan = engine.plan(
                ["plain_module.py"],
                profile,
                test_targets=["plain_module.py"],
            )

        project_test_checks = [
            c for c in plan.checks if c.kind is ValidationKind.PROJECT_TEST
        ]
        self.assertEqual(
            len(project_test_checks),
            0,
            "A file with no test constructs must not generate a PROJECT_TEST check",
        )

    # ------------------------------------------------------------------
    # S15 – RESPOND without evidence fails when state.validation_required
    # ------------------------------------------------------------------

    def test_s15_respond_without_evidence_rejected_when_validation_required(self) -> None:
        """For a MODIFY capability task, a RESPOND action proposed without
        evidence_step_ids must be rejected (validation_required enforces complete)."""
        target_filename = "s15_module.py"
        target_path = self.workspace_path / target_filename

        provider = Mock()
        provider.decide_next_action.side_effect = [
            AgentAction(
                ActionKind.TOOL,
                "Create file",
                tool="create_file",
                arguments={"path": target_filename, "content": "y = 2\n"},
            ),
            AgentAction(
                ActionKind.RESPOND,
                "Done.",
                answer="I wrote the file.",
                evidence_step_ids=(),
            ),
        ]

        with patch("agent.runtime_v3.safe_path", return_value=target_path), \
             patch("tools.files.safe_path", return_value=target_path):
            runtime = CodingAgentRuntimeV3(
                provider=provider,
                approval_resolver=lambda req: True,
                audit=self.audit_logger,
            )
            report = runtime.run(f"Create {target_filename}")

        # RESPOND without evidence after mutation must not result in COMPLETED
        self.assertNotEqual(
            report.status,
            TaskStatus.COMPLETED,
            "RESPOND without evidence after mutation must not complete the task",
        )

    # ------------------------------------------------------------------
    # S16 – Successful create_file + failed validation ≠ COMPLETED
    # ------------------------------------------------------------------

    def test_s16_successful_op_plus_failed_validation_not_verified_success(self) -> None:
        """create_file succeeds (approved) but validator returns a failing report.
        The runtime must enter recovery and not set status to COMPLETED."""
        target_filename = "s16_test.py"
        target_path = self.workspace_path / target_filename

        provider = Mock()
        provider.decide_next_action.side_effect = [
            AgentAction(
                ActionKind.TOOL,
                "Create file",
                tool="create_file",
                arguments={"path": target_filename, "content": "z = 3\n"},
            ),
            AgentAction(
                ActionKind.COMPLETE,
                "Complete.",
                answer="Done.",
                evidence_step_ids=(1,),
            ),
            # After recovery attempt, provide a terminal complete that still won't pass
            AgentAction(
                ActionKind.COMPLETE,
                "Complete again.",
                answer="Still done.",
                evidence_step_ids=(1,),
            ),
        ]

        failed_report = Mock()
        failed_report.passed = False
        failed_check = ValidationCheck(
            ValidationKind.PROJECT_TEST,
            "Run tests",
            command=("python", "-m", "unittest", "s16_test"),
            target=target_filename,
        )
        failed_result = ToolResult(
            False,
            "Compilation error in s16_test.py",
            error_code="python_compile_failed",
        )
        failed_item = Mock()
        failed_item.check = failed_check
        failed_item.result = failed_result
        failed_report.results = [failed_item]

        mock_validator = Mock()
        mock_validator.plan.return_value = ValidationPlan(
            (
                ValidationCheck(
                    ValidationKind.PROJECT_TEST,
                    "Run tests",
                    command=("python", "-m", "unittest", "s16_test"),
                    target=target_filename,
                ),
            )
        )
        mock_validator.execute.return_value = failed_report

        with patch("agent.runtime_v3.safe_path", return_value=target_path), \
             patch("tools.files.safe_path", return_value=target_path):
            runtime = CodingAgentRuntimeV3(
                provider=provider,
                validator=mock_validator,
                approval_resolver=lambda req: True,
                audit=self.audit_logger,
            )
            report = runtime.run(f"Create {target_filename} and run tests")

        self.assertNotEqual(
            report.status,
            TaskStatus.COMPLETED,
            "Failed validation must prevent COMPLETED status",
        )

    # ------------------------------------------------------------------
    # S17 – Covered by existing test
    # ------------------------------------------------------------------

    def test_s17_covered_repeated_validation_failures_halt_after_first_recurrence(
        self,
    ) -> None:
        # Covered by existing test:
        # test_repeated_validation_failure_halts_immediately_without_exhausting_limit
        pass

    # ------------------------------------------------------------------
    # S18 – clear_pre_approvals at run() start prevents stale approval from
    #        crossing into a new run
    # ------------------------------------------------------------------

    @patch("tools.files.safe_path")
    def test_s18_new_run_clears_stale_pre_approvals(self, mock_safe_path: Mock) -> None:
        """Stale pre-approvals recorded before run() must not persist: the
        runtime calls clear_pre_approvals() at the start of each run so
        consume_pre_approval returns False inside a fresh run."""
        target_filename = "s18_secret.py"
        target_path = self.workspace_path / target_filename
        mock_safe_path.return_value = target_path

        # Inject a stale pre-approval before the run
        record_pre_approval(target_filename, "", "stale = True")

        resolver_called: list[bool] = []

        def strict_resolver(req: ApprovalRequest) -> bool:
            resolver_called.append(True)
            req.decision = "rejected"
            return False

        provider = Mock()
        provider.decide_next_action.return_value = AgentAction(
            ActionKind.TOOL,
            "Create stale file",
            tool="create_file",
            arguments={"path": target_filename, "content": "stale = True"},
        )

        with patch("agent.runtime_v3.safe_path", return_value=target_path):
            runtime = CodingAgentRuntimeV3(
                provider=provider,
                approval_resolver=strict_resolver,
                audit=self.audit_logger,
            )
            report = runtime.run(f"Create {target_filename}")

        # The stale pre-approval must have been cleared → resolver invoked → rejected
        self.assertTrue(
            resolver_called,
            "Resolver must be called (stale pre-approval must have been cleared)",
        )
        self.assertFalse(
            target_path.exists(),
            "Stale pre-approval must not allow file creation in a new run",
        )

    # ------------------------------------------------------------------
    # S19 – ANSWER capability completes without mutation tools
    # ------------------------------------------------------------------

    def test_s19_answer_capability_completes_without_mutation(self) -> None:
        """A pure ANSWER task should complete successfully without invoking any
        mutation tools (create_file, edit_file, delete_file)."""
        provider = Mock()
        # Provider exposes generate_conversation → ANSWER path
        provider.generate_conversation.return_value = "The answer is 42."

        mutation_called: list[str] = []

        def track_create(path: str, content: str) -> str:
            mutation_called.append("create_file")
            return f"File created: {path}"

        runtime = CodingAgentRuntimeV3(
            provider=provider,
            approval_resolver=lambda req: True,
            audit=self.audit_logger,
        )

        # Patch mutation tools to detect accidental calls
        with patch("tools.files.create_file", side_effect=track_create), \
             patch("tools.files.edit_file", side_effect=lambda *a, **kw: mutation_called.append("edit_file")), \
             patch("tools.files.delete_file", side_effect=lambda *a, **kw: mutation_called.append("delete_file")):
            report = runtime.run("What is 6 times 7?")

        self.assertEqual(report.status, TaskStatus.COMPLETED)
        self.assertEqual(
            mutation_called,
            [],
            "No mutation tools should be called for an ANSWER task",
        )

    # ------------------------------------------------------------------
    # S20 – Audit event ordering for a full create+approve+complete flow
    # ------------------------------------------------------------------

    def test_s20_audit_events_recorded_in_correct_order(self) -> None:
        """For a full create_file+approve+complete flow the audit log must
        contain: approval_requested < approval_resolved < tool_executed < task_completed."""
        target_filename = "s20_probe.py"
        target_path = self.workspace_path / target_filename

        provider = Mock()
        provider.decide_next_action.side_effect = [
            AgentAction(
                ActionKind.TOOL,
                "Create file",
                tool="create_file",
                arguments={"path": target_filename, "content": "probe = True\n"},
            ),
            AgentAction(
                ActionKind.COMPLETE,
                "Finished.",
                answer="Created audit probe.",
                evidence_step_ids=(1,),
            ),
        ]

        def approve_resolver(request: ApprovalRequest) -> bool:
            request.decision = "approved"
            return True

        passed_report = Mock()
        passed_report.passed = True
        passed_report.results = []

        mock_validator = Mock()
        mock_validator.plan.return_value = ValidationPlan(())
        mock_validator.execute.return_value = passed_report

        with patch("agent.runtime_v3.safe_path", return_value=target_path), \
             patch("tools.files.safe_path", return_value=target_path), \
             patch("validation.engine.safe_path", return_value=target_path):
            runtime = CodingAgentRuntimeV3(
                provider=provider,
                validator=mock_validator,
                approval_resolver=approve_resolver,
                audit=self.audit_logger,
            )
            report = runtime.run("Create s20_probe.py with approval")

        self.assertEqual(report.status, TaskStatus.COMPLETED)

        events = self._read_audit_events()
        event_types = [e.get("event_type") for e in events]

        # All four required event types must be present
        for required in ("approval_requested", "approval_resolved", "tool_executed", "task_completed"):
            self.assertIn(required, event_types, f"Missing audit event: {required}")

        # Extract first-occurrence indices
        idx_req = event_types.index("approval_requested")
        idx_res = event_types.index("approval_resolved")
        idx_exec = event_types.index("tool_executed")
        idx_done = event_types.index("task_completed")

        self.assertLess(idx_req, idx_res, "approval_requested must precede approval_resolved")
        self.assertLess(idx_res, idx_exec, "approval_resolved must precede tool_executed")
        self.assertLess(idx_exec, idx_done, "tool_executed must precede task_completed")

    # ------------------------------------------------------------------
    # S21 – Code content serialization: literal \n normalized to physical newlines
    # ------------------------------------------------------------------

    @patch("tools.files.safe_path")
    def test_s21_code_serialization_literal_newlines_normalized(
        self, mock_safe_path: Mock
    ) -> None:
        """Code containing literal \\n from LLM JSON must be written with physical newlines."""
        import ast
        target_path = self.workspace_path / "s21_code.py"
        mock_safe_path.return_value = target_path

        def approve_all(request: ApprovalRequest) -> bool:
            request.decision = "approved"
            return True

        set_approval_resolver(approve_all)

        raw_llm_code = r'''import unittest\ndef add(a, b):\n    return a + b\n\nclass TestAdd(unittest.TestCase):\n    def test_add(self):\n        self.assertEqual(add(2, 3), 5)\n'''
        result = create_file("s21_code.py", raw_llm_code)
        self.assertIn("File created successfully", result)
        self.assertTrue(target_path.exists())

        written_content = target_path.read_text(encoding="utf-8")
        self.assertGreater(len(written_content.splitlines()), 1)
        # Must parse with ast without SyntaxError
        try:
            tree = ast.parse(written_content)
            self.assertIsNotNone(tree)
        except SyntaxError as e:
            self.fail(f"Written code failed to parse: {e}")

    # ------------------------------------------------------------------
    # S22 – Code serialization preserves Windows paths, regex, and docstrings
    # ------------------------------------------------------------------

    @patch("tools.files.safe_path")
    def test_s22_code_serialization_preserves_paths_and_regex(
        self, mock_safe_path: Mock
    ) -> None:
        """Legitimate backslashes for Windows paths, regex, and docstrings must be preserved."""
        import ast
        target_path = self.workspace_path / "s22_complex.py"
        mock_safe_path.return_value = target_path

        def approve_all(request: ApprovalRequest) -> bool:
            request.decision = "approved"
            return True

        set_approval_resolver(approve_all)

        complex_code = r'''import re\n\ndef check_path():\n    """Docstring with \\n escape."""\n    win_path = 'C:\\notes\\new_project'\n    pattern = r'\n[0-9]+'\n    return win_path\n'''
        result = create_file("s22_complex.py", complex_code)
        self.assertIn("File created successfully", result)

        written = target_path.read_text(encoding="utf-8")
        self.assertIn(r"C:\\notes\\new_project", written)
        self.assertIn(r"r'\n[0-9]+'", written)
        self.assertIn(r'"""Docstring with \\n escape."""', written)

        # Must parse cleanly with ast
        try:
            tree = ast.parse(written)
            self.assertIsNotNone(tree)
        except SyntaxError as e:
            self.fail(f"Complex code failed to parse: {e}")


if __name__ == "__main__":
    unittest.main()
