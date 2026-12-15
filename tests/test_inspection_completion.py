from __future__ import annotations

import json
import tempfile
import unittest
import uuid
from collections.abc import Callable
from pathlib import Path
from unittest.mock import Mock, patch

from agent.actions import ActionKind, AgentAction
from agent.capabilities import Capability
from agent.capability_router import CapabilityRouter
from agent.contracts import ApprovalScope, RiskLevel, ToolDefinition
from agent.registry import ArgumentSpec, ToolRegistry, build_default_registry
from agent.requirements import ReqKind, RequirementSet
from agent.runtime_v3 import CodingAgentRuntimeV3
from agent.task_state_v3 import TaskStatus
from project.code_index import CodeIndex
from project.discovery import ProjectDiscovery, ProjectProfile
from security.permissions import WORKSPACE


INSPECTION_TASK = (
    "Inspect the existing calculator.py and its associated tests.\n\n"
    "Check addition, subtraction, multiplication and division, including edge cases.\n\n"
    "Identify actual bugs, if any. Explain missing test coverage separately from actual bugs.\n\n"
    "Do not create, edit or delete any files. Do not run modification tools.\n\n"
    "Return a complete inspection report with evidence and recommendations. Complete the task without modifying anything."
)

INSPECTION_REPORT = (
    "### Files Inspected\n"
    "- calculator.py\n"
    "- No associated calculator test file was discovered.\n\n"
    "### Behaviors Examined\n"
    "- add, subtract, multiply, and divide, including division by zero.\n\n"
    "### Confirmed Bugs\n"
    "- No arithmetic bug was confirmed in the four functions.\n\n"
    "### Potential Risks\n"
    "- The functions accept non-finite floating-point values without special handling.\n\n"
    "### Missing Test Coverage\n"
    "- No dedicated calculator test file was found; edge-case coverage is therefore unverified.\n\n"
    "### Recommendations\n"
    "- Add tests for each operation, zero division, negative values, and non-finite inputs."
)


class ScriptedProvider:
    def __init__(self, actions: list[AgentAction]) -> None:
        self.actions = list(actions)
        self.contexts = []

    def decide_next_action(self, context):
        self.contexts.append(context)
        return self.actions.pop(0)


def registry_with(
    *tools: tuple[str, Callable[..., str], tuple[str, ...]],
) -> ToolRegistry:
    registry = ToolRegistry()
    for name, handler, arguments in tools:
        registry.register(
            ToolDefinition(
                name,
                name,
                RiskLevel.READ_ONLY,
                ApprovalScope.NONE,
                False,
                arguments,
            ),
            handler,
            arguments=tuple(ArgumentSpec(argument) for argument in arguments),
        )
    return registry


