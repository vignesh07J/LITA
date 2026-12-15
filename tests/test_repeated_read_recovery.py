from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from agent.actions import ActionKind, AgentAction
from agent.context import ContextBuilder, PlannerContext
from agent.contracts import ToolResult
from agent.registry import build_default_registry
from agent.runtime_v3 import CodingAgentRuntimeV3
from agent.task_state_v3 import TaskState, TaskStatus
from llm.ollama_provider import OllamaProvider
from security.approval import ApprovalRequest
from security.audit import AuditLogger
from security.permissions import WORKSPACE


class RepeatedReadRecoveryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.mkdtemp()
        self.workspace_path = Path(self.temp_dir)
        self.audit_log_path = self.workspace_path / "test_audit.jsonl"
        self.audit_logger = AuditLogger(self.audit_log_path)

    def tearDown(self) -> None:
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_context_builder_supplies_inspected_files_and_file_content(self) -> None:
        """ContextBuilder must extract inspected file contents and supply them in context and evidence."""
        state = TaskState(task="Fix lita_final_approval_test.py")
        content = (
            "def add(a, b):\n"
            "    return a + b\n\n"
            "class TestAddFunction(unittest.TestCase):\n"
            "    def test_add(self):\n"
            "        self.assertEqual(add(2, 3), 5)\n"
        )
        read_action = AgentAction(
            ActionKind.TOOL,
            "Read file",
            tool="read_file",
            arguments={"path": "lita_final_approval_test.py"},
        )
        tool_result = ToolResult(True, content)
        state.add_step(read_action, tool_result, TaskStatus.PROGRESS)

        builder = ContextBuilder()
        ctx = builder.build(state, {}, [])

        self.assertIn("lita_final_approval_test.py", ctx.inspected_files)
        self.assertEqual(ctx.inspected_files["lita_final_approval_test.py"], content)
        self.assertEqual(len(ctx.evidence), 1)
        self.assertEqual(ctx.evidence[0]["file_content"], content)
        self.assertIsNotNone(ctx.guidance)
        self.assertIn("Files already inspected", ctx.guidance)
        self.assertIn("lita_final_approval_test.py", ctx.guidance)

    def test_context_builder_supplies_duplicate_blocked_guidance(self) -> None:
        """When a step was blocked as duplicate, ContextBuilder provides clear guidance to use existing results."""
        state = TaskState(task="Fix lita_final_approval_test.py")
        content = "def add(a, b): return a + b\n"
        read_action = AgentAction(
            ActionKind.TOOL,
            "Read file",
            tool="read_file",
            arguments={"path": "lita_final_approval_test.py"},
        )
        state.add_step(read_action, ToolResult(True, content), TaskStatus.PROGRESS)

        blocked_action = AgentAction(
            ActionKind.TOOL,
            "Read file again",
            tool="read_file",
            arguments={"path": "lita_final_approval_test.py"},
        )
        blocked_msg = "Duplicate action blocked: read_file with these exact arguments already succeeded at step 1"
        state.add_step(
            blocked_action,
            ToolResult(False, blocked_msg, error_code="duplicate_action_blocked"),
            TaskStatus.REPEATED_ACTION,
            synthetic=True,
        )

        builder = ContextBuilder()
        ctx = builder.build(state, {}, [])

        self.assertIsNotNone(ctx.guidance)
        self.assertIn("Action blocked", ctx.guidance)
        self.assertIn("Do not repeat the same tool call", ctx.guidance)

    def test_provider_matches_absolute_read_to_inspected_relative_path(self) -> None:
        filename = "lita_workflow_probe.py"
        absolute_path = str(WORKSPACE / filename)
        content = "def multiply(a, b):\n    return a * b\n"
        context = {
            "task": f"Do not modify or create any files. Inspect {absolute_path}.",
            "validation_required": False,
            "inspected_files": {filename: content},
            "recent_evidence": [
                {
                    "step_id": 1,
                    "tool": "read_file",
                    "arguments": {"path": filename},
                    "summary": content,
                    "file_content": content,
                    "success": True,
                }
            ],
        }
        payload = {
            "kind": "tool",
            "tool": "read_file",
            "arguments": {"path": absolute_path},
            "reason": "Read the requested file.",
        }

        normalized = OllamaProvider._normalize_action_payload(payload, context)

        self.assertEqual(normalized["kind"], "respond")
        self.assertIn(content, normalized["answer"])

    def test_provider_does_not_force_reread_after_failed_read_attempt(self) -> None:
        filename = "lita_workflow_probe.py"
        content = "Modify lita_workflow_probe.py."
        context = {
            "task": content,
            "validation_required": False,
            "pending_requirements": [f"{filename} is modified"],
            "recent_evidence": [
                {
                    "step_id": 1,
                    "tool": "read_file",
                    "arguments": {"path": filename},
                    "summary": "The requested file does not exist.",
                    "success": False,
                    "status": "failed",
                }
            ],
        }
        payload = {
            "kind": "respond",
            "reason": "Report the result.",
            "answer": "The file could not be read.",
            "evidence_step_ids": [],
        }

        normalized = OllamaProvider._normalize_action_payload(payload, context)

        self.assertNotEqual(normalized.get("tool"), "read_file")

    def test_ollama_provider_normalizes_duplicate_read_to_edit_file_for_missing_import(self) -> None:
        """Proposing read_file on an already inspected file missing import unittest is converted to edit_file."""
        raw_code = (
            "def add(a, b):\n"
            "    return a + b\n\n"
            "class TestAddFunction(unittest.TestCase):\n"
            "    def test_add(self):\n"
            "        self.assertEqual(add(2, 3), 5)\n"
        )
        context = {
            "task": "Fix the existing file `lita_final_approval_test.py`. Identify missing import and add import unittest.",
            "validation_required": True,
            "inspected_files": {
                "lita_final_approval_test.py": raw_code,
            },
            "recent_evidence": [
                {
                    "step_id": 1,
                    "tool": "read_file",
                    "arguments": {"path": "lita_final_approval_test.py"},
                    "summary": raw_code,
                    "file_content": raw_code,
                    "success": True,
                    "status": "progress",
                }
            ],
        }
        duplicate_payload = {
            "kind": "tool",
            "tool": "read_file",
            "arguments": {"path": "lita_final_approval_test.py"},
            "reason": "Inspect the existing file to identify the missing import.",
        }

        normalized = OllamaProvider._normalize_action_payload(duplicate_payload, context)

        self.assertEqual(normalized["kind"], "tool")
        self.assertEqual(normalized["tool"], "edit_file")
        self.assertEqual(normalized["arguments"]["path"], "lita_final_approval_test.py")
        self.assertTrue(normalized["arguments"]["new_content"].startswith("import unittest\n"))
        self.assertIn("def add(a, b):", normalized["arguments"]["new_content"])

    def test_ollama_provider_normalizes_duplicate_read_to_respond_for_readonly_task(self) -> None:
        """Proposing read_file on an already inspected file in a read-only task transitions to respond."""
        raw_code = "print('hello world')\n"
        context = {
            "task": "Inspect hello.py and report findings.",
            "validation_required": False,
            "inspected_files": {
                "hello.py": raw_code,
            },
            "recent_evidence": [
                {
                    "step_id": 1,
                    "tool": "read_file",
                    "arguments": {"path": "hello.py"},
                    "summary": raw_code,
                    "file_content": raw_code,
                    "success": True,
                    "status": "progress",
                }
            ],
        }
        duplicate_payload = {
            "kind": "tool",
            "tool": "read_file",
            "arguments": {"path": "hello.py"},
            "reason": "Read hello.py again.",
        }

        normalized = OllamaProvider._normalize_action_payload(duplicate_payload, context)

        self.assertEqual(normalized["kind"], "respond")
        self.assertIn("hello.py", normalized["answer"])

    def test_runtime_recovers_from_read_to_edit_with_pre_mutation_approval(self) -> None:
        """Runtime enforces approval before edit_file, applies the fix, and completes successfully."""
        target_filename = "lita_test_edit.py"
        target_path = self.workspace_path / target_filename
        original_content = (
            "def add(a, b):\n"
            "    return a + b\n\n"
            "class TestAddFunction(unittest.TestCase):\n"
            "    def test_add(self):\n"
            "        self.assertEqual(add(2, 3), 5)\n"
        )
        target_path.write_text(original_content, encoding="utf-8")

        fixed_content = "import unittest\n\n" + original_content

        provider = Mock()
        actions = [
            AgentAction(
                ActionKind.TOOL,
                "Read file to inspect",
                tool="read_file",
                arguments={"path": target_filename},
            ),
            AgentAction(
                ActionKind.TOOL,
                "Add import unittest",
                tool="edit_file",
                arguments={"path": target_filename, "new_content": fixed_content},
            ),
            AgentAction(
                ActionKind.COMPLETE,
                "Complete task",
                answer="Added import unittest and verified.",
                evidence_step_ids=(1, 2),
            ),
        ]
        provider.decide_next_action.side_effect = actions

        approval_checked = {"called": False}

        def resolver(request: ApprovalRequest) -> bool:
            approval_checked["called"] = True
            self.assertEqual(target_path.read_text(encoding="utf-8"), original_content)
            self.assertIn("import unittest", request.new_content)
            return True

        mock_validator = Mock()
        mock_report = Mock()
        mock_report.passed = True
        mock_report.results = []
        mock_validator.plan.return_value = Mock(checks=[])
        mock_validator.execute.return_value = mock_report

        with (
            patch("agent.runtime_v3.safe_path", return_value=target_path),
            patch("tools.files.safe_path", return_value=target_path),
        ):
            runtime = CodingAgentRuntimeV3(
                provider=provider,
                validator=mock_validator,
                approval_resolver=resolver,
                audit=self.audit_logger,
            )
            report = runtime.run(f"Fix the existing file {target_filename}")

        self.assertEqual(report.status, TaskStatus.COMPLETED)
        self.assertTrue(approval_checked["called"])
        self.assertEqual(target_path.read_text(encoding="utf-8"), fixed_content)

    def test_duplicate_action_protection_is_preserved(self) -> None:
        """Duplicate action protection is fully preserved in runtime_v3 and blocks duplicate tool calls."""
        provider = Mock()
        actions = [
            AgentAction(
                ActionKind.TOOL,
                "List files step 1",
                tool="list_files",
                arguments={"path": "."},
            ),
            AgentAction(
                ActionKind.TOOL,
                "List files step 2 identical",
                tool="list_files",
                arguments={"path": "."},
            ),
        ]
        provider.decide_next_action.side_effect = actions

        runtime = CodingAgentRuntimeV3(
            provider=provider,
            audit=self.audit_logger,
        )

        with patch("tools.files.safe_path", return_value=self.workspace_path):
            report = runtime.run("Inspect workspace")

        events = []
        if self.audit_log_path.exists():
            for line in self.audit_log_path.read_text().splitlines():
                if line.strip():
                    events.append(json.loads(line))
        event_types = [e.get("event_type") for e in events]
        self.assertIn("duplicate_action_blocked", event_types)

    def test_ollama_provider_normalizes_kind_as_tool_name(self) -> None:
        """When a model outputs kind as the tool name, it is normalized to kind='tool' and tool=kind."""
        payload = {
            "kind": "edit_file",
            "reason": "Add import unittest",
            "arguments": {"path": "test.py", "new_content": "import unittest\n"},
        }
        normalized = OllamaProvider._normalize_action_payload(payload, {})
        self.assertEqual(normalized["kind"], "tool")
        self.assertEqual(normalized["tool"], "edit_file")
        self.assertEqual(normalized["arguments"]["path"], "test.py")

    def test_runtime_blocks_duplicate_read_and_proceeds_when_next_action_is_edit(self) -> None:
        """When an action is blocked as duplicate, runtime allows recovery if the next action is meaningfully different."""
        target_filename = "test_blocked_then_edit.py"
        target_path = self.workspace_path / target_filename
        target_path.write_text("x = 1\n", encoding="utf-8")

        provider = Mock()
        actions = [
            AgentAction(
                ActionKind.TOOL,
                "Read file first time",
                tool="read_file",
                arguments={"path": target_filename},
            ),
            AgentAction(
                ActionKind.TOOL,
                "Read file duplicate",
                tool="read_file",
                arguments={"path": target_filename},
            ),
            AgentAction(
                ActionKind.TOOL,
                "Edit file after blocked read",
                tool="edit_file",
                arguments={"path": target_filename, "new_content": "import unittest\nx = 1\n"},
            ),
            AgentAction(
                ActionKind.COMPLETE,
                "Complete",
                answer="Completed successfully.",
                evidence_step_ids=(1, 3),
            ),
        ]
        provider.decide_next_action.side_effect = actions

        def approve_all(req: ApprovalRequest) -> bool:
            return True

        mock_validator = Mock()
        mock_report = Mock()
        mock_report.passed = True
        mock_report.results = []
        mock_validator.plan.return_value = Mock(checks=[])
        mock_validator.execute.return_value = mock_report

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
            report = runtime.run(f"Fix {target_filename}")

        self.assertEqual(report.status, TaskStatus.COMPLETED)
        self.assertEqual(target_path.read_text(encoding="utf-8"), "import unittest\nx = 1\n")

        events = []
        if self.audit_log_path.exists():
            for line in self.audit_log_path.read_text().splitlines():
                if line.strip():
                    events.append(json.loads(line))
        event_types = [e.get("event_type") for e in events]
        self.assertIn("duplicate_action_blocked", event_types)
        self.assertIn("tool_executed", event_types)
        self.assertIn("task_completed", event_types)


if __name__ == "__main__":
    unittest.main()
