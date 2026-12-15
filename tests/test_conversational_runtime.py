from __future__ import annotations

import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from agent.actions import ActionKind, AgentAction
from agent.capabilities import Capability
from agent.capability_router import CapabilityRouter
from agent.runtime_v3 import CodingAgentRuntimeV3
from agent.task_state_v3 import TaskStatus
from core.conversation import ConversationStore
from project.discovery import ProjectDiscovery
from security.audit import AuditLogger


class AnswerProvider:
    def __init__(self, answer: str = "TCP is a connection-oriented transport protocol."):
        self.answer = answer
        self.calls = 0

    def decide_next_action(self, context):
        self.calls += 1
        return AgentAction(
            ActionKind.RESPOND,
            "Direct conversational response.",
            answer=self.answer,
            evidence_step_ids=(),
        )


class HistoryRecordingProvider:
    def __init__(self):
        self.recorded_contexts = []

    def decide_next_action(self, context):
        self.recorded_contexts.append(context)
        turn = len(self.recorded_contexts)
        return AgentAction(
            ActionKind.RESPOND,
            f"Answer turn {turn}",
            answer=f"Answer {turn}",
            evidence_step_ids=(),
        )


class ConversationalRuntimeTests(unittest.TestCase):
    def test_direct_answers_bypass_unnecessary_project_discovery(self) -> None:
        discovery = Mock(spec=ProjectDiscovery)
        runtime = CodingAgentRuntimeV3(
            provider=AnswerProvider(),
            discovery=discovery,
        )

        report = runtime.run("Explain TCP")

        discovery.discover.assert_not_called()
        self.assertEqual(report.status, TaskStatus.COMPLETED)
        self.assertEqual(
            report.answer,
            "TCP is a connection-oriented transport protocol.",
        )

        # Contrasting verification: Action-oriented inspection task MUST perform discovery
        runtime_inspect = CodingAgentRuntimeV3(
            provider=AnswerProvider(),
            discovery=discovery,
        )
        runtime_inspect.run("Inspect hello.py")
        discovery.discover.assert_called_once()

    def test_follow_up_requests_receive_relevant_conversation_history(self) -> None:
        provider = HistoryRecordingProvider()
        store = ConversationStore()
        runtime = CodingAgentRuntimeV3(
            provider=provider,
            conversation_store=store,
        )

        report1 = runtime.run("What is TCP?", conversation_id="conv-test-1")
        self.assertEqual(report1.status, TaskStatus.COMPLETED)
        self.assertEqual(len(provider.recorded_contexts), 1)
        self.assertEqual(provider.recorded_contexts[0].conversation_history, [])

        report2 = runtime.run("What are its advantages?", conversation_id="conv-test-1")
        self.assertEqual(report2.status, TaskStatus.COMPLETED)
        self.assertEqual(len(provider.recorded_contexts), 2)

        history = provider.recorded_contexts[1].conversation_history
        self.assertEqual(len(history), 2)
        self.assertEqual(history[0]["role"], "user")
        self.assertEqual(history[0]["content"], "What is TCP?")
        self.assertEqual(history[1]["role"], "assistant")
        self.assertEqual(history[1]["content"], "Answer 1")

    def test_separate_conversation_ids_remain_isolated(self) -> None:
        provider = HistoryRecordingProvider()
        store = ConversationStore()
        runtime = CodingAgentRuntimeV3(
            provider=provider,
            conversation_store=store,
        )

        runtime.run("My secret is blue", conversation_id="conv-A")
        runtime.run("What is my secret?", conversation_id="conv-B")

        self.assertEqual(len(provider.recorded_contexts), 2)
        self.assertEqual(len(provider.recorded_contexts[0].conversation_history), 0)
        self.assertEqual(len(provider.recorded_contexts[1].conversation_history), 0)

        # A follow-up on conv-A only sees conv-A messages
        runtime.run("What color did I mention?", conversation_id="conv-A")
        self.assertEqual(len(provider.recorded_contexts), 3)
        history_a = provider.recorded_contexts[2].conversation_history
        self.assertEqual(len(history_a), 2)
        self.assertEqual(history_a[0]["content"], "My secret is blue")

    def test_failed_generation_does_not_append_successful_assistant_turn(self) -> None:
        class FailingProvider:
            def decide_next_action(self, context):
                raise RuntimeError("Ollama connection error during generation")

        store = ConversationStore()
        runtime = CodingAgentRuntimeV3(
            provider=FailingProvider(),
            conversation_store=store,
        )

        report = runtime.run("Explain TCP", conversation_id="conv-err")
        self.assertEqual(report.status, TaskStatus.FAILED)

        conv = store.get("conv-err")
        assistant_messages = [
            m for m in conv.messages if m.get("role") == "assistant"
        ]
        self.assertEqual(assistant_messages, [])

    def test_cancellation_prevents_generation_when_cancellation_already_requested(self) -> None:
        cancelled = threading.Event()
        cancelled.set()
        provider = Mock()
        store = ConversationStore()
        runtime = CodingAgentRuntimeV3(
            provider=provider,
            conversation_store=store,
        )

        report = runtime.run(
            "Explain TCP",
            cancel_requested=cancelled.is_set,
            conversation_id="conv-cancel",
        )

        self.assertEqual(report.status, TaskStatus.CANCELLED)
        provider.decide_next_action.assert_not_called()
        conv = store.get("conv-cancel")
        self.assertEqual(conv.messages, [])

    def test_audit_failure_is_handled_safely_in_conversational_runtime(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            audit = AuditLogger(Path(tmp) / "audit.jsonl")
            with patch.object(
                Path,
                "open",
                side_effect=PermissionError("audit write denied"),
            ):
                with self.assertLogs("security.audit", level="WARNING"):
                    runtime = CodingAgentRuntimeV3(
                        provider=AnswerProvider("TCP delivers packets reliably."),
                        audit=audit,
                    )
                    report = runtime.run("Explain TCP")

            self.assertEqual(report.status, TaskStatus.COMPLETED)
            self.assertEqual(report.answer, "TCP delivers packets reliably.")
            self.assertIsInstance(audit.last_error, PermissionError)

    def test_capability_answer_calls_generate_conversation_and_bypasses_discovery(self) -> None:
        class DirectConversationalProvider:
            def __init__(self):
                self.calls = 0
                self.decide_calls = 0
                self.last_task = None
                self.last_history = None

            def generate_conversation(self, task, conversation_history=None):
                self.calls += 1
                self.last_task = task
                self.last_history = conversation_history
                return "Direct answer from generate_conversation."

            def decide_next_action(self, context):
                self.decide_calls += 1
                raise AssertionError("decide_next_action should not be called when generate_conversation is supported")

        discovery = Mock(spec=ProjectDiscovery)
        provider = DirectConversationalProvider()
        store = ConversationStore()
        runtime = CodingAgentRuntimeV3(
            provider=provider,
            discovery=discovery,
            conversation_store=store,
        )

        events = []
        report = runtime.run(
            "What is TCP?",
            conversation_id="conv-direct",
            on_event=events.append,
        )

        discovery.discover.assert_not_called()
        self.assertEqual(provider.calls, 1)
        self.assertEqual(provider.decide_calls, 0)
        self.assertEqual(provider.last_task, "What is TCP?")
        self.assertEqual(provider.last_history, [])
        self.assertEqual(report.status, TaskStatus.COMPLETED)
        self.assertEqual(report.answer, "Direct answer from generate_conversation.")

        # Event stream should not have action_proposed planning steps
        event_types = [e["type"] for e in events]
        self.assertIn("task_started", event_types)
        self.assertIn("capability_selected", event_types)
        self.assertIn("task_completed", event_types)
        self.assertNotIn("action_proposed", event_types)
        self.assertNotIn("project_detected", event_types)

        # Store should have both user and assistant turns
        conv = store.get("conv-direct")
        self.assertEqual(len(conv.messages), 2)
        self.assertEqual(conv.messages[0]["role"], "user")
        self.assertEqual(conv.messages[1]["role"], "assistant")
        self.assertEqual(conv.messages[1]["content"], "Direct answer from generate_conversation.")

    def test_generate_conversation_failure_rolls_back_user_message(self) -> None:
        class FailingConversationalProvider:
            def generate_conversation(self, task, conversation_history=None):
                raise ConnectionError("Ollama offline")

        store = ConversationStore()
        runtime = CodingAgentRuntimeV3(
            provider=FailingConversationalProvider(),
            conversation_store=store,
        )

        report = runtime.run("What is TCP?", conversation_id="conv-fail")
        self.assertEqual(report.status, TaskStatus.FAILED)
        self.assertIn("Ollama offline", report.answer)

        conv = store.get("conv-fail")
        self.assertEqual(conv.messages, [])

    def test_task_completed_event_contains_answer_and_summary(self) -> None:
        class DirectProvider:
            def generate_conversation(self, task, conversation_history=None):
                return "TCP provides reliable, ordered data delivery."

        events = []
        runtime = CodingAgentRuntimeV3(
            provider=DirectProvider(),
            conversation_store=ConversationStore(),
        )

        report = runtime.run("What is TCP?", on_event=events.append)
        self.assertEqual(report.status, TaskStatus.COMPLETED)

        completed_events = [e for e in events if e.get("type") == "task_completed"]
        self.assertEqual(len(completed_events), 1)

        completed = completed_events[0]
        self.assertEqual(completed.get("status"), "completed")
        self.assertEqual(completed.get("summary"), "TCP provides reliable, ordered data delivery.")
        self.assertEqual(completed.get("answer"), "TCP provides reliable, ordered data delivery.")
        self.assertTrue(completed.get("success"))

    def test_websocket_emits_task_completed_with_answer_and_summary(self) -> None:
        from starlette.testclient import TestClient
        from server.app import app

        expected_answer = "TCP provides reliable, ordered data delivery."
        with patch(
            "llm.ollama_provider.OllamaProvider.generate_conversation",
            return_value=expected_answer,
        ) as generate_conversation:
            with TestClient(app) as client:
                res = client.post(
                    "/tasks",
                    json={"task": "What is TCP? Answer simply."},
                )
                self.assertEqual(res.status_code, 200)
                task_id = res.json()["task_id"]

                received_events = []
                with client.websocket_connect(f"/ws/task/{task_id}") as ws:
                    while True:
                        msg = ws.receive_json()
                        received_events.append(msg)
                        if msg.get("type") in {
                            "task_completed",
                            "task_failed",
                            "task_blocked",
                            "task_cancelled",
                        }:
                            break

            completed_events = [
                event
                for event in received_events
                if event.get("type") == "task_completed"
            ]
            self.assertEqual(len(completed_events), 1)
            completed = completed_events[0]
            self.assertEqual(completed.get("status"), "completed")
            self.assertEqual(completed.get("summary"), expected_answer)
            self.assertEqual(completed.get("answer"), expected_answer)
            self.assertTrue(completed.get("success"))
            generate_conversation.assert_called_once()


if __name__ == "__main__":
    unittest.main()
