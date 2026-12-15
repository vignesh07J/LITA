"""Golden regression tests for edit reliability, invariant gating, and safe inventory routing.

Verifies against the exact failing prompt:
"Edit the existing file `lita_approval_final_probe.py` in my authorized workspace.
Add a function named `subtract(a, b)` that returns `a - b`, and add a unit test
verifying that `subtract(5, 3) == 2`. Preserve the existing function and test.
First inspect the file and show me the exact proposed diff. Wait for my explicit
approval before modifying anything."

Proves:
1. The inventory shortcut is not selected for this prompt.
2. The planner is invoked.
3. list_files alone cannot complete the task.
4. The requested edit remains pending until verified on disk.
5. Approval is required before mutation; rejection blocks completion.
6. Real inventory requests (e.g. "List the files in my workspace") still work.
7. Variations of the prompt with "inspect" or "workspace" cannot bypass the gate.
"""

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
from agent.task_state_v3 import TaskState, TaskStatus
from project.discovery import ProjectDiscovery
from security.approval import ApprovalRequest
from security.audit import AuditLogger


GOLDEN_PROMPT = (
    "Edit the existing file `lita_approval_final_probe.py` in my authorized workspace. "
    "Add a function named `subtract(a, b)` that returns `a - b`, and add a unit test "
    "verifying that `subtract(5, 3) == 2`. Preserve the existing function and test. "
    "First inspect the file and show me the exact proposed diff. Wait for my explicit "
    "approval before modifying anything."
)


class GoldenEditReliabilityTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.mkdtemp()
        self.workspace_path = Path(self.temp_dir)
        self.audit_log_path = self.workspace_path / "golden_audit.jsonl"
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

    def _read_audit_events(self) -> list[dict]:
        if not self.audit_log_path.exists():
            return []
        events: list[dict] = []
        with open(self.audit_log_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    events.append(json.loads(line))
        return events

    def _init_runtime_state(self, runtime: CodingAgentRuntimeV3, prompt: str) -> TaskState:
        state = TaskState(task=prompt)
        state.requirements = runtime.requirement_parser.parse(prompt)
        decision = runtime.capability_router.classify(prompt)
        runtime.current_capability = decision.capability
        runtime.task_capability = decision.capability
        return state

    def test_inventory_shortcut_not_selected_for_golden_prompt(self) -> None:
        """The inventory shortcut must never be selected for the golden prompt."""
        runtime = CodingAgentRuntimeV3(audit=self.audit_logger)
        state = self._init_runtime_state(runtime, GOLDEN_PROMPT)

        self.assertIn("lita_approval_final_probe.py is modified", state.pending_requirements())
        self.assertFalse(runtime._is_safe_file_inventory_task(state))
        self.assertFalse(runtime._is_file_inventory_task(GOLDEN_PROMPT))

    def test_planner_is_invoked_and_list_files_alone_cannot_complete(self) -> None:
        """The planner must be invoked, and list_files alone cannot complete the task."""
        provider = Mock()
        provider.decide_next_action.side_effect = [
            AgentAction(
                ActionKind.TOOL,
                "List files in workspace",
                tool="list_files",
                arguments={"path": "."},
            ),
            AgentAction(
                ActionKind.COMPLETE,
                "Claiming completion after listing files",
                answer="Verified: lita_approval_final_probe.py exists.",
                evidence_step_ids=(1,),
            ),
            AgentAction(
                ActionKind.RESPOND,
                "Halt after rejection",
                answer="Cannot complete without modifying the file.",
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
            report = runtime.run(GOLDEN_PROMPT)

        self.assertGreaterEqual(provider.decide_next_action.call_count, 2)
        self.assertNotEqual(report.status, TaskStatus.COMPLETED)
        self.assertEqual(self.probe_path.read_text(encoding="utf-8"), self.initial_probe_content)

    def test_requested_edit_remains_pending_until_verified_on_disk(self) -> None:
        """The edit requirement must remain pending until the change is verified on disk."""
        runtime = CodingAgentRuntimeV3(audit=self.audit_logger)
        state = self._init_runtime_state(runtime, GOLDEN_PROMPT)

        req_name = "lita_approval_final_probe.py is modified"
        self.assertIn(req_name, state.pending_requirements())

        runtime._sync_outcome_requirements(state)
        self.assertIn(req_name, state.pending_requirements())

        state.add_step(
            AgentAction(ActionKind.TOOL, "list", tool="list_files", arguments={"path": "."}),
            ToolResult(True, "lita_approval_final_probe.py"),
            TaskStatus.PROGRESS,
        )
        runtime._sync_outcome_requirements(state)
        self.assertIn(req_name, state.pending_requirements())

        complete_action = AgentAction(
            ActionKind.COMPLETE,
            "Premature",
            answer="Done",
            evidence_step_ids=(state.steps[-1].id,),
        )
        report = runtime._accept_final(state, complete_action, TaskStatus.COMPLETED)
        self.assertEqual(report.status, TaskStatus.NO_PROGRESS)
        self.assertIn("unmet requirements", report.answer)

        self.probe_path.write_text(self.fixed_probe_content, encoding="utf-8")
        state.mark_changed([self.probe_filename])
        with patch("agent.runtime_v3.safe_path", side_effect=lambda p: self.workspace_path / p):
            runtime._sync_outcome_requirements(state)

        self.assertNotIn(req_name, state.pending_requirements())

    def test_approval_required_before_mutation_and_rejection_blocks_completion(self) -> None:
        """Approval is required before mutation; rejection blocks completion."""
        provider = Mock()
        provider.decide_next_action.side_effect = [
            AgentAction(
                ActionKind.TOOL,
                "Inspect file before edit",
                tool="read_file",
                arguments={"path": self.probe_filename},
            ),
            AgentAction(
                ActionKind.TOOL,
                "Propose adding subtract function and test",
                tool="edit_file",
                arguments={
                    "path": self.probe_filename,
                    "new_content": self.fixed_probe_content,
                },
            ),
            AgentAction(
                ActionKind.COMPLETE,
                "Try complete anyway",
                answer="Done anyway",
                evidence_step_ids=(1,),
            ),
        ]

        approval_requested: list[ApprovalRequest] = []

        def rejecting_resolver(req: ApprovalRequest) -> bool:
            approval_requested.append(req)
            return False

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
                approval_resolver=rejecting_resolver,
                audit=self.audit_logger,
            )
            report = runtime.run(GOLDEN_PROMPT)

        self.assertEqual(len(approval_requested), 1)
        self.assertEqual(approval_requested[0].title, self.probe_filename)
        self.assertEqual(approval_requested[0].kind, "file_change")
        self.assertEqual(report.status, TaskStatus.BLOCKED)
        self.assertEqual(self.probe_path.read_text(encoding="utf-8"), self.initial_probe_content)

        events = self._read_audit_events()
        types = [e["event_type"] for e in events]
        self.assertIn("approval_requested", types)
        self.assertIn("approval_resolved", types)
        self.assertNotIn("task_completed", types)

    def test_real_inventory_request_still_works(self) -> None:
        """Genuine read-only inventory requests still use the inventory path and complete."""
        read_only_prompts = [
            "List the files in my workspace",
            "Show all the files in this project repository",
            "List all files in my workspace",
            "Show the files in my workspace",
        ]

        for prompt in read_only_prompts:
            runtime = CodingAgentRuntimeV3(audit=self.audit_logger)
            state = self._init_runtime_state(runtime, prompt)
            self.assertTrue(
                runtime._is_safe_file_inventory_task(state),
                f"Expected '{prompt}' to qualify as safe inventory task",
            )
            self.assertTrue(
                runtime._is_file_inventory_task(prompt),
                f"Expected '{prompt}' to be recognized as inventory task",
            )

            with (
                patch("agent.runtime_v3.safe_path", side_effect=lambda p: self.workspace_path / p),
                patch("tools.files.safe_path", side_effect=lambda p: self.workspace_path / p),
                patch("validation.engine.safe_path", side_effect=lambda p: self.workspace_path / p),
                patch("security.permissions.safe_path", side_effect=lambda p: self.workspace_path / p),
                patch("security.permissions.WORKSPACE", self.workspace_path),
                patch("tools.safe_terminal.WORKSPACE", self.workspace_path),
            ):
                report = runtime.run(prompt)
                self.assertEqual(
                    report.status,
                    TaskStatus.COMPLETED,
                    f"Expected '{prompt}' to complete successfully",
                )
                self.assertIn(self.probe_filename, report.answer)

    def test_variations_with_inspect_and_workspace_cannot_bypass_gate(self) -> None:
        """Variations of the prompt with 'inspect' or 'workspace' cannot bypass the gate."""
        variations = [
            "Inspect the workspace and edit the existing file `lita_approval_final_probe.py`",
            "Inspect files in workspace and update `lita_approval_final_probe.py`",
            "List files in workspace, then modify `lita_approval_final_probe.py` to add subtract",
            "First inspect workspace files, then patch `lita_approval_final_probe.py`",
            "Inspect workspace directory and fix `lita_approval_final_probe.py`",
        ]

        for prompt in variations:
            runtime = CodingAgentRuntimeV3(audit=self.audit_logger)
            state = self._init_runtime_state(runtime, prompt)
            self.assertFalse(
                runtime._is_safe_file_inventory_task(state),
                f"Prompt variation unexpectedly routed to inventory: {prompt}",
            )
            self.assertFalse(
                runtime._is_file_inventory_task(prompt),
                f"Prompt variation classified as inventory: {prompt}",
            )

            action = AgentAction(
                ActionKind.COMPLETE,
                "Premature shortcut attempt",
                answer="Done listing",
                evidence_step_ids=(),
            )
            report = runtime._accept_final(state, action, TaskStatus.COMPLETED)
            self.assertNotEqual(
                report.status,
                TaskStatus.COMPLETED,
                f"Completion gate bypassed for prompt variation: {prompt}",
            )
            self.assertIn("unmet requirements", report.answer)

    def test_full_golden_flow_successful_edit_and_validation(self) -> None:
        """End-to-end flow: read -> edit (approved) -> validate -> complete."""
        provider = Mock()
        provider.decide_next_action.side_effect = [
            AgentAction(
                ActionKind.TOOL,
                "Inspect file",
                tool="read_file",
                arguments={"path": self.probe_filename},
            ),
            AgentAction(
                ActionKind.TOOL,
                "Add subtract and test",
                tool="edit_file",
                arguments={
                    "path": self.probe_filename,
                    "new_content": self.fixed_probe_content,
                },
            ),
            AgentAction(
                ActionKind.COMPLETE,
                "Task completed with verified changes",
                answer="Successfully edited lita_approval_final_probe.py and verified tests.",
                evidence_step_ids=(2,),
            ),
        ]

        approvals: list[ApprovalRequest] = []

        def approving_resolver(req: ApprovalRequest) -> bool:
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
                approval_resolver=approving_resolver,
                audit=self.audit_logger,
            )
            report = runtime.run(GOLDEN_PROMPT)

        self.assertEqual(report.status, TaskStatus.COMPLETED)
        self.assertGreaterEqual(len(approvals), 1)

        saved_content = self.probe_path.read_text(encoding="utf-8")
        self.assertIn("def subtract(a, b):", saved_content)
        self.assertIn("def test_subtract(self):", saved_content)

        events = self._read_audit_events()
        types = [e["event_type"] for e in events]
        req_idx = types.index("approval_requested")
        res_idx = types.index("approval_resolved")
        exec_idx = [i for i, t in enumerate(types) if t == "tool_executed"][-1]
        comp_idx = types.index("task_completed")

        self.assertLess(req_idx, res_idx)
        self.assertLess(res_idx, exec_idx)
        self.assertLess(exec_idx, comp_idx)


if __name__ == "__main__":
    unittest.main()
