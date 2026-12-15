from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from agent.actions import ActionKind, AgentAction
from agent.context import ContextBuilder
from agent.contracts import ToolResult
from agent.requirement_parser import RequirementParser
from agent.runtime_v3 import CodingAgentRuntimeV3
from agent.task_state_v3 import TaskState, TaskStatus
from llm.ollama_provider import OllamaProvider
from security.approval import ApprovalRequest
from security.audit import AuditLogger


class PlannerListingRecoveryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.workspace_path = Path(self.temp_dir.name)
        self.audit = AuditLogger(self.workspace_path / "audit.jsonl")

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def safe_test_path(self, path: str) -> Path:
        requested = Path(path)
        resolved = (
            requested
            if requested.is_absolute()
            else self.workspace_path / requested
        ).resolve()
        try:
            resolved.relative_to(self.workspace_path.resolve())
        except ValueError as error:
            raise PermissionError("Path is outside the test workspace.") from error
        return resolved

    def test_creation_context_tells_planner_to_reuse_successful_listing(self) -> None:
        task = "Create module.py and test_module.py."
        state = TaskState(task=task)
        state.requirements = RequirementParser().parse(task)
        state.add_step(
            AgentAction(
                ActionKind.TOOL,
                "List workspace",
                tool="list_files",
                arguments={"path": "."},
            ),
            ToolResult(True, "[FILE] README.md"),
            TaskStatus.PROGRESS,
        )

        context = ContextBuilder().build(state, {}, [])

        self.assertIn("do not repeat the listing", context.guidance)
        self.assertIn("'module.py'", context.guidance)
        self.assertIn("'test_module.py'", context.guidance)
        self.assertIn("[FILE] README.md", context.evidence[0]["summary"])

    def test_existing_creation_target_stops_before_approval(self) -> None:
        existing_name = "existing_smoke.py"
        missing_name = "new_smoke_test.py"
        existing_file = self.workspace_path / existing_name
        existing_file.write_text("original = True\n", encoding="utf-8")

        provider = Mock()
        provider.decide_next_action.return_value = AgentAction(
            ActionKind.TOOL,
            "List the workspace before creating files",
            tool="list_files",
            arguments={"path": "."},
        )
        approval_resolver = Mock(return_value=True)
        runtime = CodingAgentRuntimeV3(
            provider=provider,
            approval_resolver=approval_resolver,
            audit=self.audit,
        )

        with patch(
            "agent.runtime_v3.safe_path",
            side_effect=self.safe_test_path,
        ), patch("tools.files.safe_path", side_effect=self.safe_test_path):
            report = runtime.run(f"Create {existing_name} and {missing_name}.")

        self.assertEqual(report.status, TaskStatus.BLOCKED)
        self.assertIn(existing_name, report.answer)
        self.assertNotIn(missing_name, report.answer)
        self.assertIn("No files were created", report.answer)
        self.assertEqual(provider.decide_next_action.call_count, 1)
        approval_resolver.assert_not_called()
        self.assertEqual(existing_file.read_text(encoding="utf-8"), "original = True\n")
        self.assertFalse((self.workspace_path / missing_name).exists())

    def test_duplicate_listing_reuses_result_then_approves_both_files_and_runs_tests(self) -> None:
        module_name = "smoke_module.py"
        test_name = "test_smoke_module.py"
        module_content = "def add(a, b):\n    return a + b\n"
        test_content = (
            "import unittest\n"
            "from smoke_module import add\n\n"
            "class AddTests(unittest.TestCase):\n"
            "    def test_add(self):\n"
            "        self.assertEqual(add(2, 3), 5)\n"
        )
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
                "Repeat the prior listing",
                tool="list_files",
                arguments={"path": "."},
            ),
            AgentAction(
                ActionKind.TOOL,
                "Create module",
                tool="create_file",
                arguments={"path": module_name, "content": module_content},
            ),
            AgentAction(
                ActionKind.TOOL,
                "Create its tests",
                tool="create_file",
                arguments={"path": test_name, "content": test_content},
            ),
            AgentAction(
                ActionKind.COMPLETE,
                "Finish after creating both files",
                answer="Created both requested files.",
                evidence_step_ids=(3, 4),
            ),
        ]
        approvals: list[str] = []

        def approve_after_check(request: ApprovalRequest) -> bool:
            target = self.safe_test_path(request.title)
            self.assertFalse(target.exists(), f"{request.title} existed before approval.")
            if not approvals:
                self.assertFalse((self.workspace_path / module_name).exists())
                self.assertFalse((self.workspace_path / test_name).exists())
            approvals.append(request.title)
            return True

        validator = Mock()
        validator.plan.return_value = Mock(checks=[])
        validation_report = Mock(passed=True)
        validation_report.results = []
        validator.execute.return_value = validation_report
        runtime = CodingAgentRuntimeV3(
            provider=provider,
            validator=validator,
            approval_resolver=approve_after_check,
            audit=self.audit,
        )

        with patch(
            "agent.runtime_v3.safe_path",
            side_effect=self.safe_test_path,
        ), patch("tools.files.safe_path", side_effect=self.safe_test_path):
            report = runtime.run(f"Create {module_name} and {test_name}.")

        self.assertEqual(report.status, TaskStatus.COMPLETED)
        self.assertEqual(set(approvals), {module_name, test_name})
        self.assertEqual(
            sum(
                step.succeeded and step.action.tool == "list_files"
                for step in report.state.steps
            ),
            1,
        )
        self.assertEqual(runtime.recovery.attempts_used, 0)
        self.assertEqual(
            (self.workspace_path / module_name).read_text(encoding="utf-8"),
            module_content,
        )
        self.assertEqual(
            (self.workspace_path / test_name).read_text(encoding="utf-8"),
            test_content,
        )

        test_result = subprocess.run(
            [sys.executable, "-m", "unittest", "-v", "test_smoke_module"],
            cwd=self.workspace_path,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(test_result.returncode, 0, test_result.stdout + test_result.stderr)
        self.assertIn("Ran 1 test", test_result.stderr)

    def test_out_of_workspace_model_paths_are_rejected_before_tool_execution(self) -> None:
        payload = {
            "kind": "tool",
            "tool": "list_files",
            "arguments": {"path": "..\\outside"},
        }

        with self.assertRaisesRegex(ValueError, "outside the configured workspace"):
            OllamaProvider._normalize_action_payload(payload, {})

    def test_out_of_workspace_task_target_cannot_become_automatic_read(self) -> None:
        target = r"D:\outside\outside.py"
        context = {
            "task": f"Create {target}.",
            "pending_requirements": [f"{target} exists"],
            "validation_required": True,
        }
        payload = {
            "kind": "respond",
            "answer": "The file is ready.",
            "evidence_step_ids": [],
        }

        with self.assertRaisesRegex(ValueError, "target is outside the configured workspace"):
            OllamaProvider._normalize_action_payload(payload, context)

    def test_repeated_duplicate_listing_stops_with_useful_explanation(self) -> None:
        provider = Mock()
        provider.decide_next_action.side_effect = [
            AgentAction(
                ActionKind.TOOL,
                "List workspace",
                tool="list_files",
                arguments={"path": "."},
            ),
            AgentAction(
                ActionKind.TOOL,
                "List workspace again",
                tool="list_files",
                arguments={"path": "."},
            ),
            AgentAction(
                ActionKind.TOOL,
                "List workspace yet again",
                tool="list_files",
                arguments={"path": "."},
            ),
        ]
        runtime = CodingAgentRuntimeV3(
            provider=provider,
            audit=self.audit,
        )

        with patch(
            "agent.runtime_v3.safe_path",
            side_effect=self.safe_test_path,
        ), patch("tools.files.safe_path", side_effect=self.safe_test_path):
            report = runtime.run(
                "Create missing_module.py and test_missing_module.py."
            )

        self.assertEqual(report.status, TaskStatus.FAILED)
        self.assertIn("existing successful result must be reused", report.answer)
        self.assertNotIn("Recovery limit (6) exhausted", report.answer)
        self.assertEqual(runtime.recovery.attempts_used, 0)


if __name__ == "__main__":
    unittest.main()
