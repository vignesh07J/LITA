from __future__ import annotations

import unittest
from unittest.mock import patch

from agent.actions import ActionKind, AgentAction
from agent.capabilities import Capability
from agent.capability_router import CapabilityRouter
from agent.contracts import ApprovalScope, RiskLevel, ToolDefinition
from agent.registry import ArgumentSpec, ToolRegistry, build_default_registry
from agent.runtime_v3 import CodingAgentRuntimeV3
from agent.requirement_parser import RequirementParser
from agent.requirements import ReqKind
from agent.task_state_v3 import TaskState
from llm.ollama_provider import OllamaProvider


class Provider:
    def __init__(self, actions):
        self.actions = list(actions)

    def decide_next_action(self, context):
        return self.actions.pop(0)


def registry_with(*items):
    registry = ToolRegistry()
    for name, handler, risk in items:
        argument_name = "command" if name == "run_terminal" else ("query" if name == "retrieve_relevant_code" else "path")
        registry.register(
            ToolDefinition(
                name,
                name,
                risk,
                ApprovalScope.NONE,
                risk is not RiskLevel.READ_ONLY,
                (argument_name,),
            ),
            handler,
            arguments=(ArgumentSpec(argument_name),),
        )
    return registry


class CapabilityRouterTests(unittest.TestCase):
    def setUp(self):
        self.router = CapabilityRouter()

    def test_classification_categories(self):
        cases = {
            "Explain TCP": Capability.ANSWER,
            "Find where authentication is implemented": Capability.INSPECT,
            "Solve this algorithm problem": Capability.SOLVE,
            "Run the tests": Capability.EXECUTE,
            "Change this function": Capability.MODIFY,
            "What is today's gold price?": Capability.RESEARCH,
        }
        for task, expected in cases.items():
            self.assertEqual(self.router.classify(task).capability, expected)

    def test_explicit_execution_requests_have_priority(self):
        requests = (
            "Run the project tests and tell me whether they pass.",
            "Run tests.",
            "Rerun tests.",
            "Rerun the tests.",
            "Run the existing unit test for TestMultiply.test_multiply.",
            "Run the relevant unit tests.",
            "Run its existing unit test.",
            "Run this existing unit test.",
            "Run that existing unit test.",
            "Run these relevant unit tests.",
            "Run those existing unit tests.",
            "Execute tests.",
            "Execute the test suite.",
            "Run the project.",
            "Run the program.",
            "Execute the command.",
            "Run this command.",
        )
        for task in requests:
            with self.subTest(task=task):
                self.assertEqual(
                    self.router.classify(task).capability,
                    Capability.EXECUTE,
                )

    def test_inspection_followed_by_existing_unit_test_routes_to_execute(self):
        task = (
            "Inspect lita_negative_probe.py and run its existing unit test."
        )

        capability = self.router.classify(task).capability

        self.assertEqual(capability, Capability.EXECUTE)
        self.assertIn("run_terminal", self.router.allowed_tools(capability))

    def test_unit_test_execution_overrides_compound_negated_modification(self):
        task = (
            "Do not modify or create any files. Inspect lita_workflow_probe.py "
            "and run only that file's unit test."
        )

        capability = self.router.classify(task).capability

        self.assertEqual(capability, Capability.EXECUTE)
        tools = self.router.allowed_tools(capability)
        self.assertIn("run_terminal", tools)
        self.assertNotIn("edit_file", tools)

    def test_compound_negated_mutation_without_execution_remains_read_only(self):
        task = "Do not modify or create any files. Inspect lita_workflow_probe.py."

        capability = self.router.classify(task).capability

        self.assertEqual(capability, Capability.INSPECT)
        self.assertNotIn("run_terminal", self.router.allowed_tools(capability))
        self.assertNotIn("edit_file", self.router.allowed_tools(capability))

    def test_read_only_unit_test_inspection_remains_inspect(self):
        for task in (
            "Inspect the existing unit test for TestMultiply.test_multiply.",
            "Inspect lita_negative_probe.py and report whether its existing unit test passes.",
            "Inspect lita_negative_probe.py without running its existing unit test.",
        ):
            with self.subTest(task=task):
                capability = self.router.classify(task).capability
                self.assertEqual(capability, Capability.INSPECT)
                self.assertNotIn(
                    "run_terminal",
                    self.router.allowed_tools(capability),
                )

    def test_python_unittest_request_and_question_are_classified_safely(self):
        cases = {
            "Run python -m unittest discover -v and report the result.": (
                Capability.EXECUTE
            ),
            "Run tests.": Capability.EXECUTE,
            "How do I run python -m unittest discover -v?": Capability.ANSWER,
        }

        for task, expected in cases.items():
            with self.subTest(task=task):
                self.assertEqual(
                    self.router.classify(task).capability,
                    expected,
                )

    def test_modify_request_remains_modify_when_it_also_mentions_tests(self):
        self.assertEqual(
            self.router.classify("Fix the failing test and run tests.").capability,
            Capability.MODIFY,
        )

    def test_negated_mutation_request_allows_direct_answer(self):
        task = (
            "Explain TCP. Do not modify any files or execute commands."
        )
        provider = Provider(
            [
                AgentAction(
                    ActionKind.RESPOND,
                    "Provide the requested explanation.",
                    answer="TCP reliably delivers data in order.",
                    evidence_step_ids=(),
                )
            ]
        )

        report = CodingAgentRuntimeV3(provider=provider).run(task)

        self.assertEqual(
            self.router.classify(task).capability,
            Capability.ANSWER,
        )
        self.assertEqual(report.status.value, "completed")
        self.assertEqual(len(report.state.steps), 1)
        self.assertTrue(report.state.steps[0].result.success)

    def test_read_only_diagnosis_can_respond_without_execution_evidence(self):
        task = "Diagnose why tests fail without running tests or changing files."
        provider = Provider(
            [
                AgentAction(
                    ActionKind.RESPOND,
                    "Explain the diagnosis without claiming a repair.",
                    answer="The failure needs inspection before a repair can be proposed.",
                    evidence_step_ids=(),
                )
            ]
        )

        report = CodingAgentRuntimeV3(provider=provider).run(task)

        self.assertEqual(
            self.router.classify(task).capability,
            Capability.SOLVE,
        )
        self.assertEqual(report.status.value, "completed")
        self.assertEqual(len(report.state.steps), 1)
        self.assertTrue(report.state.steps[0].result.success)

    def test_diagnosing_tests_does_not_create_a_test_execution_requirement(self):
        requirements = RequirementParser().parse(
            "Diagnose why tests fail without running tests."
        )
        self.assertEqual(requirements.pending(), [])

        requirements = RequirementParser().parse("Run the project tests.")
        self.assertEqual(requirements.pending(), ["tests pass"])
        self.assertEqual(
            RequirementParser().parse("Do not rerun the project tests.").pending(),
            [],
        )

    def test_requirement_parser_distinguishes_affirmative_edits_from_inspection(self):
        filename = "lita_approval_final_probe.py"
        parser = RequirementParser()

        inspection = parser.parse(
            f"Inspect {filename} and verify the function and unit tests exist. "
            "Do not modify it if already satisfied."
        )
        self.assertEqual(inspection.pending(), [f"{filename} exists"])

        self.assertEqual(
            parser.parse(
                f"Add a function named multiply(a, b) to {filename}."
            ).pending(),
            [f"{filename} is modified"],
        )
        self.assertEqual(
            parser.parse("Verify the unit tests pass.").pending(),
            ["tests pass"],
        )

        for task in (
            f"Do not modify {filename} if already satisfied.",
            f"If the function is missing, modify {filename}.",
            f"Modify {filename} only if the function is missing.",
        ):
            with self.subTest(task=task):
                requirements = parser.parse(task)
                self.assertNotIn(
                    f"{filename} is modified",
                    requirements.pending(),
                )

    def test_requirement_parser_table_for_user_outcome_kinds(self):
        filename = "lita_approval_final_probe.py"
        cases = (
            (
                f"Ensure multiply returns a*b in {filename}, run tests, "
                "and don't modify unnecessarily.",
                {ReqKind.OUTCOME_HOLDS, ReqKind.TESTS_PASS},
            ),
            (
                f"Add subtract(a, b) and a test to {filename}.",
                {ReqKind.MUST_CHANGE, ReqKind.TESTS_PASS},
            ),
            (
                f"Inspect {filename} and show me the diff.",
                set(),
            ),
            (
                "Run the tests.",
                {ReqKind.TESTS_PASS},
            ),
            (
                f"Ensure multiply returns a*b in {filename}, and fix it if wrong.",
                {ReqKind.OUTCOME_HOLDS},
            ),
        )

        for prompt, expected_kinds in cases:
            with self.subTest(prompt=prompt):
                requirements = RequirementParser().parse(prompt)
                actual_kinds = {
                    requirement.kind
                    for requirement in requirements.requirements
                    if requirement.kind is not None
                }
                self.assertEqual(actual_kinds, expected_kinds)

    def test_positive_modification_request_remains_modify(self):
        self.assertEqual(
            self.router.classify("Modify hello.py to return a greeting.").capability,
            Capability.MODIFY,
        )

    def test_repair_and_update_requests_route_to_modify(self):
        for task in (
            "Repair the bug in calculator.py.",
            "Update app.py and add a test.",
            "Delete the stale helper and fix the test.",
        ):
            with self.subTest(task=task):
                self.assertEqual(
                    self.router.classify(task).capability,
                    Capability.MODIFY,
                )

    def test_inspection_with_conditional_correction_and_rerun_routes_to_modify(self):
        task = (
            "Inspect lita_negative_probe.py. If the implementation is wrong, "
            "correct it and rerun the tests."
        )

        self.assertEqual(
            self.router.classify(task).capability,
            Capability.MODIFY,
        )
        requirements = RequirementParser().parse(task)
        self.assertIn("tests pass", requirements.pending())

        initial_tools = self.router.allowed_tools(Capability.MODIFY)
        self.assertIn("edit_file", initial_tools)
        self.assertNotIn("run_terminal", initial_tools)

        validation_tools = self.router.allowed_tools(
            Capability.MODIFY,
            validation_required=True,
        )
        self.assertIn("edit_file", validation_tools)
        self.assertIn("run_terminal", validation_tools)

    def test_inspection_of_incorrectness_without_correction_remains_read_only(self):
        self.assertEqual(
            self.router.classify(
                "Inspect lita_negative_probe.py and report whether the implementation is incorrect."
            ).capability,
            Capability.INSPECT,
        )

    def test_read_only_inspection_with_negated_modification_and_fix_recommendations(self):
        task = (
            "Continue the calculator inspection. You already read calculator.py. "
            "Find and inspect any existing tests associated with calculator.py. "
            "Check addition, subtraction, multiplication and division, including edge cases. "
            "Identify actual bugs, if any. Explain missing test coverage separately from actual bugs. "
            "Propose minimal fixes if necessary. Do not create, edit or delete any files. "
            "Do not run modification tools. Return a clear inspection report."
        )

        self.assertEqual(self.router.classify(task).capability, Capability.INSPECT)

    def test_future_approval_gated_edit_remains_inspection_only(self):
        requests = (
            "Inspect calculator.py. Do not modify anything initially. "
            "Explain the bug and propose a fix. After I approve, implement it.",
            "Inspect calculator.py first. Only modify it after I approve.",
        )
        for task in requests:
            with self.subTest(task=task):
                capability = self.router.classify(task).capability
                self.assertEqual(capability, Capability.INSPECT)
                self.assertNotIn("edit_file", self.router.allowed_tools(capability))

    def test_future_approval_request_completes_as_read_only_inspection(self):
        task = (
            "Inspect calculator.py and its associated tests. Identify any "
            "incorrect calculation or edge-case handling. Do not modify "
            "anything initially. Explain the bug and propose a minimal fix. "
            "After I approve, implement the fix."
        )

        class CapturingProvider(Provider):
            def __init__(self):
                super().__init__(
                    [
                        AgentAction(
                            ActionKind.TOOL,
                            "Discover related calculator tests",
                            tool="list_files",
                            arguments={"path": "."},
                        ),
                        AgentAction(
                            ActionKind.TOOL,
                            "Read calculator.py",
                            tool="read_file",
                            arguments={"path": "calculator.py"},
                        ),
                        AgentAction(
                            ActionKind.RESPOND,
                            "Report the inspected implementation and proposed fix.",
                            answer=(
                                "### Files Inspected\ncalculator.py\n\n"
                                "### Behaviors Examined\nThe calculate function and its edge-case handling.\n\n"
                                "### Confirmed Bugs\nNo confirmed bug was established.\n\n"
                                "### Potential Risks\nThe implementation should be checked against its intended input domain.\n\n"
                                "### Missing Test Coverage\nNo associated calculator test file was discovered.\n\n"
                                "### Recommendations\nAdd tests for the requested operations and edge cases."
                            ),
                            evidence_step_ids=(1, 2),
                        ),
                    ]
                )
                self.contexts = []

            def decide_next_action(self, context):
                self.contexts.append(context)
                return super().decide_next_action(context)

        provider = CapturingProvider()
        registry = registry_with(
            ("list_files", lambda path: "[FILE] calculator.py", RiskLevel.READ_ONLY),
            ("read_file", lambda path: "def calculate(value): return value", RiskLevel.READ_ONLY)
        )
        runtime = CodingAgentRuntimeV3(provider=provider, registry=registry)
        with patch.object(
            runtime,
            "_workspace_file_exists",
            side_effect=lambda path: path == "calculator.py",
        ):
            report = runtime.run(task)

        self.assertEqual(report.status.value, "completed")
        self.assertEqual(report.state.changed_paths, set())
        self.assertEqual(
            [step.action.tool for step in report.state.steps],
            ["list_files", "read_file", None],
        )
        self.assertIn("Confirmed Bugs", report.answer)
        self.assertIn("No files were modified.", report.answer)
        self.assertTrue(
            all(
                "edit_file" not in {tool["name"] for tool in context.tools}
                for context in provider.contexts
            )
        )

    def test_existing_file_requirement_is_satisfied_for_modify_tasks(self):
        runtime = CodingAgentRuntimeV3()
        runtime.current_capability = Capability.MODIFY
        runtime._initial_file_snapshots = {"calculator.py": "existing"}
        state = TaskState("Edit app.py and inspect calculator.py.")
        state.requirements = runtime.requirement_parser.parse(state.task)

        with patch.object(runtime, "_workspace_file_exists", return_value=True):
            runtime._refresh_file_requirements(state)

        self.assertTrue(
            next(
                requirement
                for requirement in state.requirements.requirements
                if requirement.description == "calculator.py exists"
            ).satisfied
        )
        self.assertEqual(
            state.requirements.pending(),
            ["app.py is modified"],
        )

    def test_positive_mutation_overrides_a_separate_negated_mutation(self):
        self.assertEqual(
            self.router.classify(
                "Do not modify config.py, but edit app.py to add logging."
            ).capability,
            Capability.MODIFY,
        )

    def test_questions_about_tests_do_not_execute(self):
        for task in (
            "What are tests?",
            "How do I run tests?",
            "Should I run tests?",
        ):
            with self.subTest(task=task):
                self.assertEqual(
                    self.router.classify(task).capability,
                    Capability.ANSWER,
                )

    def test_scoped_catalog_and_current_tools(self):
        catalog = build_default_registry().planner_catalog(
            self.router.allowed_tools(Capability.INSPECT)
        )
        names = {item["name"] for item in catalog}
        self.assertIn("git_status", names)
        self.assertIn("retrieve_relevant_code", names)
        self.assertNotIn("delete_file", names)
        self.assertNotIn("run_terminal", names)

    def test_execute_catalog_exposes_only_registered_terminal(self):
        registry = build_default_registry()
        catalog = registry.planner_catalog(
            self.router.allowed_tools(Capability.EXECUTE)
        )
        names = {item["name"] for item in catalog}
        terminal = registry.get("run_terminal")
        self.assertIn("run_terminal", names)
        self.assertIsNotNone(terminal)
        self.assertEqual(terminal.definition.risk, RiskLevel.EXECUTE)
        self.assertEqual(terminal.definition.approval, ApprovalScope.COMMAND)
        self.assertNotIn("edit_file", names)
        self.assertNotIn("delete_file", names)

    def test_research_and_memory_tools_are_registered_and_scoped(self):
        registry = build_default_registry()
        research = registry.get("web_search")
        save = registry.get("save_memory")
        search = registry.get("search_memory")

        self.assertIsNotNone(research)
        self.assertEqual(research.definition.risk, RiskLevel.EXTERNAL)
        self.assertEqual(research.definition.approval, ApprovalScope.EXTERNAL)
        self.assertIsNotNone(save)
        self.assertEqual(save.definition.approval, ApprovalScope.CHANGE)
        self.assertIsNotNone(search)

        router = CapabilityRouter()
        research_names = {
            item["name"]
            for item in registry.planner_catalog(
                router.allowed_tools(Capability.RESEARCH)
            )
        }
        memory_names = {
            item["name"]
            for item in registry.planner_catalog(
                router.allowed_tools(Capability.MEMORY)
            )
        }
        inspect_names = {
            item["name"]
            for item in registry.planner_catalog(
                router.allowed_tools(Capability.INSPECT)
            )
        }
        answer_names = {
            item["name"]
            for item in registry.planner_catalog(
                router.allowed_tools(Capability.ANSWER)
            )
        }

        self.assertIn("web_search", research_names)
        self.assertNotIn("web_search", inspect_names)
        self.assertEqual(memory_names, {"save_memory", "search_memory"})
        self.assertTrue(memory_names.isdisjoint(inspect_names | answer_names))
        self.assertEqual(
            router.classify("Research Python 3.13 release changes.").capability,
            Capability.RESEARCH,
        )

    @patch("tools.web._gateway.search")
    def test_explicit_web_search_runs_through_runtime_registry(self, mock_search):
        from research.evidence import EvidenceSet, SourceRecord

        mock_search.return_value = EvidenceSet(
            query="Python 3.13",
            sources=(
                SourceRecord(
                    title="Python",
                    url="https://example.com/python",
                    snippet="Python release information.",
                    rank=1,
                    retrieved_at="2026-11-06T00:00:00+00:00",
                ),
            ),
        )
        provider = Provider(
            [
                AgentAction(
                    ActionKind.TOOL,
                    "Search the web for Python 3.13.",
                    tool="web_search",
                    arguments={"query": "Python 3.13"},
                ),
                AgentAction(
                    ActionKind.RESPOND,
                    "Report the search result.",
                    answer="Python release information.",
                    evidence_step_ids=(1,),
                ),
            ]
        )

        report = CodingAgentRuntimeV3(provider=provider).run(
            "Search the web for Python 3.13."
        )

        self.assertEqual(report.status.value, "completed")
        self.assertEqual(report.state.steps[0].action.tool, "web_search")
        mock_search.assert_called_once_with(query="Python 3.13", max_results=5)

    def test_execute_task_uses_registered_terminal_path(self):
        commands = []
        registry = registry_with(
            (
                "run_terminal",
                lambda command: commands.append(command) or "Program completed.",
                RiskLevel.EXECUTE,
            )
        )
        provider = Provider(
            [
                AgentAction(
                    ActionKind.TOOL,
                    "Run the requested program.",
                    tool="run_terminal",
                    arguments={"command": "python app.py"},
                ),
                AgentAction(
                    ActionKind.RESPOND,
                    "Report the observed command result.",
                    answer="The program completed.",
                    evidence_step_ids=(1,),
                ),
            ]
        )
        report = CodingAgentRuntimeV3(
            provider=provider,
            registry=registry,
        ).run("Run the project.")
        self.assertEqual(report.status.value, "completed")
        self.assertEqual(commands, ["python app.py"])

    def test_identical_failed_terminal_command_is_not_retried(self):
        commands = []
        registry = registry_with(
            (
                "run_terminal",
                lambda command: commands.append(command) or "Exit code: 1\n\nSTDERR:\nmissing tests",
                RiskLevel.EXECUTE,
            )
        )
        action = AgentAction(
            ActionKind.TOOL,
            "Run the requested command.",
            tool="run_terminal",
            arguments={"command": "python -m unittest discover -s tests -v"},
        )

        report = CodingAgentRuntimeV3(
            provider=Provider([action, action]),
            registry=registry,
        ).run("Run the project.")

        self.assertEqual(report.status.value, "failed")
        self.assertEqual(commands, ["python -m unittest discover -s tests -v"])
        self.assertEqual(
            report.state.steps[-1].result.error_code,
            "unchanged_terminal_failure",
        )

    def test_controlled_transition_only_for_validation(self):
        allowed, next_cap, _ = self.router.authorize(
            Capability.MODIFY,
            "run_terminal",
            True,
        )
        self.assertTrue(allowed)
        self.assertEqual(next_cap, Capability.EXECUTE)
        allowed, _, _ = self.router.authorize(
            Capability.ANSWER,
            "delete_file",
            False,
        )
        self.assertFalse(allowed)

    def test_answer_cannot_execute_or_approve(self):
        called = []
        registry = registry_with(
            (
                "delete_file",
                lambda path: called.append(path) or "deleted",
                RiskLevel.DESTRUCTIVE,
            )
        )
        provider = Provider(
            [
                AgentAction(
                    ActionKind.TOOL,
                    "bad",
                    tool="delete_file",
                    arguments={"path": "x.py"},
                )
            ]
        )
        report = CodingAgentRuntimeV3(provider=provider, registry=registry).run(
            "Explain TCP"
        )
        self.assertEqual(report.status.value, "blocked")
        self.assertEqual(called, [])
        self.assertTrue(report.state.steps[0].synthetic)
        self.assertEqual(
            report.state.steps[0].result.error_code,
            "capability_denied",
        )

    def test_repeated_violations_are_bounded(self):
        registry = registry_with(
            ("delete_file", lambda path: "deleted", RiskLevel.DESTRUCTIVE)
        )
        action = AgentAction(
            ActionKind.TOOL,
            "bad",
            tool="delete_file",
            arguments={"path": "x.py"},
        )
        report = CodingAgentRuntimeV3(
            provider=Provider([action] * 10),
            registry=registry,
        ).run("Explain TCP")
        self.assertEqual(report.status.value, "blocked")
        self.assertLessEqual(len(report.state.steps), 1)

    def test_direct_answer_uses_empty_catalog(self):
        class AnswerProvider:
            def __init__(self):
                self.catalog = None

            def decide_next_action(self, context):
                self.catalog = context.tools
                return AgentAction(
                    ActionKind.RESPOND,
                    "answer",
                    answer="TCP is a transport protocol.",
                    evidence_step_ids=(),
                )

        provider = AnswerProvider()
        report = CodingAgentRuntimeV3(provider=provider).run("Explain TCP")
        self.assertEqual(provider.catalog, [])
        self.assertEqual(report.status.value, "completed")

    def test_project_inspection_classified_as_inspect_not_research(self):
        cases = (
            "Inspect the current project structure. Identify the main application entry points, explain how the frontend communicates with the backend, and report your findings without modifying any files.",
            "Inspect current directory",
            "Show project structure",
            "Inspect the current code",
        )
        for task in cases:
            with self.subTest(task=task):
                dec = self.router.classify(task)
                self.assertEqual(dec.capability, Capability.INSPECT)
                self.assertEqual(dec.reason, "Workspace inspection request.")

    def test_read_only_workspace_inspection_returns_report_without_modifications(self):
        task = (
            "Inspect the current project structure. Identify the main application entry points, "
            "explain how the frontend communicates with the backend, and report your findings without modifying any files."
        )
        provider = Provider(
            [
                AgentAction(
                    ActionKind.RESPOND,
                    "Provide project structure report.",
                    answer="Backend entry points: main.py, main_agent.py. Frontend communicates via WebSocket and REST.",
                    evidence_step_ids=(),
                )
            ]
        )

        report = CodingAgentRuntimeV3(provider=provider).run(task)
        self.assertEqual(report.status.value, "completed")
        self.assertEqual(report.state.changed_paths, set())
        self.assertIn("Backend entry points", report.answer)

    def test_read_only_inspection_attaches_genuine_successful_tool_evidence(self):
        task = "Inspect current project files and report findings."
        registry = registry_with(
            ("list_files", lambda path: "main.py, server/", RiskLevel.READ_ONLY)
        )
        provider = Provider(
            [
                AgentAction(
                    ActionKind.TOOL,
                    "List files in root",
                    tool="list_files",
                    arguments={"path": "."},
                ),
                AgentAction(
                    ActionKind.RESPOND,
                    "Report findings grounded in listing",
                    answer="The project has main.py and server directory.",
                    evidence_step_ids=(),  # Omitted evidence IDs
                ),
            ]
        )

        report = CodingAgentRuntimeV3(provider=provider, registry=registry).run(task)
        self.assertEqual(report.status.value, "completed")
        self.assertEqual(len(report.state.steps), 2)
        # Step 1 was list_files (succeeded)
        self.assertEqual(report.state.steps[0].action.tool, "list_files")
        self.assertTrue(report.state.steps[0].result.success)
        # Final synthetic step should have step 1 attached as genuine evidence
        final_step = report.state.steps[-1]
        self.assertEqual(final_step.action.evidence_step_ids, (1,))

    def test_invalid_evidence_ids_are_rejected(self):
        task = "Inspect project files."
        provider = Provider(
            [
                AgentAction(
                    ActionKind.RESPOND,
                    "Fabricate evidence step 999",
                    answer="Unfounded claim.",
                    evidence_step_ids=(999,),
                )
            ]
        )

        report = CodingAgentRuntimeV3(provider=provider).run(task)
        self.assertEqual(report.status.value, "failed")
        self.assertIn("Final actions require successful evidence_step_ids", report.answer)

    def test_failed_tool_call_cannot_be_used_as_successful_evidence(self):
        def failing_tool(path):
            raise RuntimeError("Read access error")

        registry = registry_with(
            ("read_file", failing_tool, RiskLevel.READ_ONLY)
        )
        task = "Inspect secrets.txt"
        provider = Provider(
            [
                AgentAction(
                    ActionKind.TOOL,
                    "Read file",
                    tool="read_file",
                    arguments={"path": "secrets.txt"},
                ),
                AgentAction(
                    ActionKind.RESPOND,
                    "Respond relying on failed step",
                    answer="Cannot read file.",
                    evidence_step_ids=(1,),
                ),
            ]
        )

        report = CodingAgentRuntimeV3(provider=provider, registry=registry).run(task)
        self.assertEqual(report.status.value, "failed")
        self.assertIn("Final actions require successful evidence_step_ids", report.answer)

    def test_complete_action_requires_evidence(self):
        task = "Inspect project structure."
        provider = Provider(
            [
                AgentAction(
                    ActionKind.COMPLETE,
                    "Premature complete without evidence",
                    answer="Done.",
                    evidence_step_ids=(),
                )
            ]
        )

        report = CodingAgentRuntimeV3(provider=provider).run(task)
        self.assertEqual(report.status.value, "failed")
        self.assertIn("Final actions require successful evidence_step_ids", report.answer)

    def test_empty_code_retrieval_triggers_fallback_to_list_files(self):
        task = "Inspect project structure. Identify entry points and report findings."
        registry = registry_with(
            ("retrieve_relevant_code", lambda query, **kwargs: "No relevant indexed code found.", RiskLevel.READ_ONLY),
            ("list_files", lambda path: "[FILE] main.py\n[FILE] app.py\n[DIR] src", RiskLevel.READ_ONLY),
        )
        provider = Provider(
            [
                AgentAction(
                    ActionKind.TOOL,
                    "Search code",
                    tool="retrieve_relevant_code",
                    arguments={"query": "entry points"},
                ),
                AgentAction(
                    ActionKind.RESPOND,
                    "Premature respond with no real evidence",
                    answer="Guessing main.py.",
                    evidence_step_ids=(),
                ),
                AgentAction(
                    ActionKind.RESPOND,
                    "Report with real evidence",
                    answer="Discovered main.py and app.py.",
                    evidence_step_ids=(2,),
                ),
            ]
        )

        report = CodingAgentRuntimeV3(provider=provider, registry=registry).run(task)
        self.assertEqual(report.status.value, "completed")
        self.assertEqual(report.state.changed_paths, set())
        # Step 1 was retrieve_relevant_code, step 2 was the fallback list_files, step 3 completed
        step_tools = [step.action.tool for step in report.state.steps]
        self.assertIn("retrieve_relevant_code", step_tools)
        self.assertIn("list_files", step_tools)
        self.assertIn("Verified Findings", report.answer)
        self.assertIn("Inferences", report.answer)
        self.assertIn("Unknowns", report.answer)

    def test_empty_code_retrieval_alone_rejected_when_no_substantive_tool(self):
        task = "Inspect project structure."
        registry = registry_with(
            ("retrieve_relevant_code", lambda query, **kwargs: "No relevant indexed code found.", RiskLevel.READ_ONLY),
        )
        provider = Provider(
            [
                AgentAction(
                    ActionKind.TOOL,
                    "Search code",
                    tool="retrieve_relevant_code",
                    arguments={"query": "entry points"},
                ),
                AgentAction(
                    ActionKind.RESPOND,
                    "Attempt to respond relying solely on empty retrieval",
                    answer="Hallucinated architecture.",
                    evidence_step_ids=(1,),
                ),
            ]
        )

        report = CodingAgentRuntimeV3(provider=provider, registry=registry).run(task)
        self.assertEqual(report.status.value, "failed")
        self.assertIn("Empty code retrieval does not provide sufficient evidence", report.answer)

    def test_inspection_report_sections_distinguish_verified_inferences_unknowns(self):
        task = "Inspect the current project structure and report findings."
        registry = registry_with(
            ("list_files", lambda path: "[FILE] todo.py\n[FILE] README.md", RiskLevel.READ_ONLY),
        )
        provider = Provider(
            [
                AgentAction(
                    ActionKind.TOOL,
                    "List directory",
                    tool="list_files",
                    arguments={"path": "."},
                ),
                AgentAction(
                    ActionKind.RESPOND,
                    "Report findings",
                    answer="Found todo.py and README.md.",
                    evidence_step_ids=(1,),
                ),
            ]
        )

        report = CodingAgentRuntimeV3(provider=provider, registry=registry).run(task)
        self.assertEqual(report.status.value, "completed")
        self.assertEqual(report.state.changed_paths, set())
        self.assertIn("### Verified Findings", report.answer)
        self.assertIn("Found todo.py and README.md.", report.answer)
        self.assertIn("### Inferences", report.answer)
        self.assertIn("### Unknowns", report.answer)

    def test_ollama_provider_normalizes_empty_retrieval_to_list_files(self):
        context = {
            "task": "Inspect the project structure and report findings.",
            "recent_evidence": [
                {
                    "step_id": 1,
                    "tool": "retrieve_relevant_code",
                    "summary": "No relevant indexed code found. Fallback: use 'list_files'",
                    "success": True,
                }
            ],
            "validation_required": False,
        }
        payload = {
            "kind": "respond",
            "reason": "Attempting to respond without listing files",
            "answer": "Fabricated findings.",
            "evidence_step_ids": [1],
        }

        normalized = OllamaProvider._normalize_action_payload(payload, context)
        self.assertEqual(normalized["kind"], "tool")
        self.assertEqual(normalized["tool"], "list_files")
        self.assertEqual(normalized["arguments"], {"path": "."})
        self.assertIn("Falling back to list_files", normalized["reason"])

    def test_ollama_provider_normalizes_to_read_file_after_list_files(self):
        context = {
            "task": "Inspect project structure. Identify entry points and frontend-backend communication.",
            "recent_evidence": [
                {
                    "step_id": 1,
                    "tool": "list_files",
                    "summary": "Listed 3 file(s): README.md, todo.py, calculator.py",
                    "success": True,
                }
            ],
            "validation_required": False,
        }
        # Model attempts to respond immediately after list_files without reading files
        payload = {
            "kind": "respond",
            "reason": "Attempting to respond after only listing files",
            "answer": "Here are the files: todo.py and calculator.py.",
            "evidence_step_ids": [1],
        }

        normalized = OllamaProvider._normalize_action_payload(payload, context)
        self.assertEqual(normalized["kind"], "tool")
        self.assertEqual(normalized["tool"], "read_file")
        # Should pick README.md or todo.py as candidate
        self.assertIn(normalized["arguments"]["path"], ["README.md", "todo.py", "calculator.py"])
        self.assertIn("Inspecting candidate file", normalized["reason"])

    def test_multi_step_inspection_verifies_startup_logic_and_unknowns(self):
        todo_code = "class Todo:\n    def add_todo(self, item):\n        pass\n"
        calc_code = "def add(a, b):\n    return a + b\n\nif __name__ == '__main__':\n    print(add(2, 3))\n"

        def mock_read(path, **kwargs):
            if path == "todo.py":
                return todo_code
            elif path == "calculator.py":
                return calc_code
            return ""

        task = "Inspect project structure. Identify entry points and frontend-backend communication."
        registry = registry_with(
            ("list_files", lambda path: "[FILE] todo.py\n[FILE] calculator.py", RiskLevel.READ_ONLY),
            ("read_file", mock_read, RiskLevel.READ_ONLY),
        )
        provider = Provider(
            [
                AgentAction(
                    ActionKind.TOOL,
                    "List files",
                    tool="list_files",
                    arguments={"path": "."},
                ),
                AgentAction(
                    ActionKind.TOOL,
                    "Read todo.py",
                    tool="read_file",
                    arguments={"path": "todo.py"},
                ),
                AgentAction(
                    ActionKind.TOOL,
                    "Read calculator.py",
                    tool="read_file",
                    arguments={"path": "calculator.py"},
                ),
                AgentAction(
                    ActionKind.RESPOND,
                    "Report inspection findings",
                    answer="Inspected todo.py and calculator.py.",
                    evidence_step_ids=(1, 2, 3),
                ),
            ]
        )

        report = CodingAgentRuntimeV3(provider=provider, registry=registry).run(task)
        self.assertEqual(report.status.value, "completed")
        self.assertEqual(report.state.changed_paths, set())

        # Verified Findings must cite startup logic in calculator.py line 4/5 and classes in todo.py
        self.assertIn("### Verified Findings", report.answer)
        self.assertIn("calculator.py", report.answer)
        self.assertIn("__main__", report.answer)
        self.assertIn("todo.py", report.answer)

        # Inferences
        self.assertIn("### Inferences", report.answer)

        # Unknowns must clearly note absence of frontend or web communication
        self.assertIn("### Unknowns", report.answer)
        self.assertIn("No frontend", report.answer)

    def test_multi_step_inspection_strictly_preserves_zero_mutations(self):
        task = "Inspect current project structure. Identify entry points without modifying files."
        registry = registry_with(
            ("list_files", lambda path: "[FILE] README.md\n[FILE] todo.py", RiskLevel.READ_ONLY),
            ("read_file", lambda path: "# Todo app", RiskLevel.READ_ONLY),
        )
        provider = Provider(
            [
                AgentAction(ActionKind.TOOL, "List files", tool="list_files", arguments={"path": "."}),
                AgentAction(ActionKind.TOOL, "Read file", tool="read_file", arguments={"path": "README.md"}),
                AgentAction(ActionKind.RESPOND, "Report", answer="Verified README.md.", evidence_step_ids=(1, 2)),
            ]
        )

        report = CodingAgentRuntimeV3(provider=provider, registry=registry).run(task)
        self.assertEqual(report.status.value, "completed")
        self.assertEqual(len(report.state.changed_paths), 0)
        self.assertEqual(report.state.changed_paths, set())


if __name__ == "__main__":
    unittest.main()