class InspectionCompletionTests(unittest.TestCase):
    def _runtime_for_exact_inspection(self, provider):
        discovery = Mock()
        discovery.discover.return_value = ProjectProfile(
            root=WORKSPACE,
            relevant_files=["calculator.py"],
        )
        runtime = CodingAgentRuntimeV3(
            provider=provider,
            registry=registry_with(
                (
                    "list_files",
                    lambda path: "[FILE] calculator.py",
                    ("path",),
                ),
                (
                    "read_file",
                    lambda path: (
                        "def add(a, b): return a + b\n"
                        "def subtract(a, b): return a - b\n"
                        "def multiply(a, b): return a * b\n"
                        "def divide(a, b): return a / b\n"
                    ),
                    ("path",),
                ),
            ),
            discovery=discovery,
            audit=Mock(),
        )
        return runtime

    def test_live_shaped_completion_requires_report_and_recovers_boundedly(self):
        provider = ScriptedProvider(
            [
                AgentAction(
                    ActionKind.TOOL,
                    "List calculator files",
                    tool="list_files",
                    arguments={"path": "."},
                ),
                AgentAction(
                    ActionKind.TOOL,
                    "Read calculator source",
                    tool="read_file",
                    arguments={"path": "calculator.py"},
                ),
                AgentAction(
                    ActionKind.COMPLETE,
                    "Inspection completed",
                    answer="Verified: calculator.py exists.",
                    evidence_step_ids=(1, 2),
                ),
                AgentAction(
                    ActionKind.COMPLETE,
                    "Provide the requested analysis",
                    answer=INSPECTION_REPORT.replace(
                        "No dedicated calculator test file was found; edge-case coverage is therefore unverified.",
                        "Edge-case coverage is unverified.",
                    ),
                    evidence_step_ids=(1, 2),
                ),
                AgentAction(
                    ActionKind.COMPLETE,
                    "Report the missing associated test file",
                    answer=INSPECTION_REPORT,
                    evidence_step_ids=(1, 2),
                ),
            ]
        )
        runtime = self._runtime_for_exact_inspection(provider)
        events = []

        with (
            patch.object(runtime, "_workspace_file_exists", side_effect=lambda path: path == "calculator.py"),
            patch.object(runtime.requirement_parser, "parse", return_value=RequirementSet()),
        ):
            report = runtime.run(INSPECTION_TASK, on_event=events.append)

        self.assertEqual(report.status, TaskStatus.COMPLETED)
        self.assertEqual(
            [step.action.tool for step in report.state.steps if not step.synthetic],
            ["list_files", "read_file"],
        )
        rejected = [
            step
            for step in report.state.steps
            if step.result.error_code == "requirements_pending"
        ]
        self.assertEqual(len(rejected), 2)
        self.assertIn("substantive inspection report", rejected[0].result.summary)
        self.assertIn(
            "substantive report",
            provider.contexts[3].guidance.lower(),
        )
        self.assertIn(
            "no conventionally associated test file",
            provider.contexts[3].guidance.lower(),
        )
        self.assertIn(
            "missing test coverage",
            provider.contexts[4].guidance.lower(),
        )
        self.assertNotIn("Verified: calculator.py exists.", report.answer)
        self.assertIn("No associated calculator test file was discovered.", report.answer)
        self.assertIn("No files were modified.", report.answer)
        self.assertEqual(report.state.changed_paths, set())
        self.assertEqual(len(provider.contexts), 5)
        completed_events = [event for event in events if event["type"] == "task_completed"]
        self.assertEqual(len(completed_events), 1)
        self.assertEqual(completed_events[0]["answer"], report.answer)
        self.assertNotIn("Verified: calculator.py exists.", completed_events[0]["answer"])

    def test_substantive_exact_inspection_report_completes(self):
        provider = ScriptedProvider(
            [
                AgentAction(
                    ActionKind.TOOL,
                    "List calculator files",
                    tool="list_files",
                    arguments={"path": "."},
                ),
                AgentAction(
                    ActionKind.TOOL,
                    "Read calculator source",
                    tool="read_file",
                    arguments={"path": "calculator.py"},
                ),
                AgentAction(
                    ActionKind.COMPLETE,
                    "Complete the requested inspection",
                    answer=INSPECTION_REPORT,
                    evidence_step_ids=(1, 2),
                ),
            ]
        )
        runtime = self._runtime_for_exact_inspection(provider)

        with patch.object(runtime, "_workspace_file_exists", side_effect=lambda path: path == "calculator.py"):
            report = runtime.run(INSPECTION_TASK)

        self.assertEqual(report.status, TaskStatus.COMPLETED)
        self.assertIn("Behaviors Examined", report.answer)
        self.assertIn("Confirmed Bugs", report.answer)
        self.assertIn("Missing Test Coverage", report.answer)
        self.assertIn("No associated calculator test file was discovered.", report.answer)
        self.assertIn("No files were modified.", report.answer)
        self.assertEqual(report.state.changed_paths, set())

    def test_exact_calculator_inspection_reads_real_workspace_and_preserves_report(self):
        router = CapabilityRouter()
        self.assertEqual(router.classify(INSPECTION_TASK).capability, Capability.INSPECT)

        provider = ScriptedProvider(
            [
                AgentAction(
                    ActionKind.TOOL,
                    "Search calculator implementation and associated tests",
                    tool="retrieve_relevant_code",
                    arguments={
                        "query": "calculator.py add subtract multiply divide tests edge cases"
                    },
                ),
                AgentAction(
                    ActionKind.TOOL,
                    "Read the requested source file",
                    tool="read_file",
                    arguments={"path": "calculator.py"},
                ),
                AgentAction(
                    ActionKind.RESPOND,
                    "Provide the evidence-based inspection report",
                    answer=INSPECTION_REPORT,
                    evidence_step_ids=(1, 2),
                ),
            ]
        )

        runtime = CodingAgentRuntimeV3(provider=provider, audit=Mock())
        cache_path = WORKSPACE / ".lita" / "code_index.json"
        previous_cache = cache_path.read_bytes() if cache_path.exists() else None

        with patch.object(CodeIndex, "_save", lambda self: None):
            report = runtime.run(INSPECTION_TASK)

        self.assertEqual(report.status, TaskStatus.COMPLETED)
        self.assertEqual(runtime.current_capability, Capability.INSPECT)
        self.assertFalse(report.state.validation_required)
        self.assertEqual(report.state.changed_paths, set())
        self.assertEqual(
            [step.action.tool for step in report.state.steps],
            ["retrieve_relevant_code", "read_file", None],
        )
        retrieved = json.loads(report.state.steps[0].result.summary)
        self.assertIn("calculator.py", {item["path"] for item in retrieved["results"]})
        self.assertIn("def divide", report.state.steps[1].result.summary)
        self.assertIn("Confirmed Bugs", report.answer)
        self.assertIn("Missing Test Coverage", report.answer)
        self.assertIn("No arithmetic bug was confirmed", report.answer)
        self.assertIn("No files were modified.", report.answer)
        self.assertNotEqual(report.answer, "Verified: calculator.py exists.")

        initial = provider.contexts[0]
        self.assertEqual(
            [item["kind"] for item in initial.requirements if item.get("kind")],
            ["inspect_file", "inspect_discovery", "inspection_report"],
        )
        self.assertEqual(
            initial.pending_requirements,
            [
                "calculator.py inspected",
                "associated tests discovered for calculator.py",
                "substantive inspection report",
            ],
        )

        for context in provider.contexts:
            names = {tool["name"] for tool in context.tools}
            self.assertNotIn("create_file", names)
            self.assertNotIn("edit_file", names)
            self.assertNotIn("delete_file", names)

        discovered = runtime.discovery.discover().relevant_files
        self.assertEqual(
            runtime._associated_test_paths({"calculator.py"}, discovered),
            set(),
        )
        if previous_cache is None:
            self.assertFalse(cache_path.exists())
        else:
            self.assertEqual(cache_path.read_bytes(), previous_cache)

    def test_read_only_and_future_approval_routing_remain_inspect(self):
        router = CapabilityRouter()
        for task in (
            "Inspect this file. Do not change anything.",
            "Inspect calculator.py first; implement changes only after I approve.",
        ):
            with self.subTest(task=task):
                self.assertEqual(router.classify(task).capability, Capability.INSPECT)

        self.assertEqual(
            router.classify("Create this file and request approval before writing.").capability,
            Capability.MODIFY,
        )
        self.assertEqual(
            router.classify("Modify this existing function.").capability,
            Capability.MODIFY,
        )

    def test_generic_existence_only_response_cannot_complete_inspection(self):
        provider = ScriptedProvider(
            [
                AgentAction(
                    ActionKind.TOOL,
                    "Retrieve calculator code",
                    tool="retrieve_relevant_code",
                    arguments={"query": "calculator.py"},
                ),
            ]
            + [
                AgentAction(
                    ActionKind.COMPLETE,
                    "Inspection complete",
                    answer="Verified: calculator.py exists.",
                    evidence_step_ids=(1,),
                )
                for _ in range(3)
            ]
        )
        registry = registry_with(
            (
                "retrieve_relevant_code",
                lambda query: json.dumps(
                    {"query": query, "results": [{"path": "calculator.py"}]}
                ),
                ("query",),
            ),
        )
        runtime = CodingAgentRuntimeV3(
            provider=provider,
            registry=registry,
            audit=Mock(),
        )
        report = runtime.run(INSPECTION_TASK)

        self.assertEqual(report.status, TaskStatus.FAILED)
        self.assertIn("Repeated identical action proposed", report.answer)
        self.assertNotIn("Verified: calculator.py exists.", report.answer)
        self.assertEqual(report.state.changed_paths, set())
        self.assertEqual(len(provider.contexts), 4)
        self.assertEqual(runtime.recovery.attempts_used, 2)
        self.assertEqual(runtime._identical_action_count, 3)

    def test_subfolder_inspection_reads_only_exactly_associated_test_paths(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            source = root / "pkg" / "calculator.py"
            test_file = root / "tests" / "pkg" / "test_calculator.py"
            source.parent.mkdir(parents=True)
            test_file.parent.mkdir(parents=True)
            source.write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
            test_file.write_text(
                "def test_add():\n    assert add(2, 3) == 5\n",
                encoding="utf-8",
            )

            class TempDiscovery(ProjectDiscovery):
                def discover(self, root=None):
                    return super().discover(Path(temp_dir))

            provider = ScriptedProvider(
                [
                    AgentAction(
                        ActionKind.TOOL,
                        "List the exact source directory",
                        tool="list_files",
                        arguments={"path": "pkg"},
                    ),
                    AgentAction(
                        ActionKind.TOOL,
                        "Read source",
                        tool="read_file",
                        arguments={"path": "pkg/calculator.py"},
                    ),
                    AgentAction(
                        ActionKind.TOOL,
                        "Read path-matched test",
                        tool="read_file",
                        arguments={"path": "tests/pkg/test_calculator.py"},
                    ),
                    AgentAction(
                        ActionKind.COMPLETE,
                        "Complete with the inspection report",
                        answer=(
                            "### Files Inspected\n"
                            "pkg/calculator.py; tests/pkg/test_calculator.py\n"
                            "### Behaviors Examined\n"
                            "add() behavior and its test.\n"
                            "### Confirmed Bugs\n"
                            "None found.\n"
                            "### Potential Risks\n"
                            "Negative and large inputs are not covered.\n"
                            "### Missing Test Coverage\n"
                            "Subtraction, multiplication, and division.\n"
                            "### Recommendations\n"
                            "Add tests for the missing operations."
                        ),
                        evidence_step_ids=(1, 2, 3),
                    ),
                ]
            )
            runtime = CodingAgentRuntimeV3(
                provider=provider,
                registry=build_default_registry(),
                discovery=TempDiscovery(),
                audit=Mock(),
            )
            path_mapper = lambda relative: root / relative
            with (
                patch("agent.runtime_v3.safe_path", side_effect=path_mapper),
                patch("tools.files.safe_path", side_effect=path_mapper),
            ):
                report = runtime.run(
                    "Inspect pkg/calculator.py and its associated tests. Check behavior and coverage, report findings, and do not modify files."
                )

            self.assertEqual(report.status, TaskStatus.COMPLETED)
            self.assertEqual(report.state.changed_paths, set())
            inspected_targets = {
                requirement.target
                for requirement in report.state.requirements.requirements
                if requirement.kind is ReqKind.INSPECT_FILE
            }
            self.assertEqual(
                inspected_targets,
                {"pkg/calculator.py", "tests/pkg/test_calculator.py"},
            )
            self.assertIn("No files were modified.", report.answer)

    def test_duplicate_basenames_do_not_cross_associate_tests(self):
        runtime = CodingAgentRuntimeV3(
            provider=ScriptedProvider([]),
            audit=Mock(),
        )
        associated = runtime._associated_test_paths(
            {"pkg1/calculator.py", "pkg2/calculator.py"},
            [
                "pkg1/calculator.py",
                "pkg2/calculator.py",
                "tests/test_calculator.py",
                "tests/pkg1/test_calculator.py",
            ],
        )
        self.assertEqual(associated, {"tests/pkg1/test_calculator.py"})

    def test_inspection_then_rejected_create_has_fresh_requirements_and_approval(self):
        filename = f"inspection_contract_{uuid.uuid4().hex}.py"
        provider = ScriptedProvider(
            [
                AgentAction(
                    ActionKind.TOOL,
                    "Discover calculator tests",
                    tool="list_files",
                    arguments={"path": "."},
                ),
                AgentAction(
                    ActionKind.TOOL,
                    "Read calculator source",
                    tool="read_file",
                    arguments={"path": "calculator.py"},
                ),
                AgentAction(
                    ActionKind.RESPOND,
                    "Inspection report",
                    answer=INSPECTION_REPORT,
                    evidence_step_ids=(1, 2),
                ),
                AgentAction(
                    ActionKind.TOOL,
                    "Create a new file",
                    tool="create_file",
                    arguments={"path": filename, "content": "value = 1\n"},
                ),
            ]
        )
        resolver_calls = []

        def reject(request):
            resolver_calls.append(request)
            request.decision = "rejected"
            return False

        runtime = CodingAgentRuntimeV3(
            provider=provider,
            approval_resolver=reject,
            audit=Mock(),
        )
        first = runtime.run(INSPECTION_TASK)
        second = runtime.run(f"Create {filename} and request approval before writing.")

        self.assertEqual(first.status, TaskStatus.COMPLETED)
        self.assertEqual(second.status, TaskStatus.BLOCKED)
        self.assertEqual(runtime.current_capability, Capability.MODIFY)
        self.assertEqual(len(resolver_calls), 1)
        self.assertFalse((WORKSPACE / filename).exists())
        self.assertFalse(
            any(
                requirement.kind
                in {
                    ReqKind.INSPECT_FILE,
                    ReqKind.INSPECT_DISCOVERY,
                    ReqKind.INSPECTION_REPORT,
                }
                for requirement in second.state.requirements.requirements
            )
        )


if __name__ == "__main__":
    unittest.main()
