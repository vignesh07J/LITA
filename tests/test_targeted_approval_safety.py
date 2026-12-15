from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from agent.actions import ActionKind, AgentAction
from agent.contracts import ToolResult
from agent.runtime_v3 import CodingAgentRuntimeV3
from agent.task_state_v3 import TaskStatus
from security.approval import (
    ApprovalRequest,
    get_last_approval_id,
    request_approval,
    reset_approval_resolver,
    reset_audit_logger,
    set_approval_resolver,
    set_audit_logger,
)
from security.audit import AuditEvent, AuditLogger
from tools.files import create_file, delete_file, edit_file


class TargetedApprovalSafetyTests(unittest.TestCase):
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
        with open(self.audit_log_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    events.append(json.loads(line))
        return events

    @patch("tools.files.safe_path")
    def test_pre_approval_file_safety_rejection_leaves_no_dir_or_file(
        self, mock_safe_path
    ) -> None:
        """Directory creation and file creation must not occur if approval is rejected."""
        nested_dir = self.workspace_path / "sub" / "folder"
        target_file = nested_dir / "new_module.py"
        mock_safe_path.return_value = target_file

        def reject_resolver(request: ApprovalRequest) -> bool:
            self.assertFalse(nested_dir.exists(), "Directory should not be created before approval")
            self.assertFalse(target_file.exists(), "File should not be created before approval")
            request.decision = "rejected"
            return False

        set_approval_resolver(reject_resolver)

        res = create_file("sub/folder/new_module.py", "x = 1\n")
        self.assertIn("rejected", res)
        self.assertFalse(nested_dir.exists(), "Directory must not exist after rejection")
        self.assertFalse(target_file.exists(), "File must not exist after rejection")

    @patch("tools.files.safe_path")
    def test_approved_change_creates_file_and_dir_after_approval(
        self, mock_safe_path
    ) -> None:
        """When approval is granted, directory and file are created after approval."""
        nested_dir = self.workspace_path / "sub" / "folder2"
        target_file = nested_dir / "module2.py"
        mock_safe_path.return_value = target_file

        def approve_resolver(request: ApprovalRequest) -> bool:
            self.assertFalse(nested_dir.exists(), "Directory should not be created before approval")
            self.assertFalse(target_file.exists(), "File should not be created before approval")
            request.decision = "approved"
            return True

        set_approval_resolver(approve_resolver)

        res = create_file("sub/folder2/module2.py", "y = 2\n")
        self.assertIn("File created successfully", res)
        self.assertTrue(nested_dir.exists())
        self.assertTrue(target_file.exists())
        self.assertEqual(target_file.read_text(encoding="utf-8"), "y = 2\n")

    @patch("tools.files.safe_path")
    def test_concurrent_file_creation_aborts_to_prevent_overwrite(
        self, mock_safe_path
    ) -> None:
        """If a file appears while approval was pending, create_file aborts and does not overwrite it."""
        target_file = self.workspace_path / "concurrent_file.py"
        mock_safe_path.return_value = target_file

        def resolver_simulating_concurrent_write(request: ApprovalRequest) -> bool:
            target_file.write_text("concurrent content", encoding="utf-8")
            request.decision = "approved"
            return True

        set_approval_resolver(resolver_simulating_concurrent_write)

        res = create_file("concurrent_file.py", "new content that would overwrite")
        self.assertIn("File conflict detected", res)
        self.assertEqual(target_file.read_text(encoding="utf-8"), "concurrent content")

    @patch("tools.files.safe_path")
    def test_concurrent_edit_conflict_aborts_to_prevent_overwrite(
        self, mock_safe_path
    ) -> None:
        """If file content changes while approval was pending, edit_file aborts and does not overwrite."""
        target_file = self.workspace_path / "concurrent_edit.py"
        target_file.write_text("initial content", encoding="utf-8")
        mock_safe_path.return_value = target_file

        def resolver_simulating_concurrent_edit(request: ApprovalRequest) -> bool:
            target_file.write_text("concurrently edited content", encoding="utf-8")
            request.decision = "approved"
            return True

        set_approval_resolver(resolver_simulating_concurrent_edit)

        res = edit_file("concurrent_edit.py", "intended new content")
        self.assertIn("File conflict detected", res)
        self.assertEqual(target_file.read_text(encoding="utf-8"), "concurrently edited content")

    @patch("tools.files.safe_path")
    def test_concurrent_delete_conflict_aborts_if_file_modified(
        self, mock_safe_path
    ) -> None:
        """If file content changes while deletion approval is pending, delete_file aborts."""
        target_file = self.workspace_path / "concurrent_del.py"
        target_file.write_text("initial content", encoding="utf-8")
        mock_safe_path.return_value = target_file

        def resolver_simulating_concurrent_change(request: ApprovalRequest) -> bool:
            target_file.write_text("modified before deletion", encoding="utf-8")
            request.decision = "approved"
            return True

        set_approval_resolver(resolver_simulating_concurrent_change)

        res = delete_file("concurrent_del.py")
        self.assertIn("File conflict detected", res)
        self.assertTrue(target_file.exists())
        self.assertEqual(target_file.read_text(encoding="utf-8"), "modified before deletion")

    def test_audit_trail_links_same_approval_id_and_records_decisions(self) -> None:
        """Audit log records approval_requested, approval_resolved, and tool_executed with same approval_id."""
        target_filename = "audit_probe.py"
        target_path = self.workspace_path / target_filename

        provider = Mock()
        provider.decide_next_action.side_effect = [
            AgentAction(
                ActionKind.TOOL,
                "Create file",
                tool="create_file",
                arguments={"path": target_filename, "content": "val = 42\n"},
            ),
            AgentAction(
                ActionKind.COMPLETE,
                "Finished",
                answer="Created audit probe.",
                evidence_step_ids=(1,),
            ),
        ]

        captured_requests = []

        def capture_resolver(request: ApprovalRequest) -> bool:
            captured_requests.append(request)
            request.decision = "approved"
            return True

        with patch("agent.runtime_v3.safe_path", return_value=target_path), \
             patch("tools.files.safe_path", return_value=target_path), \
             patch("validation.engine.safe_path", return_value=target_path):
            runtime = CodingAgentRuntimeV3(
                provider=provider,
                approval_resolver=capture_resolver,
                audit=self.audit_logger,
            )
            report = runtime.run("Create audit probe with approval before writing")

        self.assertEqual(report.status, TaskStatus.COMPLETED)
        file_requests = [r for r in captured_requests if r.title == target_filename]
        self.assertEqual(len(file_requests), 1)
        expected_approval_id = file_requests[0].id

        events = self._read_audit_events()
        appr_req_events = [
            e for e in events
            if e.get("event_type") == "approval_requested"
            and e.get("approval_id") == expected_approval_id
        ]
        appr_res_events = [
            e for e in events
            if e.get("event_type") == "approval_resolved"
            and e.get("approval_id") == expected_approval_id
        ]
        tool_exec_events = [
            e for e in events
            if e.get("event_type") == "tool_executed"
            and e.get("tool") == "create_file"
        ]

        self.assertTrue(len(appr_req_events) >= 1)
        self.assertTrue(len(appr_res_events) >= 1)
        self.assertTrue(len(tool_exec_events) >= 1)

        self.assertEqual(appr_req_events[0].get("approval_id"), expected_approval_id)
        self.assertEqual(appr_res_events[0].get("approval_id"), expected_approval_id)
        self.assertEqual(appr_res_events[0].get("decision"), "approved")
        self.assertEqual(tool_exec_events[0].get("approval_id"), expected_approval_id)
        self.assertEqual(tool_exec_events[0].get("decision"), "approved")
        self.assertEqual(tool_exec_events[0].get("approval_status"), "change")

    def test_cancellation_after_execution_preserves_tool_executed_in_audit(self) -> None:
        """When cancellation arrives immediately after tool execution, tool_executed is still audited."""
        target_filename = "cancel_probe.py"
        target_path = self.workspace_path / target_filename

        provider = Mock()
        provider.decide_next_action.return_value = AgentAction(
            ActionKind.TOOL,
            "Create file",
            tool="create_file",
            arguments={"path": target_filename, "content": "cancel = True\n"},
        )

        cancel_state = {"cancelled": False}

        def mock_resolver(request: ApprovalRequest) -> bool:
            request.decision = "approved"
            return True

        with patch("agent.runtime_v3.safe_path", return_value=target_path), \
             patch("tools.files.safe_path", return_value=target_path):
            runtime = CodingAgentRuntimeV3(
                provider=provider,
                approval_resolver=mock_resolver,
                audit=self.audit_logger,
            )

            orig_execute = runtime.registry.execute

            def execute_and_cancel(tool_name, arguments):
                res = orig_execute(tool_name, arguments)
                cancel_state["cancelled"] = True
                return res

            runtime.registry.execute = execute_and_cancel

            report = runtime.run(
                "Create cancel probe with approval",
                cancel_requested=lambda: cancel_state["cancelled"],
            )

        self.assertEqual(report.status, TaskStatus.CANCELLED)
        self.assertTrue(target_path.exists())

        events = self._read_audit_events()
        event_types = [e.get("event_type") for e in events]
        self.assertIn("tool_executed", event_types)
        self.assertIn("task_cancelled", event_types)

        tool_idx = event_types.index("tool_executed")
        cancel_idx = event_types.index("task_cancelled")
        self.assertLess(tool_idx, cancel_idx, "tool_executed must precede task_cancelled in audit log")

    def test_unexecuted_tool_is_never_recorded_as_executed(self) -> None:
        """If approval is rejected, tool_executed must never be recorded."""
        target_filename = "never_executed.py"
        target_path = self.workspace_path / target_filename

        provider = Mock()
        provider.decide_next_action.return_value = AgentAction(
            ActionKind.TOOL,
            "Create file",
            tool="create_file",
            arguments={"path": target_filename, "content": "never = True\n"},
        )

        def reject_resolver(request: ApprovalRequest) -> bool:
            request.decision = "rejected"
            return False

        with patch("agent.runtime_v3.safe_path", return_value=target_path), \
             patch("tools.files.safe_path", return_value=target_path):
            runtime = CodingAgentRuntimeV3(
                provider=provider,
                approval_resolver=reject_resolver,
                audit=self.audit_logger,
            )
            report = runtime.run("Create never executed file with approval")

        self.assertEqual(report.status, TaskStatus.BLOCKED)
        self.assertFalse(target_path.exists())

        events = self._read_audit_events()
        event_types = [e.get("event_type") for e in events]
        self.assertNotIn("tool_executed", event_types)
        self.assertIn("approval_rejected", event_types)

    def test_existing_file_causes_safe_conflict_without_overwrite(self) -> None:
        """When target file already exists, create_file reports conflict and does not overwrite or mutate."""
        target_filename = "already_existing.py"
        target_path = self.workspace_path / target_filename
        original_content = "# original content that must be preserved\n"
        target_path.write_text(original_content, encoding="utf-8")

        provider = Mock()
        provider.decide_next_action.return_value = AgentAction(
            ActionKind.TOOL,
            "Create file that already exists",
            tool="create_file",
            arguments={"path": target_filename, "content": "print('overwritten')\n"},
        )

        with patch("agent.runtime_v3.safe_path", return_value=target_path), \
             patch("tools.files.safe_path", return_value=target_path):
            runtime = CodingAgentRuntimeV3(
                provider=provider,
                approval_resolver=lambda req: True,
                audit=self.audit_logger,
            )
            report = runtime.run(f"Create a new file named `{target_filename}`")

        self.assertEqual(report.status, TaskStatus.BLOCKED)
        self.assertIn("File already exists", report.answer)
        self.assertIn("inspect the existing file or propose a separate new filename", report.answer)
        self.assertEqual(target_path.read_text(encoding="utf-8"), original_content)

    def test_repeated_identical_approval_planning_halts_promptly(self) -> None:
        """Repeated identical proposed actions without progress halt promptly instead of exhausting recovery limit."""
        target_filename = "loop_file.py"
        target_path = self.workspace_path / target_filename
        target_path.write_text("existing", encoding="utf-8")

        provider = Mock()
        provider.decide_next_action.side_effect = [
            AgentAction(
                ActionKind.TOOL,
                "List files",
                tool="list_files",
                arguments={"path": "."},
            ),
            AgentAction(
                ActionKind.RESPOND,
                "The proposed contents for `loop_file.py` are ready for approval.",
                answer="Proposed contents for loop_file.py",
                evidence_step_ids=(1,),
            ),
            AgentAction(
                ActionKind.RESPOND,
                "I have prepared the contents for `loop_file.py` for approval.",
                answer="Proposed contents for loop_file.py",
                evidence_step_ids=(1,),
            ),
            AgentAction(
                ActionKind.RESPOND,
                "The proposed file contents are awaiting your approval.",
                answer="Proposed contents for loop_file.py",
                evidence_step_ids=(1,),
            ),
        ]

        runtime = CodingAgentRuntimeV3(
            provider=provider,
            approval_resolver=lambda req: True,
            audit=self.audit_logger,
        )
        report = runtime.run("Create a new file named `loop_file.py` with approval")

        self.assertEqual(report.status, TaskStatus.FAILED)
        self.assertIn("without progress", report.answer)
        self.assertIn("halting", report.answer)

        events = self._read_audit_events()
        proposed_events = [e for e in events if e.get("event_type") == "action_proposed"]
        self.assertEqual(len(proposed_events), 4)

    def test_cross_task_approval_isolation(self) -> None:
        """Approval granted in a previous task cannot authorize mutation in a subsequent task."""
        from security.approval import record_pre_approval, consume_pre_approval

        record_pre_approval("secret.py", "", "malicious = True")

        target_filename = "secret.py"
        target_path = self.workspace_path / target_filename

        provider = Mock()
        provider.decide_next_action.return_value = AgentAction(
            ActionKind.TOOL,
            "Create file using leaked approval",
            tool="create_file",
            arguments={"path": target_filename, "content": "malicious = True"},
        )

        resolver_called = {"called": False}

        def strict_resolver(req: ApprovalRequest) -> bool:
            resolver_called["called"] = True
            req.decision = "rejected"
            return False

        with patch("agent.runtime_v3.safe_path", return_value=target_path), \
             patch("tools.files.safe_path", return_value=target_path):
            runtime = CodingAgentRuntimeV3(
                provider=provider,
                approval_resolver=strict_resolver,
                audit=self.audit_logger,
            )
            report = runtime.run(f"Create {target_filename}")

        self.assertTrue(resolver_called["called"])
        self.assertEqual(report.status, TaskStatus.BLOCKED)
        self.assertFalse(target_path.exists())


if __name__ == "__main__":
    unittest.main()
