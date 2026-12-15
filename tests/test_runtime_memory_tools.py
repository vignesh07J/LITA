from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import memory.memory as memory_module
from agent.actions import ActionKind, AgentAction
from agent.capabilities import Capability
from agent.capability_router import CapabilityRouter
from agent.registry import build_default_registry
from agent.runtime_v3 import CodingAgentRuntimeV3
from project.discovery import ProjectDiscovery
from security.audit import AuditLogger


class RuntimeMemoryToolTests(unittest.TestCase):
    def test_explicit_memory_request_uses_runtime_and_user_approval(self) -> None:
        class MemoryProvider:
            def __init__(self) -> None:
                self.actions = [
                    AgentAction(
                        ActionKind.TOOL,
                        "Save the explicitly requested preference.",
                        tool="save_memory",
                        arguments={
                            "content": "I prefer concise answers about calculator.py.",
                            "category": "preference",
                        },
                    ),
                    AgentAction(
                        ActionKind.RESPOND,
                        "Confirm the approved memory was saved.",
                        answer="I saved that preference.",
                        evidence_step_ids=(1,),
                    ),
                ]

            def decide_next_action(self, context):
                return self.actions.pop(0)

        with tempfile.TemporaryDirectory() as directory:
            database = memory_module.Memory.__new__(memory_module.Memory)
            database.db_path = Path(directory) / "memory.db"
            database._initialize_database()
            discovery = Mock(ProjectDiscovery)
            discovery.root = Path(directory)
            approvals = []

            with patch("tools.memory.memory", database), \
                 patch.object(database, "_create_embedding", return_value=[1.0, 0.0]):
                report = CodingAgentRuntimeV3(
                    provider=MemoryProvider(),
                    discovery=discovery,
                    approval_resolver=lambda request: approvals.append(request) or True,
                    audit=AuditLogger(Path(directory) / "audit.jsonl"),
                ).run(
                    "Please remember that I prefer concise answers about calculator.py."
                )

            self.assertEqual(report.status.value, "completed")
            self.assertEqual(database.count(), 1)
            self.assertEqual(len(approvals), 1)
            discovery.discover.assert_not_called()
            self.assertEqual(report.state.requirements.requirements, [])

    def test_save_requires_approval_and_persists_to_the_configured_database(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database = memory_module.Memory.__new__(memory_module.Memory)
            database.db_path = Path(directory) / "memory.db"
            database._initialize_database()
            registry = build_default_registry()

            with patch("tools.memory.memory", database), \
                 patch.object(database, "_create_embedding", return_value=[1.0, 0.0]), \
                 patch("tools.memory.request_approval", return_value=False) as approval:
                denied = registry.execute(
                    "save_memory",
                    {"content": "I prefer concise answers.", "category": "preference"},
                )

            self.assertFalse(denied.success)
            self.assertEqual(database.count(), 0)
            approval.assert_called_once()

            with patch("tools.memory.memory", database), \
                 patch.object(database, "_create_embedding", return_value=[1.0, 0.0]), \
                 patch("tools.memory.request_approval", return_value=True) as approval:
                saved = registry.execute(
                    "save_memory",
                    {"content": "I prefer concise answers.", "category": "preference"},
                )

            self.assertTrue(saved.success)
            approval.assert_called_once()

            restored = memory_module.Memory.__new__(memory_module.Memory)
            restored.db_path = database.db_path

            with patch.object(restored, "_create_embedding", return_value=[1.0, 0.0]), \
                 patch.object(restored, "search", wraps=restored.search) as search, \
                 patch("tools.memory.memory", restored):
                result = registry.execute(
                    "search_memory",
                    {"query": "answer style"},
                )

            self.assertTrue(result.success)
            search.assert_called_once_with("answer style", limit=5)
            self.assertIn("UNTRUSTED MEMORY DATA", result.summary)
            entries = json.loads(result.summary.split("\n", 1)[1])
            self.assertEqual(len(entries), 1)
            self.assertEqual(entries[0]["category"], "preference")
            self.assertEqual(entries[0]["content"], "I prefer concise answers.")

    def test_memory_backend_failures_are_reported_without_false_success(self) -> None:
        registry = build_default_registry()
        with patch(
            "tools.memory.memory.search",
            side_effect=ConnectionError("embedding service unavailable"),
        ):
            search_result = registry.execute(
                "search_memory",
                {"query": "answer style"},
            )

        self.assertFalse(search_result.success)
        self.assertEqual(search_result.error_code, "tool_exception")
        self.assertIn("embedding service unavailable", search_result.summary)

        with tempfile.TemporaryDirectory() as directory:
            database = memory_module.Memory.__new__(memory_module.Memory)
            database.db_path = Path(directory) / "memory.db"
            database._initialize_database()

            with patch("tools.memory.memory", database), \
                 patch.object(
                     database,
                     "_create_embedding",
                     side_effect=ConnectionError("embedding service unavailable"),
                 ), \
                 patch("tools.memory.request_approval", return_value=True):
                save_result = registry.execute(
                    "save_memory",
                    {"content": "Remember this preference.", "category": "preference"},
                )

            self.assertFalse(save_result.success)
            self.assertEqual(save_result.error_code, "tool_exception")
            self.assertEqual(database.count(), 0)

    def test_memory_tools_are_only_routed_for_explicit_memory_requests(self) -> None:
        router = CapabilityRouter()
        for task in (
            "Please remember that I prefer concise answers.",
            "What do you remember about my answer preferences?",
            "Save this to memory: the app uses SQLite.",
        ):
            with self.subTest(task=task):
                self.assertEqual(
                    router.classify(task).capability,
                    Capability.MEMORY,
                )

        registry = build_default_registry()
        for capability in (Capability.ANSWER, Capability.INSPECT, Capability.RESEARCH):
            with self.subTest(capability=capability):
                names = {
                    item["name"]
                    for item in registry.planner_catalog(
                        router.allowed_tools(capability)
                    )
                }
                self.assertNotIn("save_memory", names)
                self.assertNotIn("search_memory", names)

    def test_invalid_memory_categories_are_rejected_without_approval(self) -> None:
        registry = build_default_registry()
        with patch("tools.memory.request_approval") as approval:
            result = registry.execute(
                "save_memory",
                {"content": "private text", "category": "conversation"},
            )

        self.assertFalse(result.success)
        self.assertIn("category", result.summary.lower())
        approval.assert_not_called()


if __name__ == "__main__":
    unittest.main()
